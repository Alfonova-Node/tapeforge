"""TapeForge web workbench — stdlib HTTP server.

Endpoints:
  POST /api/compile  {code}              -> netlist hex, stats, decoded gates
  POST /api/sim      {netlist,info,vectors} -> per-beat trace
  POST /api/verify   {netlist,info,rpc}  -> on-chain tapeout() eth_call well-formedness check
  POST /api/eval     {rpc,cpu,id,inputs} -> on-chain eval
  POST /api/tapeout  {netlist,info}      -> real tx on fork (fork-only)
  POST /api/deweb/status {rpc,cpu,id}    -> container/opened/paid/paths (TAP-10 access layer)
  POST /api/deweb/open   {rpc,cpu,id}    -> open container (fork-only, 0.08 OKB fee)
  POST /api/deweb/publish{rpc,cpu,id}    -> putFile index.html for current circuit (fork-only)
  POST /api/deweb/view   {rpc,cpu,id}    -> fileInfo+read+sha256 verify, return html
  POST /api/deweb/send   {rpc,cpu,id,to,subject,body} -> TapeSend public message (fork-only)
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from tapeforge import tap02_reference as R  # noqa: E402
from tapeforge import deweb as DW  # noqa: E402
from tapeforge.verilog import parse  # noqa: E402
from tapeforge.synth import synthesize  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
RPC_FORK = "http://127.0.0.1:8545"
RPC_MAIN = "https://rpc.xlayer.tech"
MYCPU_FORK = "0x5817b9cd1c6bff45934f4c184734be5d95e20e5a"
W16_FORK = "0x89AAe5A224381f61AfE5e95a63D886C8f2E21EEF"
TAPEOUT_FEE_WEI = 1_300_000_000_000_000  # 0.0013 OKB


def rpc(url: str, method: str, params: list) -> dict:
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode()
    req = urllib.request.Request(url, body, {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read())


def compile_source(code: str):
    mod = parse(code)
    net, info = synthesize(mod)
    circuit = R.load(net, info["nIn"], info["nOut"], resolve=None)  # §3 gate
    els = R.decode(net, info["nIn"])
    gates = []
    for i, e in enumerate(els):
        if e.op == 0:
            gates.append({"i": i, "op": "NAND", "ins": e.ins, "out": e.first_out})
        elif e.op == 1:
            gates.append({"i": i, "op": "LATCH", "ins": e.ins, "out": e.first_out})
        else:
            gates.append({"i": i, "op": "REF", "ins": e.ins, "out": e.first_out,
                          "cpu": e.cpu.hex(), "cid": e.cid})
    info = dict(info)
    info["n_signals"] = circuit.n_signals
    info["netlist_hex"] = net.hex()
    info["gates"] = gates
    return net, info


def wire_names(info: dict) -> list[str]:
    names = ["0", "1"]
    names += [n for n in info.get("inputs", [])]
    names += [f"g{i}" for i in range(len(info.get("gates", [])))]
    return names


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):  # quiet
        pass

    def _json(self, obj, status=200):
        body = json.dumps(obj).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path in ("/", "/index.html"):
            with open(os.path.join(HERE, "index.html"), "rb") as f:
                body = f.read()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        elif self.path.startswith("/ex/"):
            name = os.path.basename(self.path[4:])
            path = os.path.join(HERE, "..", "examples", name)
            try:
                with open(path, "rb") as f:
                    body = f.read()
                self.send_response(200)
                self.send_header("Content-Type", "text/plain; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            except OSError:
                self._json({"error": "not found"}, 404)
        else:
            self._json({"error": "not found"}, 404)

    def do_POST(self):
        n = int(self.headers.get("Content-Length", 0))
        req = json.loads(self.rfile.read(n) or b"{}")
        try:
            if self.path == "/api/compile":
                net, info = compile_source(req["code"])
                self._json({"ok": True, "info": info})
            elif self.path == "/api/sim":
                net = bytes.fromhex(req["netlist"])
                info = req["info"]
                c = R.load(net, info["nIn"], info["nOut"], resolve=None)
                state = [0] * info.get("nState", c.n_state)
                trace = []
                for vec in req["vectors"]:
                    ns, outs = R.beat(c, state, vec)
                    trace.append({"inputs": vec, "state": state, "outputs": outs, "newState": ns})
                    state = ns
                self._json({"ok": True, "trace": trace, "nState": c.n_state})
            elif self.path == "/api/verify":
                net = bytes.fromhex(req["netlist"])
                info = req["info"]
                url = RPC_FORK if req.get("rpc", "fork") == "fork" else RPC_MAIN
                nl_hex = "0x" + net.hex()
                sel = "7bd3ac1d"
                head = sel
                # abi encode: bytes offset 0x60, nIn, nOut
                head += format(0x60, "064x")
                head += format(info["nIn"], "064x")
                head += format(info["nOut"], "064x")
                head += format(len(net), "064x")
                head += net.hex().ljust((len(net) + 31) // 32 * 64, "0")
                call = {"to": req.get("cpu", MYCPU_FORK), "data": "0x" + head,
                        "value": hex(TAPEOUT_FEE_WEI), "from": W16_FORK}
                res = rpc(url, "eth_call", [call, "latest"])
                if "result" in res and res["result"] != "0x":
                    self._json({"ok": True, "wellformed": True, "detail": "tapeout() would succeed (§3 + fee pass)"})
                else:
                    err = res.get("error", {}).get("message", "") if "error" in res else "revert"
                    self._json({"ok": True, "wellformed": False, "detail": err or "reverted"})
            elif self.path == "/api/eval":
                url = RPC_FORK if req.get("rpc", "fork") == "fork" else RPC_MAIN
                cid = int(req["id"])
                inp = R.pack([int(b) for b in req["inputs"]])  # LSB-first bit packing per TAP-02
                data = "934d06ea" + format(cid, "064x") + format(0x40, "064x") + \
                       format(len(inp), "064x") + inp.hex().ljust(64, "0")
                res = rpc(url, "eth_call", [{"to": req["cpu"], "data": "0x" + data}, "latest"])
                if "result" in res and res["result"] != "0x":
                    h = res["result"][2:]
                    ln = int(h[64:128], 16)
                    self._json({"ok": True, "output": list(bytes.fromhex(h[128:128 + 2 * ln]))})
                else:
                    self._json({"ok": False, "error": res.get("error", {}).get("message", "revert")})
            elif self.path == "/api/deweb/status":
                url = RPC_FORK if req.get("rpc", "fork") == "fork" else DW.MAIN
                self._json({"ok": True, **DW.resolve(url, 196, req["cpu"], int(req["id"]))})
            elif self.path == "/api/deweb/open":
                if req.get("rpc", "fork") != "fork":
                    self._json({"ok": False, "error": "deweb writes are fork-only in this build"}, 400)
                    return
                r = DW._send(RPC_FORK, DW._key(), DW.CONTRACTS[196]["opener"],
                             "open(address,uint256)", req["cpu"], int(req["id"]), value="0.08ether")
                self._json(r)
            elif self.path == "/api/deweb/publish":
                if req.get("rpc", "fork") != "fork":
                    self._json({"ok": False, "error": "deweb writes are fork-only in this build"}, 400)
                    return
                net = bytes.fromhex(req["netlist"])
                info = req["info"]
                st = DW.resolve(RPC_FORK, 196, req["cpu"], int(req["id"]))
                if not st["opened"]:
                    DW._send(RPC_FORK, DW._key(), DW.CONTRACTS[196]["opener"],
                             "open(address,uint256)", req["cpu"], int(req["id"]), value="0.08ether")
                    st = DW.resolve(RPC_FORK, 196, req["cpu"], int(req["id"]))
                ct, html = DW.build_site(info, net.hex(), req.get("truth"))
                r = DW.publish(RPC_FORK, DW._key(), 196, st["container"], "index.html", ct,
                               html.encode())
                r["container"] = st["container"]
                r["bytes"] = len(html.encode())
                self._json(r)
            elif self.path == "/api/deweb/view":
                url = RPC_FORK if req.get("rpc", "fork") == "fork" else DW.MAIN
                st = DW.resolve(url, 196, req["cpu"], int(req["id"]))
                if not st.get("opened"):
                    self._json({"ok": False, "error": "container not opened"})
                    return
                r = DW.read(url, 196, st["container"], req.get("path", "index.html"))
                self._json(r)
            elif self.path == "/api/deweb/send":
                if req.get("rpc", "fork") != "fork":
                    self._json({"ok": False, "error": "deweb writes are fork-only in this build"}, 400)
                    return
                r = DW.tapesend(RPC_FORK, DW._key(), 196, req["cpu"], int(req["id"]),
                                req["to"], req.get("subject", "TapeForge"),
                                req.get("body", ""))
                self._json(r)
            elif self.path == "/api/tapeout":
                if req.get("rpc", "fork") != "fork":
                    self._json({"ok": False, "error": "tapeout tx restricted to fork in this build"}, 400)
                    return
                net = bytes.fromhex(req["netlist"])
                info = req["info"]
                nl_hex = "0x" + net.hex()
                cmd = ["/root/.foundry/bin/cast", "send", MYCPU_FORK,
                       "tapeout(bytes,uint32,uint32) payable returns (uint256)",
                       nl_hex, str(info["nIn"]), str(info["nOut"]),
                       "--value", "0.0013ether", "--rpc-url", RPC_FORK]
                if req.get("key"):
                    cmd += ["--private-key", req["key"]]
                else:
                    key = json.load(open("/root/.secrets/burner_pool.json"))["16"]["key"]
                    cmd += ["--private-key", key]
                p = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
                ok = "status               1" in p.stdout
                self._json({"ok": ok, "out": (p.stdout + p.stderr)[-800:]})
            else:
                self._json({"error": "unknown endpoint"}, 404)
        except Exception as e:
            self._json({"ok": False, "error": f"{type(e).__name__}: {e}"}, 200)


if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8905
    print(f"tapeforge workbench on http://0.0.0.0:{port}", flush=True)
    ThreadingHTTPServer(("0.0.0.0", port), Handler).serve_forever()
