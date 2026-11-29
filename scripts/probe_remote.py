"""
Call a deployed RippleMCP server's tools from a terminal.
Set RIPPLE_SKIP_SCAN=1 to query without re-scanning (a scan replaces the graph).
"""

import asyncio
import os
import sys
import time

from fastmcp import Client
from fastmcp.exceptions import ToolError

URL = os.environ.get("RIPPLE_URL")
TOKEN = os.environ.get("RIPPLE_TOKEN")
SKIP_SCAN = bool(os.environ.get("RIPPLE_SKIP_SCAN"))
ENTITY = sys.argv[1] if len(sys.argv) > 1 else "GET /health"


def pick(data, *keys):
    return {k: data.get(k) for k in keys} if isinstance(data, dict) else data


async def call(client, name, **args):
    started = time.perf_counter()
    try:
        result = await client.call_tool(name, args)
    except ToolError as exc:
        print(f"\n== {name}: tool error: {exc}")
        return None
    print(f"\n== {name} ({time.perf_counter() - started:.1f}s)")
    return result.structured_content


async def run(client) -> None:
    s = await call(client, "status")
    print(pick(s, "store_ok", "store_error", "graph_empty", "repo", "scanning"))
    print("nodes:", (s or {}).get("nodes"))

    r = None if SKIP_SCAN else await call(client, "scan_repo")
    if r:
        print(pick(r, "status", "message"))
        print(
            pick(
                r.get("summary") or {},
                "files_scanned",
                "files_excluded",
                "parse_error_count",
                "nodes",
                "edges",
                "duration_seconds",
            )
        )

    w = await call(client, "what_breaks_if_i_change", entity=ENTITY)
    if w:
        print(pick(w, "status", "message"))
        if w.get("risk"):
            print("risk:", pick(w["risk"], "score", "level"))
        for group in ("functions", "endpoints", "tables", "tests"):
            print(group, (w.get(group) or {}).get("total"))
        print("candidates:", [c["id"] for c in w.get("candidates", [])][:8])


async def main() -> int:
    if not URL or not TOKEN:
        print("set RIPPLE_URL (https://<service>.onrender.com/mcp) and RIPPLE_TOKEN")
        print("load the token with: read -rs RIPPLE_TOKEN; export RIPPLE_TOKEN")
        return 2
    try:
        async with Client(URL, auth=TOKEN, timeout=180, init_timeout=120) as client:
            await run(client)
    except Exception as exc:  # noqa: BLE001
        print(f"could not talk to {URL}: {type(exc).__name__}: {exc}")
        print("a wrong token, an unreachable server or a cold start can end here")
        return 1
    return 0


sys.exit(asyncio.run(main()))
