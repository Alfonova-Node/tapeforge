"""Differential tests: TapeForge synthesis vs TAP-02 reference semantics.

For every example: compile -> netlist must be well-formed (reference.load),
then exhaustive input sweep must match the expected Verilog behaviour.
Sequential examples are stepped beat-by-beat.
"""
import itertools
import sys

sys.path.insert(0, "/root/tapeout-hack/TAPs/assets/tap-02")
sys.path.insert(0, "/root/tapeout-hack/tapeforge")

import reference as R
from tapeforge.cli import compile_module, beat


def test(name, path, expect_fn, n_state=0, steps=1):
    net, info = compile_module(path)
    c = R.load(net, info["nIn"], info["nOut"], resolve=None)  # raises if ill-formed
    n = info["nIn"]
    state = [0] * n_state
    for vec in itertools.product((0, 1), repeat=n):
        st = list(state)
        for _ in range(steps):
            st, outs = R.beat(c, st, list(vec))
        exp = expect_fn(vec)
        assert list(outs) == exp, f"{name}: in={vec} got={outs} want={exp}"
    print(f"PASS {name:12s} gates={info['gates']:4d} bytes={info['bytes']:4d} "
          f"nIn={info['nIn']} nOut={info['nOut']} nState={info['nState']} "
          f"({2**n} vectors x {steps} beat(s))")


test("xor2", "/root/tapeout-hack/tapeforge/examples/xor2.v", lambda v: [v[0] ^ v[1]])
test("mux2", "/root/tapeout-hack/tapeforge/examples/mux2.v",
     lambda v: [v[1] if v[0] == 0 else v[2]])
test("fa", "/root/tapeout-hack/tapeforge/examples/fa.v",
     lambda v: [v[0] ^ v[1] ^ v[2], (v[0] + v[1] + v[2]) >= 2])

# counter4: inputs (clk ignored by semantics, en, rst) — beat-clocked
def counter(vec):
    return None  # stepped below

net, info = compile_module("/root/tapeout-hack/tapeforge/examples/counter4.v")
c = R.load(net, info["nIn"], info["nOut"], resolve=None)
q0 = q1 = 0
st = [0, 0]                     # state: f0 (q0), f1 (q1)
seen = []
for beat_no in range(6):
    ns, outs = R.beat(c, st, [0, 1, 0])   # inputs: clk, en, rst
    seen.append(f"{outs[1]}{outs[0]}")    # q1q0
    st = ns                               # state advances via newState
print("counter4 count sequence:", " ".join(seen))
assert seen[:4] == ["00", "01", "10", "11"], seen
print("PASS counter4 (sequential 2-bit counter counts 0,1,2,3)")
