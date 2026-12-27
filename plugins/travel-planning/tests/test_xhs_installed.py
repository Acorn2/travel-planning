"""An extracted ZIP must support research without a checkout, globals or a real account."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
import zipfile

from test_package_plugin import package_plugin


class InstalledXhsTest(unittest.TestCase):
    def test_isolated_zip_against_loopback_mcp(self):
        calls = []
        handshakes, sessions, details = [], [], []

        class Server(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                req = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                if req["method"] != "initialize":
                    sessions.append((self.headers.get("Mcp-Session-Id"), self.headers.get("MCP-Protocol-Version")))
                if req["method"] == "notifications/initialized":
                    self.send_response(202)
                    self.end_headers()
                    return
                if req["method"] == "initialize":
                    handshakes.append(req["params"]["clientInfo"])
                    result = {"protocolVersion": "2025-03-26", "capabilities": {}}
                elif req["method"] == "tools/list":
                    result = {"tools": [{"name": name} for name in ("check_login_status", "search_feeds", "get_feed_detail")]}
                else:
                    tool = req["params"]["name"]
                    args = req["params"]["arguments"]
                    calls.append(tool)
                    if tool == "check_login_status":
                        result = {"content": [{"type": "text", "text": "已登录"}]}
                    elif tool == "search_feeds":
                        key = "n" + str(calls.count(tool))
                        result = {"structuredContent": {"filter_confirmation": "confirmed", "feeds": [
                            {"id": key, "xsecToken": "synthetic-private-value", "noteCard": {
                                "type": "normal", "displayTitle": args["keyword"],
                                "interactInfo": {"collectedCount": key[1:]}}}]}}
                    elif tool == "get_feed_detail":
                        details.append({key: value for key, value in args.items() if key != "xsec_token"})
                        result = {"structuredContent": {"data": {"note": {"noteId": args["feed_id"],
                            "desc": "停车场在东门", "interactInfo": {"commentCount": "1"}},
                            "comments": {"hasMore": False, "list": [
                                {"id": "question", "content": "能充电吗", "likeCount": "0", "subCommentCount": "0"}]}}}}
                    else:
                        self.send_error(400)
                        return
                body = json.dumps({"jsonrpc": "2.0", "id": req["id"], "result": result}).encode()
                self.send_response(200)
                if req["method"] == "initialize":
                    self.send_header("Mcp-Session-Id", "fixture-" + str(len(handshakes)))
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        with tempfile.TemporaryDirectory() as tmp, ThreadingHTTPServer(("127.0.0.1", 0), Server) as server:
            root = Path(tmp)
            archive = root / "fixture.zip"
            package_plugin.build_archive(package_plugin.DEFAULT_PLUGIN_DIR, archive, "bundle")
            with zipfile.ZipFile(archive) as package:
                for name in package.namelist():
                    parts = Path(name).parts
                    self.assertFalse({"web", "tests", ".env", ".travel-research", "__pycache__"}.intersection(parts))
                package.extractall(root)
            skills = root / "bundle/plugins/travel-planning/skills"
            workspace = root / "workspace"
            workspace.mkdir()
            (workspace / "manifest.json").write_text(json.dumps({"workspace_version": 1,
                "xhs_sample_profile": "standard", "xhs_detail_sampling_version": 1, "xhs_comment_research_version": 3}))
            (workspace / "selected-route.json").write_text(json.dumps({"id": "chosen", "cities": ["宜昌"]}))
            (workspace / "brief.json").write_text(json.dumps({"destination": "宜昌", "preferences": ["自驾"]}))
            env = {"HOME": tmp, "PATH": os.defpath, "XHS_MCP_URL": f"http://127.0.0.1:{server.server_port}/mcp",
                   "TRAVEL_XHS_MCP_HOME": str(root / "account"), "NO_PROXY": "127.0.0.1",
                   "XHS_SEARCH_MIN_INTERVAL": "0", "XHS_DETAIL_MIN_INTERVAL": "0"}
            for filename in ("scripts/setup.py", "scripts/build_runtime.py", "scripts/search_ready.go",
                             "scripts/search_ready_test.go", "scripts/readonly_routes.go",
                             "scripts/readonly_routes_test.go", "references/search-wait.patch",
                             "references/readonly.patch", "references/upstream.lock.json",
                             "references/NOTICE.md", "references/LICENSE.upstream"):
                self.assertTrue((skills / "xiaohongshu" / filename).is_file(), filename)
            proxy_script = root / "bundle/plugins/travel-planning/scripts/providers/xiaohongshu_mcp.py"
            self.assertTrue(proxy_script.is_file())
            proxy_input = "\n".join(json.dumps(m) for m in (
                {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-03-26"}},
                {"jsonrpc": "2.0", "method": "notifications/initialized"},
                {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
                {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "publish_content", "arguments": {}}},
            )) + "\n"
            proxy_res = subprocess.run([sys.executable, "-I", "-B", proxy_script], input=proxy_input,
                                       cwd=root, env=env, capture_output=True, text=True, timeout=10)
            self.assertEqual(proxy_res.returncode, 0, proxy_res.stderr)
            proxy_out = [json.loads(line) for line in proxy_res.stdout.splitlines()]
            self.assertEqual([t["name"] for t in proxy_out[1]["result"]["tools"]],
                             ["check_login_status", "search_feeds", "get_feed_detail"])
            self.assertEqual(proxy_out[2]["error"]["code"], -32601)
            self.assertFalse((skills / "xiaohongshu/scripts/travel_session.go").exists())
            bootstrap = subprocess.run([sys.executable, "-I", "-B", skills / "xiaohongshu/scripts/setup.py", "--help"],
                                       cwd=root, env=env, capture_output=True, text=True, timeout=10)
            self.assertEqual(bootstrap.returncode, 0, bootstrap.stderr)
            self.assertIn("install", bootstrap.stdout)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()

            def run(command, *args):
                proc = subprocess.run([sys.executable, "-I", "-B", skills / "travel-planning/scripts/research_sources.py",
                    command, "--workspace", workspace, *args], cwd=root, env=env, capture_output=True, text=True, timeout=20)
                self.assertNotIn("synthetic-private-value", proc.stdout + proc.stderr)
                self.assertEqual(proc.returncode, 0, proc.stderr or proc.stdout[:300])
                return json.loads(proc.stdout)

            try:
                args = ["--destination", "宜昌", "--filter-mode", "strict"]
                self.assertEqual(run("xhs-batch", *args, "--preview")["status"], "preview")
                self.assertEqual(handshakes, [])
                self.assertEqual(run("xhs-batch", *args)["candidate_count"], 5)
                self.assertEqual(calls, ["check_login_status"] + ["search_feeds"] * 5)
                self.assertEqual(handshakes, [{"name": "xiaohongshu-search", "version": "1.0"}])
                self.assertEqual(sessions, [("fixture-1", "2025-03-26")] * 7)
                self.assertEqual(run("xhs-batch", *args, "--resume")["resumed_count"], 5)
                ranked = run("xhs-rank", "--destination", "宜昌", "--rank", "collects")
                self.assertEqual(ranked["candidates"][0]["note_id"], "n5")
                self.assertEqual(len(handshakes), 1)
                sample = run("xhs-sample", "--note-ids", "n3", "--batch-size", "1")
                self.assertEqual(sample["status"], "awaiting_review")
                packet = run("xhs-review", "--note-id", "n3")
                self.assertEqual(packet["collection"]["status"], "complete")
                self.assertIn("能充电吗", json.dumps(packet, ensure_ascii=False))
                self.assertEqual(calls.count("search_feeds"), 5)
                self.assertEqual(calls.count("get_feed_detail"), 1)
                self.assertEqual(calls.count("check_login_status"), 1)
                self.assertEqual(len(handshakes), 2)
                self.assertEqual(sessions[-2:], [("fixture-2", "2025-03-26")] * 2)
                self.assertEqual(details, [{"feed_id": "n3", "load_all_comments": True, "limit": 25,
                                            "click_more_replies": True, "reply_limit": 30, "scroll_speed": "normal"}])
                self.assertEqual(run("xhs-login-status")["status"], "authenticated")
                self.assertEqual(sessions[-3:], [("fixture-3", "2025-03-26")] * 3)
                for item in workspace.rglob("*.json"):
                    self.assertNotIn("synthetic-private-value", item.read_text())
            finally:
                server.shutdown()
                thread.join(timeout=3)
