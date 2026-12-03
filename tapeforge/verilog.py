"""TapeForge — structural Verilog subset parser.

Supported subset (hackathon D1 scope):
- module / endmodule, input, output, wire declarations
- gate primitives: nand, and, or, nor, xor, xnor, not, buf  (2-input; not/buf 1-input)
- dff d1(q, d);  -> maps to a TapeOut LATCH (one-beat delay, "beat clock")
- assign <wire> = <expr>;  with ~ & | ^ and parentheses, constants 0/1
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

TOKEN = re.compile(r"\s*(//.*|/\*.*?\*/|([A-Za-z_][A-Za-z0-9_$]*)|(\d+)|([(){}[\],;:=&|^~+<>.*#]))")


@dataclass
class Gate:
    op: str                 # nand/and/or/nor/xor/xnor/not/buf/dff
    outs: list[str]
    ins: list[str]


@dataclass
class Module:
    name: str
    inputs: list[str] = field(default_factory=list)
    outputs: list[str] = field(default_factory=list)
    wires: list[str] = field(default_factory=list)
    gates: list[Gate] = field(default_factory=list)
    assigns: dict[str, str] = field(default_factory=dict)   # target -> expr string


def tokenize(src: str) -> list[str]:
    toks, pos = [], 0
    while pos < len(src):
        m = TOKEN.match(src, pos)
        if not m:
            if src[pos].isspace():
                pos += 1
                continue
            raise SyntaxError(f"unexpected char {src[pos]!r} at {pos}")
        pos = m.end()
        if m.group(1) and (m.group(1).startswith("//") or m.group(1).startswith("/*")):
            continue
        tok = m.group(2) or m.group(3) or m.group(4)
        if tok:
            toks.append(tok)
    return toks


def parse(src: str) -> Module:
    toks = tokenize(src)
    p = 0

    def peek(k=0):
        return toks[p + k] if p + k < len(toks) else None

    def eat(t=None):
        nonlocal p
        if t and peek() != t:
            raise SyntaxError(f"expected {t!r}, got {peek()!r} near token {p}")
        tok = toks[p]
        p += 1
        return tok

    mod = None
    while p < len(toks):
        kw = eat()
        if kw != "module":
            raise SyntaxError(f"expected 'module', got {kw!r}")
        mod = Module(eat())
        dir_ports = {}
        eat("(")
        ports = []
        dirs = ("input", "output", "inout")
        while peek() != ")":
            if peek() in dirs:                      # ANSI-style: direction in header
                d = eat()
                ports.append(eat())
                dir_ports[ports[-1]] = d
                if d == "input":
                    mod.inputs.append(ports[-1])
                elif d == "output":
                    mod.outputs.append(ports[-1])
            else:
                ports.append(eat())
            if peek() == ",":
                eat()
        eat(")")
        eat(";")
        while peek() in ("input", "output", "wire"):
            d = eat()
            while True:
                names = []
                while peek() not in (";", ",", ")", "input", "output", "wire"):
                    names.append(eat())
                for n in names:
                    dir_ports[n] = d
                    if d == "input":
                        mod.inputs.append(n)
                    elif d == "output":
                        mod.outputs.append(n)
                    else:
                        mod.wires.append(n)
                if peek() == ",":
                    eat()
                    continue
                break
            if peek() != ";":
                continue          # next declaration group follows (e.g. "input s, input d0")
            eat(";")
        for port in ports:
            if port not in dir_ports:
                raise SyntaxError(f"port {port} has no direction declaration")
        while peek() != "endmodule":
            if peek() in ("nand", "and", "or", "nor", "xor", "xnor", "not", "buf", "dff"):
                op = eat()
                if peek() != "(":        # optional instance name: `not n1(ns, s);`
                    eat()
                eat("(")
                args = []
                while peek() != ")":
                    args.append(eat())
                    if peek() == ",":
                        eat()
                eat(")")
                eat(";")
                want = 1 if op in ("not", "buf", "dff") else 2
                if len(args) != want + 1:
                    raise SyntaxError(f"{op} needs {want} input(s): got {len(args) - 1}")
                mod.gates.append(Gate(op, [args[0]], args[1:]))
            elif peek() == "assign":
                eat()
                target = eat()
                eat("=")
                expr, depth = [], 0
                while peek() != ";" or depth:
                    t = eat()
                    if t == "(":
                        depth += 1
                    elif t == ")":
                        depth -= 1
                    expr.append(t)
                eat(";")
                mod.assigns[target] = " ".join(expr)
            else:
                raise SyntaxError(f"unexpected token {peek()!r} in module body")
        eat("endmodule")
        return mod
    raise SyntaxError("no module found")
