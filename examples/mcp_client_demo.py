#!/usr/bin/env python3
"""End-to-end MCP Client demonstration (connects to mcp_server.py over stdio).

Demonstrates the full MCP lifecycle that recruiters ask about:
  1. initialize + notifications/initialized handshake
  2. Tool discovery (`tools/list`)
  3. Tool scheduling & execution (`tools/call`)
  4. Fault-tolerant error handling (`isError=true` without crashing server)
  5. Resource discovery & reading (`resources/list`, `resources/read`)

Uses official `mcp` ClientSession when installed, or falls back cleanly to Python stdlib JSON-RPC 2.0.
"""
from __future__ import annotations

import asyncio
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SERVER_SCRIPT = ROOT / "mcp_server.py"


async def run_with_official_sdk() -> bool:
    try:
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client
    except ImportError:
        return False

    server_params = StdioServerParameters(
        command=sys.executable,
        args=["-B", str(SERVER_SCRIPT), "--transport", "stdio"],
    )
    async with stdio_client(server_params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()

            # 1. Tool Discovery
            tools_resp = await session.list_tools()
            print("【1. MCP 工具发现 (tools/list)】")
            for t in tools_resp.tools:
                print(f"  - {t.name}: {t.description[:50]}...")

            # 2. Tool Call: Review Analysis
            sample_csv = ROOT / "skills" / "ecommerce-opinion-brief" / "examples" / "sample_reviews.csv"
            res1 = await session.call_tool(
                "analyze_customer_reviews",
                arguments={"file_path": str(sample_csv)},
            )
            print("\n【2. 调用 analyze_customer_reviews】")
            print(res1.content[0].text[:400] + "\n...")

            # 3. Tool Call: Compliance Gate
            res2 = await session.call_tool(
                "audit_ad_copy",
                arguments={
                    "copy_text": "最大承重 150 公斤，全网最便宜限时特价 39 元！",
                    "facts_text": "售价 59 元，净重 2.1 公斤",
                },
            )
            print("\n【3. 调用 audit_ad_copy（合规拦截结果）】")
            print(res2.content[0].text)
    return True


def run_with_stdlib_jsonrpc() -> None:
    proc = subprocess.Popen(
        [sys.executable, "-B", str(SERVER_SCRIPT), "--transport", "stdio", "--stdlib-only"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
    )
    assert proc.stdin is not None and proc.stdout is not None

    req_id = 0

    def send_request(method: str, params: dict | None = None) -> dict:
        nonlocal req_id
        req_id += 1
        payload = {"jsonrpc": "2.0", "id": req_id, "method": method, "params": params or {}}
        proc.stdin.write(json.dumps(payload, ensure_ascii=False) + "\n")
        proc.stdin.flush()
        line = proc.stdout.readline()
        return json.loads(line)

    def send_notification(method: str) -> None:
        payload = {"jsonrpc": "2.0", "method": method}
        proc.stdin.write(json.dumps(payload, ensure_ascii=False) + "\n")
        proc.stdin.flush()

    try:
        # 1. Handshake
        init_res = send_request(
            "initialize",
            {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "demo-mcp-client", "version": "1.0.0"},
            },
        )
        send_notification("notifications/initialized")
        print("【1. MCP 握手成功】", init_res["result"]["serverInfo"])

        # 2. Tool Discovery
        tools_res = send_request("tools/list")
        print("\n【2. 工具发现 (tools/list)】")
        for t in tools_res["result"]["tools"]:
            print(f"  - {t['name']}: {t['description'][:48]}...")

        # 3. Call Opinion Tool
        sample_csv = ROOT / "skills" / "ecommerce-opinion-brief" / "examples" / "sample_reviews.csv"
        call1 = send_request(
            "tools/call",
            {"name": "analyze_customer_reviews", "arguments": {"file_path": str(sample_csv)}},
        )
        print("\n【3. 调用 analyze_customer_reviews】")
        print(call1["result"]["content"][0]["text"][:360] + "\n...")

        # 4. Call Compliance Tool
        call2 = send_request(
            "tools/call",
            {
                "name": "audit_ad_copy",
                "arguments": {
                    "copy_text": "第一感觉很稳，最大承重 150 公斤。全网最便宜限时特价 39 元！",
                    "facts_text": "售价 59 元，净重 2.1 公斤",
                },
            },
        )
        print("\n【4. 调用 audit_ad_copy】")
        print(call2["result"]["content"][0]["text"])

        # 5. Fault tolerance check
        bad_call = send_request(
            "tools/call",
            {"name": "audit_ad_copy", "arguments": {"copy_text": ""}},
        )
        print("\n【5. 容错测试 (isError=true，服务端不崩溃)】")
        print("  isError =", bad_call["result"]["isError"], "|", bad_call["result"]["content"][0]["text"])
    finally:
        if proc.stdin and not proc.stdin.closed:
            proc.stdin.close()
        if proc.stdout:
            proc.stdout.close()
        if proc.stderr:
            proc.stderr.close()
        proc.wait(timeout=5)


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    used_sdk = asyncio.run(run_with_official_sdk())
    if not used_sdk:
        run_with_stdlib_jsonrpc()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
