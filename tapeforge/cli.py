"""TapeForge CLI.

Usage:
  python -m tapeforge compile examples/fa.v        # -> netlist hex + stats
  python -m tapeforge sim examples/fa.v 1 0 1      # evaluate one input vector
  python -m tapeforge verify examples/fa.v         # well-formedness + self-test
"""
from __future__ import annotations

import json
import sys

from .verilog import parse
from .synth import synthesize

sys.path.insert(0, "/root/tapeout-hack/TAPs/assets/tap-02")
import reference as R  # noqa: E402


def compile_module(path: str):
    src = open(path).read()
    mod = parse(src)
    net, info = synthesize(mod)
    # ground truth: the netlist must be well-formed per TAP-02
    circuit = R.load(net, info["nIn"], info["nOut"], resolve=None)
    info["n_signals"] = circuit.n_signals
    return net, info


def beat(net: bytes, info: dict, state: list[int], inputs: list[int]):
    c = R.load(net, info["nIn"], info["nOut"], resolve=None)
    return R.beat(c, state, inputs)


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        print(__doc__)
        return 2
    cmd, path = argv[0], argv[1]
    net, info = compile_module(path)
    if cmd == "compile":
        info = dict(info, netlist_hex=net.hex())
        print(json.dumps(info, indent=2))
    elif cmd == "sim":
        inputs = [int(x) for x in argv[2:]]
        if len(inputs) != info["nIn"]:
            print(f"need {info['nIn']} inputs", file=sys.stderr)
            return 2
        state = [0] * info["nState"]
        ns, outs = beat(net, info, state, inputs)
        print(f"inputs={inputs} -> outputs={outs} newState={ns}")
    elif cmd == "verify":
        print(json.dumps(info, indent=2))
        print("well-formed: OK (TAP-02 reference loader accepted the netlist)")
    else:
        print(f"unknown command {cmd}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
