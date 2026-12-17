"""Integration tests for MCP Server (stdio + HTTP JSON-RPC 2.0) and Client lifecycle."""
from __future__ import annotations

import json
import subprocess
import sys
import threading
import unittest
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SERVER_SCRIPT = ROOT / "mcp_server.py"
CLIENT_DEMO = ROOT / "examples" / "mcp_client_demo.py"

sys.path.insert(0, str(ROOT))
import mcp_server  # noqa: E402


class TestMCPStdioLifecycle(unittest.TestCase):
    def test_stdio_handshake_discovery_call_resources_and_fault_tolerance(self):
        proc = subprocess.Popen(
            [sys.executable, "-B", str(SERVER_SCRIPT), "--transport", "stdio", "--stdlib-only"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
        )
        assert proc.stdin is not None and proc.stdout is not None

        def rpc(req_id: int, method: str, params: dict | None = None) -> dict:
            msg = {"jsonrpc": "2.0", "id": req_id, "method": method, "params": params or {}}
            proc.stdin.write(json.dumps(msg, ensure_ascii=False) + "\n")
            proc.stdin.flush()
            return json.loads(proc.stdout.readline())

        try:
            # 1. initialize handshake + initialized notification
            init_resp = rpc(
                1,
                "initialize",
                {
                    "protocolVersion": "2024-11-05",
                    "capabilities": {},
                    "clientInfo": {"name": "unittest", "version": "1.0"},
                },
            )
            self.assertEqual(init_resp["result"]["serverInfo"]["name"], "ecommerce-ai-skills")
            proc.stdin.write(json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}) + "\n")
            proc.stdin.flush()

            # 2. tools/list discovery
            list_resp = rpc(2, "tools/list")
            tool_names = {t["name"] for t in list_resp["result"]["tools"]}
            self.assertEqual(
                tool_names,
                {"analyze_customer_reviews", "audit_ad_copy", "audit_video_storyboard"},
            )

            # 3. tools/call: analyze_customer_reviews
            res_op = rpc(
                3,
                "tools/call",
                {
                    "name": "analyze_customer_reviews",
                    "arguments": {
                        "reviews_text": "1. 非常满意，保温很好\n2. 2分 包装破损漏水",
                        "product_name": "保温杯",
                    },
                },
            )
            self.assertFalse(res_op["result"]["isError"])
            op_payload = json.loads(res_op["result"]["content"][0]["text"])
            self.assertEqual(op_payload["sentiment_summary"]["positive"], 1)
            self.assertEqual(op_payload["sentiment_summary"]["negative"], 1)

            # 4. tools/call: audit_ad_copy (blocks superlative + wrong price)
            res_ad = rpc(
                4,
                "tools/call",
                {
                    "name": "audit_ad_copy",
                    "arguments": {
                        "copy_text": "最大承重 150 公斤，全网最便宜只要 39 元",
                        "facts_text": "售价 59 元，净重 2.1 公斤",
                    },
                },
            )
            self.assertFalse(res_ad["result"]["isError"])
            ad_payload = json.loads(res_ad["result"]["content"][0]["text"])
            self.assertTrue(ad_payload["blocked"])

            # 5. tools/call: audit_video_storyboard
            sb_path = ROOT / "skills" / "ad-compliance-gate" / "examples" / "sample_storyboard.json"
            res_sb = rpc(
                5,
                "tools/call",
                {
                    "name": "audit_video_storyboard",
                    "arguments": {"storyboard_json": sb_path.read_text(encoding="utf-8")},
                },
            )
            self.assertFalse(res_sb["result"]["isError"])
            sb_payload = json.loads(res_sb["result"]["content"][0]["text"])
            self.assertTrue(sb_payload["blocked"])

            # 6. Fault tolerance: invalid args return isError=True (server stays alive)
            bad_args = rpc(
                6,
                "tools/call",
                {"name": "audit_ad_copy", "arguments": {"copy_text": ""}},
            )
            self.assertTrue(bad_args["result"]["isError"])

            # Unknown tool returns JSON-RPC -32601
            unknown = rpc(7, "tools/call", {"name": "no_such_tool", "arguments": {}})
            self.assertEqual(unknown["error"]["code"], -32601)

            # 7. resources/list & resources/read
            res_list = rpc(8, "resources/list")
            uris = [r["uri"] for r in res_list["result"]["resources"]]
            self.assertIn("skill://ad-compliance-gate/rules-guide", uris)
            res_read = rpc(9, "resources/read", {"uri": "skill://ad-compliance-gate/rules-guide"})
            self.assertIn("防假阳性", res_read["result"]["contents"][0]["text"])
        finally:
            if proc.stdin and not proc.stdin.closed:
                proc.stdin.close()
            if proc.stdout:
                proc.stdout.close()
            if proc.stderr:
                proc.stderr.close()
            proc.wait(timeout=5)
            self.assertEqual(proc.returncode, 0)


class TestMCPHttpTransport(unittest.TestCase):
    def test_http_healthz_and_jsonrpc_dispatch(self):
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

        class _TestHandler(BaseHTTPRequestHandler):
            def _send(self, code: int, body: dict) -> None:
                raw = json.dumps(body, ensure_ascii=False).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_GET(self) -> None:  # noqa: N802
                if self.path == "/healthz":
                    self._send(200, {"status": "ok", "tools": [t["name"] for t in mcp_server.TOOLS_REGISTRY]})
                else:
                    self._send(404, {"error": "not found"})

            def do_POST(self) -> None:  # noqa: N802
                length = int(self.headers.get("Content-Length") or 0)
                msg = json.loads(self.rfile.read(length).decode("utf-8"))
                resp = mcp_server.handle_jsonrpc_message(msg)
                self._send(200, resp or {})

            def log_message(self, fmt: str, *args) -> None:
                pass

        srv = ThreadingHTTPServer(("127.0.0.1", 0), _TestHandler)
        port = srv.server_address[1]
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/healthz", timeout=3) as r:
                health = json.loads(r.read().decode("utf-8"))
            self.assertEqual(health["status"], "ok")
            self.assertEqual(len(health["tools"]), 3)

            req = urllib.request.Request(
                f"http://127.0.0.1:{port}/mcp",
                data=json.dumps({"jsonrpc": "2.0", "id": 10, "method": "tools/list"}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=3) as r:
                resp = json.loads(r.read().decode("utf-8"))
            self.assertEqual(len(resp["result"]["tools"]), 3)
        finally:
            srv.shutdown()
            srv.server_close()


class TestMCPClientDemoScript(unittest.TestCase):
    def test_client_demo_runs_cleanly(self):
        proc = subprocess.run(
            [sys.executable, "-B", str(CLIENT_DEMO)],
            text=True,
            encoding="utf-8",
            capture_output=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("MCP 握手成功", proc.stdout)
        self.assertIn("工具发现", proc.stdout)
        self.assertIn("isError = True", proc.stdout)


if __name__ == "__main__":
    unittest.main(verbosity=2)
