#!/usr/bin/env python3
"""MCP Server for E-Commerce AI Skills (ecommerce-opinion-brief + ad-compliance-gate).

Supports two runtimes seamlessly:
1. Official MCP Python SDK (`mcp.server.fastmcp.FastMCP`) when `mcp>=1.2.0` is installed
   (recommended for production with stdio / streamable-http / sse transports).
2. Built-in zero-dependency JSON-RPC 2.0 MCP runtime (Python 3.9+ stdlib only) when `mcp`
   is not installed — allowing instant local testing, CI checks, and lightweight Docker runs.

Usage:
  python mcp_server.py --transport stdio
  python mcp_server.py --transport http --host 0.0.0.0 --port 8000
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent
OPINION_SCRIPT_DIR = ROOT / "skills" / "ecommerce-opinion-brief" / "scripts"
COMPLIANCE_SCRIPT_DIR = ROOT / "skills" / "ad-compliance-gate" / "scripts"


def _load_module(name: str, file_path: Path):
    spec = importlib.util.spec_from_file_location(name, str(file_path))
    if spec is None or spec.loader is None:
        raise ImportError(f"Cannot load module {name} from {file_path}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


_opinion_mod = _load_module("analyze_opinions", OPINION_SCRIPT_DIR / "analyze_opinions.py")
_compliance_mod = _load_module("check_compliance", COMPLIANCE_SCRIPT_DIR / "check_compliance.py")

PROTOCOL_VERSION = "2024-11-05"
SERVER_INFO = {"name": "ecommerce-ai-skills", "version": "1.0.0"}


# ---------------------------------------------------------------------------
# Tool implementations (shared by FastMCP and zero-dep JSON-RPC runtime)
# ---------------------------------------------------------------------------
def tool_analyze_customer_reviews(
    reviews_text: str = "",
    file_path: str = "",
    product_name: str = "",
    top_quotes: int = 5,
) -> dict[str, Any]:
    """Clean, deduplicate, classify sentiment, and extract risk/opportunity signals from reviews."""
    if not reviews_text.strip() and not file_path.strip():
        raise ValueError("必须提供 reviews_text（评论文本）或 file_path（.txt/.csv/.tsv/.xlsx 路径）之一。")

    if file_path.strip():
        parsed = _opinion_mod.load_input(file_path.strip(), product_name)
    else:
        parsed = _opinion_mod._parse_plain_text(reviews_text, product_name)
    return _opinion_mod.analyze(parsed, top_quotes=max(1, int(top_quotes)))


def tool_audit_ad_copy(
    copy_text: str,
    facts_text: str = "",
) -> dict[str, Any]:
    """Run Advertising Law, promo-date, and price-fact compliance checks on marketing copy."""
    if not (copy_text or "").strip():
        raise ValueError("copy_text 不能为空，请传入待校验的营销文案。")
    return _compliance_mod.validate_copy(copy_text, facts_text or "")


def tool_audit_video_storyboard(
    storyboard_json: str,
) -> dict[str, Any]:
    """Run pre-render compliance gate checks on short-video storyboard JSON."""
    if not (storyboard_json or "").strip():
        raise ValueError("storyboard_json 不能为空，请传入分镜 JSON 字符串。")
    try:
        payload = json.loads(storyboard_json)
    except json.JSONDecodeError as exc:
        raise ValueError(f"storyboard_json 不是合法 JSON：{exc}") from exc
    if not isinstance(payload, dict):
        raise ValueError("storyboard_json 顶层必须是 JSON 对象（包含 facts 与 shots 字段）。")
    return _compliance_mod.validate_storyboard(payload)


# ---------------------------------------------------------------------------
# Tool & Resource Registry (Schema metadata for discovery: tools/list)
# ---------------------------------------------------------------------------
TOOLS_REGISTRY: list[dict[str, Any]] = [
    {
        "name": "analyze_customer_reviews",
        "description": (
            "清洗并分析电商商品评论（支持纯文本或 .txt/.csv/.tsv/.xlsx 文件路径），"
            "自动执行幂等去重、否定翻转情感判定、星级矛盾检测及风险/商机聚类，输出带行号溯源的精确统计。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "reviews_text": {
                    "type": "string",
                    "description": "直接粘贴的多行评论文本（支持纯文本或「昵称|星级|商品|内容」格式）。与 file_path 二选一。",
                },
                "file_path": {
                    "type": "string",
                    "description": "本地评论文件路径（支持 .txt / .csv / .tsv / .xlsx）。与 reviews_text 二选一。",
                },
                "product_name": {
                    "type": "string",
                    "description": "默认商品名称（当表格或文本未指定商品列时使用）。",
                },
                "top_quotes": {
                    "type": "integer",
                    "default": 5,
                    "description": "每个风险/商机维度最多返回的原话引用条数。",
                },
            },
        },
        "handler": tool_analyze_customer_reviews,
    },
    {
        "name": "audit_ad_copy",
        "description": (
            "对小红书/抖音/私域营销文案执行广告法极限词（负向断言防误杀参数和序数）、"
            "促销活动期校验（排除计量单位防漏报）以及价格与商品事实 facts 的强一致拦截校验。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "copy_text": {
                    "type": "string",
                    "description": "待校验的营销文案正文（支持多行）。",
                },
                "facts_text": {
                    "type": "string",
                    "description": "商品库真实事实描述（用于核对核定价格与活动起止日期，如「售价 129 元，净重 2.1 公斤」）。",
                },
            },
            "required": ["copy_text"],
        },
        "handler": tool_audit_ad_copy,
    },
    {
        "name": "audit_video_storyboard",
        "description": (
            "对短视频分镜 JSON（含 facts 与 shots）执行出片前合规门禁：检查单镜/总时长、"
            "口播静音风险、广告法极限词、促销期、价格强一致以及价格卡领券条件。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "storyboard_json": {
                    "type": "string",
                    "description": "包含 facts 与 shots 数组的完整分镜 JSON 字符串。",
                },
            },
            "required": ["storyboard_json"],
        },
        "handler": tool_audit_video_storyboard,
    },
]

TOOL_HANDLERS = {item["name"]: item["handler"] for item in TOOLS_REGISTRY}

RESOURCES_REGISTRY: list[dict[str, Any]] = [
    {
        "uri": "skill://ecommerce-opinion-brief/template",
        "name": "舆情与商机简报标准模板",
        "description": "标准化电商舆情简报 Markdown 模板，要求所有数字来自脚本、痛点附原话行号。",
        "mimeType": "text/markdown",
        "path": ROOT / "skills" / "ecommerce-opinion-brief" / "references" / "brief-template.md",
    },
    {
        "uri": "skill://ad-compliance-gate/rules-guide",
        "name": "广告法合规门禁与改写指南",
        "description": "解释 block/warn 级别、防假阳/假阴正则设计及违规词合规改写对照表。",
        "mimeType": "text/markdown",
        "path": ROOT / "skills" / "ad-compliance-gate" / "references" / "rules-guide.md",
    },
]


# ---------------------------------------------------------------------------
# Built-in JSON-RPC 2.0 MCP Protocol Dispatcher (zero external dependency)
# ---------------------------------------------------------------------------
def handle_jsonrpc_message(msg: dict[str, Any]) -> dict[str, Any] | None:
    """Process one MCP JSON-RPC 2.0 message. Returns None for notifications."""
    req_id = msg.get("id")
    method = msg.get("method", "")
    params = msg.get("params") or {}

    # Notifications (no id) must not emit a response per JSON-RPC 2.0 spec
    if req_id is None and method.startswith("notifications/"):
        return None

    def ok(result: Any) -> dict[str, Any]:
        return {"jsonrpc": "2.0", "id": req_id, "result": result}

    def err(code: int, message: str) -> dict[str, Any]:
        return {"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}}

    if method == "initialize":
        return ok(
            {
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": {
                    "tools": {"listChanged": False},
                    "resources": {"subscribe": False, "listChanged": False},
                },
                "serverInfo": SERVER_INFO,
            }
        )

    if method == "ping":
        return ok({})

    if method == "tools/list":
        return ok(
            {
                "tools": [
                    {
                        "name": t["name"],
                        "description": t["description"],
                        "inputSchema": t["inputSchema"],
                    }
                    for t in TOOLS_REGISTRY
                ]
            }
        )

    if method == "tools/call":
        name = params.get("name")
        arguments = params.get("arguments") or {}
        if not name or name not in TOOL_HANDLERS:
            return err(-32601, f"未知工具：{name}")
        if not isinstance(arguments, dict):
            return err(-32602, "arguments 必须是 JSON 对象")
        try:
            result = TOOL_HANDLERS[name](**arguments)
            return ok(
                {
                    "content": [
                        {
                            "type": "text",
                            "text": json.dumps(result, ensure_ascii=False, indent=2),
                        }
                    ],
                    "structuredContent": result,
                    "isError": False,
                }
            )
        except Exception as exc:  # noqa: BLE001 - Fault-tolerant tool boundary
            return ok(
                {
                    "content": [
                        {
                            "type": "text",
                            "text": json.dumps(
                                {"status": "error", "error": str(exc)},
                                ensure_ascii=False,
                            ),
                        }
                    ],
                    "isError": True,
                }
            )

    if method == "resources/list":
        return ok(
            {
                "resources": [
                    {
                        "uri": r["uri"],
                        "name": r["name"],
                        "description": r["description"],
                        "mimeType": r["mimeType"],
                    }
                    for r in RESOURCES_REGISTRY
                ]
            }
        )

    if method == "resources/read":
        uri = params.get("uri", "")
        res = next((r for r in RESOURCES_REGISTRY if r["uri"] == uri), None)
        if not res:
            return err(-32002, f"资源不存在：{uri}")
        text = res["path"].read_text(encoding="utf-8")
        return ok(
            {
                "contents": [
                    {
                        "uri": res["uri"],
                        "mimeType": res["mimeType"],
                        "text": text,
                    }
                ]
            }
        )

    return err(-32601, f"不支持的 MCP 方法：{method}")


def run_stdlib_stdio() -> int:
    """Line-delimited JSON-RPC 2.0 over stdin/stdout (MCP stdio transport)."""
    if hasattr(sys.stdin, "reconfigure"):
        sys.stdin.reconfigure(encoding="utf-8")
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    for raw_line in sys.stdin:
        line = raw_line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError as exc:
            resp = {
                "jsonrpc": "2.0",
                "id": None,
                "error": {"code": -32700, "message": f"JSON 解析失败：{exc}"},
            }
            sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
            sys.stdout.flush()
            continue

        resp = handle_jsonrpc_message(msg)
        if resp is not None:
            sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
            sys.stdout.flush()
    return 0


def run_stdlib_http(host: str, port: int) -> int:
    """Lightweight HTTP JSON-RPC MCP endpoint + /healthz probe for container readiness."""

    class MCPHandler(BaseHTTPRequestHandler):
        def _send_json(self, code: int, payload: Any) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:  # noqa: N802
            if self.path in ("/healthz", "/health"):
                self._send_json(
                    200,
                    {
                        "status": "ok",
                        "server": SERVER_INFO,
                        "runtime": "stdlib-jsonrpc-http",
                        "tools": [t["name"] for t in TOOLS_REGISTRY],
                    },
                )
            else:
                self._send_json(404, {"error": "Not found; POST JSON-RPC 2.0 to /mcp"})

        def do_POST(self) -> None:  # noqa: N802
            if self.path not in ("/mcp", "/"):
                self._send_json(404, {"error": "POST JSON-RPC 2.0 requests to /mcp"})
                return
            length = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(length).decode("utf-8", errors="replace")
            try:
                msg = json.loads(raw)
            except json.JSONDecodeError as exc:
                self._send_json(
                    400,
                    {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": str(exc)}},
                )
                return
            resp = handle_jsonrpc_message(msg)
            if resp is None:
                self.send_response(202)
                self.end_headers()
            else:
                self._send_json(200, resp)

        def log_message(self, fmt: str, *args: Any) -> None:
            sys.stderr.write(f"[mcp-http] {fmt % args}\n")

    server = ThreadingHTTPServer((host, port), MCPHandler)
    sys.stderr.write(f"MCP HTTP server listening on http://{host}:{port}/mcp (health: /healthz)\n")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


# ---------------------------------------------------------------------------
# Official FastMCP Runtime (used automatically when `mcp` package is installed)
# ---------------------------------------------------------------------------
def try_run_fastmcp(transport: str, host: str, port: int) -> bool:
    try:
        import inspect
        from mcp.server.fastmcp import FastMCP
    except ImportError:
        return False

    try:
        mcp = FastMCP("ecommerce-ai-skills", host=host, port=port)
    except TypeError:
        mcp = FastMCP("ecommerce-ai-skills")
        if hasattr(mcp, "settings"):
            mcp.settings.host = host
            mcp.settings.port = port

    @mcp.tool(description=TOOLS_REGISTRY[0]["description"])
    def analyze_customer_reviews(
        reviews_text: str = "",
        file_path: str = "",
        product_name: str = "",
        top_quotes: int = 5,
    ) -> dict[str, Any]:
        return tool_analyze_customer_reviews(reviews_text, file_path, product_name, top_quotes)

    @mcp.tool(description=TOOLS_REGISTRY[1]["description"])
    def audit_ad_copy(copy_text: str, facts_text: str = "") -> dict[str, Any]:
        return tool_audit_ad_copy(copy_text, facts_text)

    @mcp.tool(description=TOOLS_REGISTRY[2]["description"])
    def audit_video_storyboard(storyboard_json: str) -> dict[str, Any]:
        return tool_audit_video_storyboard(storyboard_json)

    @mcp.resource("skill://ecommerce-opinion-brief/template")
    def opinion_brief_template() -> str:
        return RESOURCES_REGISTRY[0]["path"].read_text(encoding="utf-8")

    @mcp.resource("skill://ad-compliance-gate/rules-guide")
    def compliance_rules_guide() -> str:
        return RESOURCES_REGISTRY[1]["path"].read_text(encoding="utf-8")

    if transport == "stdio":
        mcp.run(transport="stdio")
        return True

    if transport == "sse":
        mcp.run(transport="sse")
        return True

    # Handle HTTP / Streamable HTTP across different mcp SDK versions
    run_src = ""
    try:
        run_src = inspect.getsource(mcp.run)
    except Exception:  # noqa: BLE001
        pass

    for candidate in ("streamable-http", "streamable_http"):
        if candidate in run_src:
            mcp.run(transport=candidate)
            return True

    if hasattr(mcp, "streamable_http_app"):
        import uvicorn
        uvicorn.run(mcp.streamable_http_app(), host=host, port=port)
        return True

    # Older FastMCP versions only expose stdio/sse in run(): fall back to built-in HTTP JSON-RPC runtime
    sys.stderr.write(
        "[mcp_server] Installed `mcp` SDK version does not support streamable-http; "
        "using built-in HTTP JSON-RPC runtime (or pass --transport sse for FastMCP SSE).\n"
    )
    return False


def main() -> int:
    parser = argparse.ArgumentParser(description="MCP Server for E-Commerce AI Skills.")
    parser.add_argument(
        "--transport",
        choices=("stdio", "http", "streamable-http", "sse"),
        default=os.environ.get("MCP_TRANSPORT", "stdio"),
        help="Transport protocol (default: stdio)",
    )
    parser.add_argument("--host", default=os.environ.get("MCP_HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("MCP_PORT", "8000")))
    parser.add_argument(
        "--stdlib-only",
        action="store_true",
        help="Force built-in zero-dependency JSON-RPC runtime even if `mcp` SDK is installed.",
    )
    args = parser.parse_args()

    if not args.stdlib_only and try_run_fastmcp(args.transport, args.host, args.port):
        return 0

    if args.transport == "stdio":
        return run_stdlib_stdio()
    if args.transport in ("http", "streamable-http"):
        return run_stdlib_http(args.host, args.port)

    sys.stderr.write("SSE transport requires the official `mcp` package: pip install mcp>=1.2.0\n")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
