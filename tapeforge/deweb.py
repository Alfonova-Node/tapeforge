"""TapeForge DeWEB / TapeSend integration (TAP-10 access + messaging layers).

On-chain stack (X Layer, chain 196):
  opener    — opens a circuit's ERC-6551 container (one-off FEE, returns account addr)
  registry  — SiteRegistry: putFile / fileInfo / read (site store, §7)
  domain    — DomainBinding: bind(name, container, months) (monthlyFee = 0 now)
  hub       — TapeSend hub: send(circuits, tokenId, to, ref, payload)
  payments  — container payments table (paid() gate for hub + viewer shells)

Writes are fork-only in this build (same as /api/tapeout); reads work on both.
"""
from __future__ import annotations

import hashlib
import json
import subprocess

CAST = "/root/.foundry/bin/cast"

FORK = "http://127.0.0.1:8545"
MAIN = "https://xlayerrpc.okx.com"  # UA-filtered for urllib; use via curl/cast

CONTRACTS = {
    196: {
        "opener": "0x536adD8F30f03b69f6fbF29d425A816A0dC50106",
        "registry": "0xd6EFb7adCc9c83dC4924Ad56f6a8E4e969b9ADB6",
        "domain": "0x68809Fd2fb343aA57D0aeB7f33Defe477c9666f9",
        "hub": "0xe61A9C7213a6Aa616C246a2B569e555B417b25ee",
        "payments": "0x13b8AFa4Fd1b29B09D23A57A75ba8D3078d44858",
    }
}

OPEN_FEE_WEI = 80_000_000_000_000_000  # opener FEE() = 0.08 OKB, one-off per container
CHUNK_MAX = 24_000  # putFile first-chunk cap (TAP-10 §7.2)


def _rpc(url: str, method: str, params: list):
    import urllib.request
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode()
    req = urllib.request.Request(url, body, {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read())


def _call(url: str, to: str, sig: str, *args, ret: str = None):
    """eth_call via cast (handles UA quirks + ABI encoding)."""
    cmd = [CAST, "call", to, f"{sig}({ret})" if ret else sig, *map(str, args), "--rpc-url", url]
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    if p.returncode != 0:
        raise RuntimeError(p.stderr.strip()[-300:] or "cast call failed")
    return p.stdout.strip()


def _send(url: str, key: str, to: str, sig: str, *args, value: str = None):
    cmd = [CAST, "send", to, sig, *map(str, args), "--private-key", key,
           "--rpc-url", url, "--json"]
    if value:
        cmd += ["--value", value]
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
    out = p.stdout + p.stderr
    try:
        j = json.loads(p.stdout)
        ok = str(j.get("status")) in ("1", "0x1")
        return {"ok": ok, "tx": j.get("transactionHash"), "out": out[-500:]}
    except json.JSONDecodeError:
        return {"ok": "status               1" in out, "tx": None, "out": out[-500:]}


def _key() -> str:
    return json.load(open("/root/.secrets/burner_pool.json"))["16"]["key"]


# ── resolve ──────────────────────────────────────────────────────────────────

def resolve(url: str, chain: int, circuits: str, tid: int) -> dict:
    c = CONTRACTS[chain]
    container = _call(url, c["opener"], "accountOf(address,uint256)", circuits, tid, ret="address")
    opened = _call(url, c["opener"], "isOpened(address,uint256)", circuits, tid, ret="bool") == "true"
    paid = _call(url, c["payments"], "paid(address)", container, ret="bool") == "true"
    out = {"container": container, "opened": opened, "paid": paid, "openFee": OPEN_FEE_WEI}
    if opened:
        n = int(_call(url, c["registry"], "pathCount(address)", container, ret="uint256"))
        paths = _call(url, c["registry"], "pathsRange(address,uint256,uint256)",
                      container, 0, max(n, 1), ret="string[]")
        out["pathCount"] = n
        out["paths"] = json.loads(paths) if paths.startswith("[") else paths
    return out


# ── site builder ─────────────────────────────────────────────────────────────

def build_site(info: dict, netlist_hex: str, truth: list[dict] | None = None) -> tuple[str, str]:
    """index.html for a compiled circuit -> (content_type, html). info.gates may be a count."""
    from . import tap02_reference as R
    gates = info.get("gates")
    if gates and isinstance(gates, int):
        els = R.decode(bytes.fromhex(netlist_hex), info["nIn"])
        gates = []
        for i, e in enumerate(els):
            op = {0: "NAND", 1: "LATCH"}.get(e.op, "REF")
            gates.append({"i": i, "op": op, "ins": e.ins, "out": e.first_out})
    rows = ""
    for g in gates or []:
        rows += (f"<tr><td>{g['i']}</td><td>{g['op']}</td><td>{', '.join(map(str, g['ins']))}"
                 f"</td><td>{g['out']}</td></tr>")
    trows = ""
    for t in (truth or []):
        trows += (f"<tr><td>{','.join(map(str, t['inputs']))}</td><td>{','.join(map(str, t['outputs']))}"
                  f"</td></tr>")
    html = f"""<!doctype html><html><head><meta charset="utf-8">
<title>{info.get('name', 'circuit')} — TapeForge</title>
<style>body{{font-family:monospace;max-width:760px;margin:2rem auto;padding:0 1rem;background:#111;color:#ddd}}
table{{border-collapse:collapse}} td,th{{border:1px solid #444;padding:4px 10px;font-size:13px}}
code{{color:#9cf}} a{{color:#7bf}}</style></head><body>
<h1>⚡ {info.get('name', 'circuit')}</h1>
<p>Compiled from Verilog by <a href="https://github.com/Alfonova-Node/tapeforge">TapeForge</a>
→ TAP-02 netlist, tape-out on X Layer (chain 196).</p>
<h2>Stats</h2>
<p>inputs={info.get('nIn')} outputs={info.get('nOut')} state={info.get('nState', 0)}
signals={info.get('n_signals')} gates={len(gates or [])}</p>
<h2>Gate map</h2>
<table><tr><th>#</th><th>op</th><th>ins</th><th>out</th></tr>{rows}</table>
{f'<h2>Truth table (on-chain eval)</h2><table><tr><th>in</th><th>out</th></tr>{trows}</table>' if trows else ''}
<h2>Netlist (TAP-02 hex)</h2>
<p><code>{netlist_hex}</code></p>
<p>sha256(netlist) = <code>{hashlib.sha256(bytes.fromhex(netlist_hex)).hexdigest()}</code></p>
</body></html>"""
    return "text/html; charset=utf-8", html


# ── publish / read ───────────────────────────────────────────────────────────

def publish(url: str, key: str, chain: int, container: str, path: str,
            content_type: str, data: bytes) -> dict:
    c = CONTRACTS[chain]
    if len(data) > CHUNK_MAX:
        return {"ok": False, "error": f"{len(data)} bytes > {CHUNK_MAX} single-chunk cap"}
    sha = "0x" + hashlib.sha256(data).hexdigest()
    hexdata = "0x" + data.hex()
    r = _send(url, key, c["registry"], "putFile(address,string,string,bytes32,bytes)",
              container, path, content_type, sha, hexdata)
    return r


def read(url: str, chain: int, container: str, path: str) -> dict:
    c = CONTRACTS[chain]
    size, ct, sha, upd, chunks = _call(
        url, c["registry"], "fileInfo(address,string)", container, path,
        ret="uint256,string,bytes32,uint256,uint256").split("\n")
    size = int(size)
    if size == 0:
        return {"ok": False, "error": "file not found"}
    body = _call(url, c["registry"], "read(address,string)", container, path, ret="bytes")
    data = bytes.fromhex(body.removeprefix("0x"))
    ok = hashlib.sha256(data).hexdigest() == sha.removeprefix("0x")
    return {"ok": True, "size": size, "contentType": ct, "sha": sha,
            "shaOk": ok, "content": data.decode("utf-8", "replace")}


# ── TapeSend ─────────────────────────────────────────────────────────────────

def endpoint_id(chain: int, container: str) -> str:
    """bytes32: uint32(0) ‖ uint64(chainId) ‖ container."""
    return "0x" + format(0, "08x") + format(chain, "016x") + container[2:].lower()


def ts_payload(subject: str, body: str) -> bytes:
    """Public message (kind 0x00): TS\x02\x00 header + JSON content."""
    content = json.dumps({"v": 1, "kind": "message", "subject": subject, "body": body},
                         ensure_ascii=False).encode()
    return b"TS\x02\x00" + content


def tapesend(url: str, key: str, chain: int, circuits: str, tid: int,
             to_container: str, subject: str, body: str, ref: str = None) -> dict:
    c = CONTRACTS[chain]
    to = endpoint_id(chain, to_container)
    payload = "0x" + ts_payload(subject, body).hex()
    ref = ref or ("0x" + hashlib.sha256(f"{subject}{body}".encode()).hexdigest()[:64])
    return _send(url, key, c["hub"], "send(address,uint256,bytes32,bytes32,bytes)",
                 circuits, tid, to, ref, payload)
