"""TapeForge — synthesizer: parsed Verilog module -> TAP-02 netlist bytes.

Lowering: every gate/assign is lowered to NAND; `dff` becomes a LATCH
(one-beat delay; the netlist's "beat" is the clock). Emission order:

  1. LATCHes, declaration order (their `d` may forward-reference)
  2. combinational NAND gates, topological (inputs always backward refs)
  3. output drivers last, in declared output order — TAP-02 §3 requires the
     outputs to be the final nOut signals; shared/bare drivers are buffered
     with a double-NAND inverter pair (x -> !x -> x).
"""
from __future__ import annotations

from .verilog import Module

NAND, LATCH = 0x00, 0x01
_CONSTS = {"0": 0, "1": 1, "1'b0": 0, "1'b1": 1}


class SynthError(ValueError):
    pass


def _u24(v: int) -> bytes:
    if v >= 1 << 24:
        raise SynthError("signal index overflows u24")
    return v.to_bytes(3, "big")


def synthesize(mod: Module) -> tuple[bytes, dict]:
    if not mod.outputs:
        raise SynthError("module has no outputs")

    signals: dict[str, int] = {n: 2 + i for i, n in enumerate(mod.inputs)}
    signals.update(_CONSTS)

    # driver table — exactly one driver per internal signal
    driver: dict[str, object] = {}
    for g in mod.gates:
        for o in g.outs:
            if o in driver or (o in signals and o not in _CONSTS):
                raise SynthError(f"signal {o!r} has multiple drivers")
            driver[o] = g
    for tgt, expr in mod.assigns.items():
        if tgt in driver or tgt in signals:
            raise SynthError(f"signal {tgt!r} has multiple drivers")
        driver[tgt] = expr
    for o in mod.outputs:
        if o not in driver and o not in signals:
            raise SynthError(f"output {o!r} has no driver")

    elements: list[tuple] = []          # ("nand", a, b) | ("latch", d or None)
    emitted: dict[str, int] = {}        # signal -> index

    def next_index() -> int:
        return 2 + len(mod.inputs) + len(elements)

    def emit_nand(a: int, b: int) -> int:
        elements.append(("nand", a, b))
        return next_index() - 1

    def lower(op: str, a: int, b: int) -> int:
        if op == "nand":
            return emit_nand(a, b)
        if op == "not":
            return emit_nand(a, a)
        if op == "buf":
            return a
        if op == "and":
            n = emit_nand(a, b)
            return emit_nand(n, n)
        if op == "or":
            return emit_nand(emit_nand(a, a), emit_nand(b, b))
        if op == "nor":
            return emit_nand(a, b)
        if op == "xor":
            n1 = emit_nand(a, b)
            return emit_nand(emit_nand(a, n1), emit_nand(b, n1))
        if op == "xnor":
            n1 = emit_nand(a, b)
            x = emit_nand(emit_nand(a, n1), emit_nand(b, n1))
            return emit_nand(x, x)
        raise SynthError(f"unsupported gate {op!r}")

    # ---- expression evaluation (assign statements) ----------------------
    def expr_tokens(s: str) -> list[str]:
        toks, cur = [], ""
        for ch in s:
            if ch in "()~&|^":
                if cur:
                    toks.append(cur)
                    cur = ""
                toks.append(ch)
            elif ch == " ":
                if cur:
                    toks.append(cur)
                    cur = ""
            else:
                cur += ch
        if cur:
            toks.append(cur)
        return toks

    def eval_expr(toks: list[str]) -> int:
        pos = [0]

        def peek():
            return toks[pos[0]] if pos[0] < len(toks) else None

        def eat():
            t = peek()
            pos[0] += 1
            return t

        def primary() -> int:
            t = eat()
            if t == "~":
                x = primary()
                return emit_nand(x, x)
            if t == "(":
                x = or_expr()
                if eat() != ")":
                    raise SynthError("unbalanced parenthesis in assign")
                return x
            if t in _CONSTS:
                return _CONSTS[t]
            if t is None:
                raise SynthError("unexpected end of assign expression")
            return sig_index(t)

        def and_expr() -> int:
            x = primary()
            while peek() == "&":
                eat()
                x = lower("and", x, primary())
            return x

        def xor_expr() -> int:
            x = and_expr()
            while peek() in ("^",):
                eat()
                x = lower("xor", x, and_expr())
            return x

        def or_expr() -> int:
            x = xor_expr()
            while peek() == "|":
                eat()
                x = lower("or", x, xor_expr())
            return x

        return or_expr()

    def sig_index(name: str, visiting=frozenset()) -> int:
        if name in signals:
            return signals[name]
        if name in emitted:
            return emitted[name]
        if name not in driver:
            raise SynthError(f"signal {name!r} has no driver")
        if name in visiting:
            raise SynthError(f"combinational loop through {name!r}")
        d = driver[name]
        if isinstance(d, str):
            idx = eval_expr(expr_tokens(d))
        else:
            a = sig_index(d.ins[0], visiting | {name})
            b = sig_index(d.ins[1], visiting | {name}) if len(d.ins) > 1 else a
            idx = lower(d.op, a, b)
        emitted[name] = idx
        return idx

    # ---- 1. LATCHes first ----------------------------------------------
    dffs = [g for g in mod.gates if g.op == "dff"]
    latch_positions: list[int] = []
    for g in dffs:
        if g.outs[0] in signals:
            raise SynthError(f"dff output {g.outs[0]!r} conflicts")
        elements.append(("latch", None))
        latch_positions.append(len(elements) - 1)
        emitted[g.outs[0]] = next_index() - 1

    # ---- 2. resolve dff inputs (may emit comb gates after the LATCH) ----
    dff_d: list[int] = []
    for g in dffs:
        dff_d.append(sig_index(g.ins[0]))

    # ---- 3. outputs last, in declared order ------------------------------
    # TAP-02 §3: the final nOut signals must be exactly the outputs, in
    # order, one signal each. Pre-phase computes t_i = NAND(x_i, x_i) = !x_i
    # for every output; the final block then emits exactly one NAND per
    # output (NAND(t_i, t_i) = x_i), contiguous and in declaration order.
    out_src = [sig_index(o) for o in mod.outputs]
    n_out = len(mod.outputs)
    if n_out == 1 and elements and elements[-1][0] == "nand" \
            and out_src[0] == next_index() - 1:
        pass                                    # driver already the last signal
    else:
        ts = [emit_nand(idx, idx) for idx in out_src]     # !x_i
        for t in ts:
            emit_nand(t, t)                                # x_i, final block
    out_idx = [next_index() - n_out + i for i in range(n_out)]
    for o, name_idx in zip(mod.outputs, out_idx):
        emitted[o] = name_idx

    # ---- 4. patch LATCH d and serialize ----------------------------------
    n_total = next_index()
    for pos, d in zip(latch_positions, dff_d):
        elements[pos] = ("latch", d)
        if d >= n_total:
            raise SynthError("LATCH d out of range")

    net = bytearray()
    for el in elements:
        if el[0] == "nand":
            net += bytes([NAND]) + _u24(el[1]) + _u24(el[2])
        else:
            net += bytes([LATCH]) + _u24(el[1])

    n_state = len(dffs)
    info = {
        "nIn": len(mod.inputs), "nOut": n_out, "nState": n_state,
        "gates": sum(1 for e in elements if e[0] == "nand") + n_state,
        "bytes": len(net), "inputs": mod.inputs, "outputs": mod.outputs,
    }
    return bytes(net), info
