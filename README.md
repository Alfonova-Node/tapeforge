# TapeForge

**Verilog → TAP-02 netlist compiler, simulator, and one-click tape-out workbench for the TapeOut Protocol on X Layer.**

Built for the **X Layer TapeOut Accelerate** hackathon (OKX Web3 · X Layer).

TapeForge closes the loop between digital design and silicon-style tape-out, entirely on-chain:

```
Verilog RTL ──► TapeForge compiler ──► TAP-02 netlist (bytes)
                                            │
                     ┌──────────────────────┤
                     ▼                      ▼
              local simulator          on-chain verification
          (beat-by-beat, TAP-02        (§3 well-formedness via
           reference semantics)         eth_call tapeout(), eval())
                                            │
                                            ▼
                                 one-click TAPE-OUT
                        (burn transistors, mint circuit NFT)
```

## Why

The TapeOut Protocol models chip fabrication as an on-chain workflow: a **processor** issues
**transistors** (ERC-1155), designs are compiled to the **TAP-02** netlist format, and `tapeout()`
**burns** one transistor per top-level gate to mint an immutable **circuit NFT** that anyone can
`eval()` against. Hand-writing TAP-02 bytes is impractical — TapeForge compiles ordinary
synthesizable Verilog down to provably well-formed netlists and drives the whole flow from a browser.

## Quickstart

```bash
# compile a Verilog module to a TAP-02 netlist
python3 -m tapeforge compile examples/xor2.v

# simulate one input vector
python3 -m tapeforge sim examples/fa.v 1 0 1

# self-check: well-formedness + differential test vs the official reference
python3 test_diff.py

# run the web workbench (compile / simulate / verify / eval / tape-out)
python3 web/server.py 8905
# → http://localhost:8905
```

No dependencies beyond Python 3.10+ stdlib. The TAP-02 reference model
(`TAPs/assets/tap-02/reference.py`) is vendored from the official TapeOut Protocol repo.

## What's inside

| Path | Purpose |
|---|---|
| `tapeforge/verilog.py` | Verilog subset parser (modules, wires, `assign`, always-block state) |
| `tapeforge/synth.py` | Technology mapping to NAND + LATCH, TAP-02 §3-compliant emission |
| `tapeforge/cli.py` | `compile` / `sim` / `verify` commands |
| `test_diff.py` | Differential tests vs the official reference model and truth tables |
| `web/` | Zero-dependency workbench: editor, netlist decoder, beat simulator, on-chain verify/eval/tape-out |
| `examples/` | `xor2.v`, `mux2.v`, `fa.v` (combinational), `counter4.v` (sequential via LATCH feedback) |

## TAP-02 compliance

The compiler emits exactly what the spec allows:

- **NAND** records (7 bytes, two u24 signal refs) and **LATCH** records (4 bytes) — nothing else
- Big-endian u24 signal indices, LSB-first bit packing for I/O vectors
- Constant `0` / `1` come from the reserved signals `0` and `1` (`1 = NAND(0,0)`)
- Output block is the **contiguous tail** of the signal space (§3 well-formedness)
- Sequential logic uses LATCH feedback; state is read before writes (beat semantics)

Every compiled netlist is checked locally with the official `reference.py` loader
(`R.load(...)` = full §3 gate) **and** against the live contract via `eth_call` before any real transaction.

## Proven on-chain (X Layer mainnet, chainID 196)

End-to-end flow executed against a fork of X Layer mainnet with the real deployed contracts:

1. `BEM.approve(factory, 0.1 BEM)` → `factory.createCPU("TapeForge", "TFG", ...)` — own processor + own ERC-1155 transistor token
2. `transistors.mint(0, 10_000)` — mintPrice 0, protocolFee 0.01 BEM
3. `tapeout(netlist, nIn, nOut)` with `TAPEOUT_FEE` = **0.0013 OKB** — 4 transistors burned, circuit NFT minted
4. `eval(id, inputs)` on-chain — **4/4 truth-table match** vs the reference model

Cost to tape out on mainnet: **0.11 BEM + 0.0013 OKB + gas** (< $1).

## Workbench

![TapeForge workbench](docs/screenshot.png)

Left: Verilog editor with bundled examples. Right, top to bottom:
decoded netlist (gates with named wires) + one-click §3 verification against the live chain,
beat-by-beat simulator with automatic truth-table vectors, and on-chain `eval()` /
**TAPE-OUT** button that sends the real transaction.

## Roadmap

- [ ] Sub-modules → on-chain `REF` elements (cross-processor composition)
- [ ] Gate-level optimization pass (NAND tree rewriting, shared subexpressions)
- [ ] Testbench → automated on-chain assertion runner
- [ ] Mainnet tape-out of the hackathon demo circuits

## License

MIT
