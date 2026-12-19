#!/usr/bin/env python3
"""A whole Rushcut director: JSON-RPC 2.0 over stdio, no Rushcut import.

Plans the main input up to the profile's length cap, trims 10% off the last
clip on every refine and scores itself 7/10. Use: --director "exec:python <this file>"
"""
import json
import sys


def plan(ctx, analysis, profile):
    source = analysis["sources"][0]
    caps = [source["duration_seconds"], (profile.get("quality") or {}).get("length_s"),
            (profile.get("shorts") or {}).get("max_seconds")]
    out = min(float(cap) for cap in caps if cap is not None)
    return {"schema": "rushcut.edit/v1", "version": 1,
            "segments": [{"source": source["path"], "in": 0.0, "out": round(out, 3)}]}


def refine(ctx, edit, feedback):
    last = dict(edit["segments"][-1])
    last["out"] = round(last["in"] + 0.9 * (last["out"] - last["in"]), 3)
    return {**edit, "version": int(edit.get("version") or 1) + 1,
            "segments": edit["segments"][:-1] + [last]}


METHODS = {
    "capabilities": lambda: {"name": "minimal", "protocol": "rushcut.director/v1",
                             "outputs": ["longform", "short"], "can_refine": True, "can_score": True},
    "plan": plan,
    "refine": refine,
    "score": lambda ctx, edit, renders: {"score": 7.0, "reasons": ["minimal director"]},
}

for line in sys.stdin:
    if not line.strip():
        continue
    try:
        req = json.loads(line)
    except json.JSONDecodeError:
        print(json.dumps({"jsonrpc": "2.0", "id": None,
                          "error": {"code": -32700, "message": "Parse error"}}), flush=True)
        continue
    reply = {"jsonrpc": "2.0", "id": req.get("id")}
    method = METHODS.get(req.get("method"))
    try:
        if method is None:
            reply["error"] = {"code": -32601, "message": f"Method not found: {req.get('method')}"}
        else:
            reply["result"] = method(**(req.get("params") or {}))
    except Exception as exc:  # a director failure goes back to Rushcut as -32000
        reply["error"] = {"code": -32000, "message": str(exc)}
    print(json.dumps(reply), flush=True)
