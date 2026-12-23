"""Operator-only read queries to separately installed local provider MCP servers."""

import argparse
import asyncio
import json
import os
import sqlite3
import tempfile
from pathlib import Path

from depvoyage import graph


async def query(name, executable, workspace, question):
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    if name == "graphify":
        args = ["--graph", str(workspace / "graphify-out/graph.json")]
        tool = "query_graph"
        params = {"question": question, "token_budget": 1000}
    else:
        args = ["mcp", str(workspace), "--transport", "stdio"]
        tool = "search_codebase"
        params = {"query": question, "limit": 5, "repo": "all"}
    with tempfile.TemporaryDirectory() as home:
        env = {"HOME": home, "PATH": os.defpath, "DO_NOT_TRACK": "1", "REPOWISE_TELEMETRY": "0"}
        server = StdioServerParameters(
            command=str(executable.resolve(strict=True)), args=args, cwd=workspace, env=env
        )
        async with stdio_client(server) as (rx, tx), ClientSession(rx, tx) as session:
            info = await session.initialize()
            tools = {t.name for t in (await session.list_tools()).tools}
            if tool not in tools:
                raise ValueError("Missing provider tool")
            answer = await session.call_tool(tool, params)
            if getattr(answer, "is_error", getattr(answer, "isError", True)):
                raise ValueError("Provider rejected query")
            value = "\n".join(c.text for c in answer.content if c.type == "text")
            return {
                "tool": tool,
                "version": (getattr(info, "server_info", None) or info.serverInfo).version,
                "untrusted_result": value[:6000],
                "truncated": len(value) > 6000,
            }


async def federate(args):
    responses = {}
    for name in ("graphify", "repowise"):
        binary = getattr(args, name)
        if binary:
            try:
                responses[name] = await asyncio.wait_for(
                    query(name, binary, args.workspace.resolve(), args.query), timeout=60
                )
            except Exception as exc:  # noqa: BLE001 - isolate SDK-specific transport errors
                responses[name] = {"error": type(exc).__name__}
    return responses


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("workspace", type=Path)
    parser.add_argument("query")
    parser.add_argument("--db", type=Path)
    parser.add_argument("--graphify", type=Path)
    parser.add_argument("--repowise", type=Path)
    args = parser.parse_args()
    if not (args.graphify or args.repowise) or not args.workspace.is_dir() or not 0 < len(args.query) <= 512:
        parser.error("Supply a trusted workspace, short query and at least one local MCP executable")
    if (args.workspace / "pyvenv.cfg").exists():
        parser.error("Expected a provider workspace")
    responses = asyncio.run(federate(args))
    if args.db:
        db = sqlite3.connect(args.db.resolve().as_uri() + "?mode=ro", uri=True)
        try:
            responses["snapshot"] = graph.run(db, "explore_dependencies", query=args.query)
        finally:
            db.close()
    print(json.dumps(responses, indent=2))
    if any("error" in v for v in responses.values()):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
