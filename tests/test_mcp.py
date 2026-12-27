"""Unit tests for softfall/mcp.py: JSON-RPC 2.0 stdio framing, initialize, tools/list, tools/call, timeout, and errors."""

import io
import json
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "softfall"))
import mcp
import settings


class McpProtocolTests(unittest.TestCase):
    def _exchange(self, lines):
        stdin = io.StringIO("\n".join(lines) + "\n")
        stdout = io.StringIO()
        mcp.serve(stdin=stdin, stdout=stdout)
        return [json.loads(line) for line in stdout.getvalue().splitlines() if line.strip()]

    def test_initialize_list_tools_ping_and_notifications(self):
        replies = self._exchange([
            "",
            "   ",
            json.dumps({"jsonrpc": "2.0", "id": 0, "method": "initialize", "params": {"protocolVersion": "2025-03-26"}}),
            json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}),
            json.dumps({"jsonrpc": "2.0", "id": "p1", "method": "ping"}),
            json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list"}),
        ])
        self.assertEqual(len(replies), 3)

        init = replies[0]
        self.assertEqual(init["jsonrpc"], "2.0")
        self.assertEqual(init["id"], 0)
        self.assertEqual(init["result"]["protocolVersion"], "2025-03-26")
        self.assertEqual(init["result"]["serverInfo"], {"name": "softfall", "version": settings.VERSION})
        self.assertIn("tools", init["result"]["capabilities"])

        self.assertEqual(replies[1], {"jsonrpc": "2.0", "id": "p1", "result": {}})

        listed = replies[2]
        self.assertEqual(listed["id"], 2)
        tools = listed["result"]["tools"]
        self.assertEqual(len(tools), 1)
        self.assertEqual(tools[0]["name"], "softfall")
        self.assertEqual(tools[0]["inputSchema"]["required"], ["request"])

    def test_initialize_default_protocol_version(self):
        got = mcp.answer("initialize", {})
        self.assertEqual(got["protocolVersion"], "2025-06-18")

    def test_call_tool_success_timeout_and_errors(self):
        with mock.patch.object(mcp, "ask", return_value="Opened Calculator and typed 12*5.") as fake_ask:
            replies = self._exchange([
                json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "softfall", "arguments": {"request": "open calculator"}}}),
            ])
        fake_ask.assert_called_once_with("open calculator")
        self.assertEqual(replies[0]["result"], {"content": [{"type": "text", "text": "Opened Calculator and typed 12*5."}]})
        self.assertNotIn("isError", replies[0]["result"])

        # Timeout errors return calm non-error message telling caller not to retry.
        for err in (TimeoutError("timed out"), socket.timeout("timed out"), RuntimeError("DBus call timed out")):
            with self.subTest(err=type(err).__name__), mock.patch.object(mcp, "ask", side_effect=err):
                res = mcp.answer("tools/call", {"name": "softfall", "arguments": {"request": "wait"}})
                self.assertNotIn("isError", res)
                self.assertIn("still working on it", res["content"][0]["text"])

        # Connection / not-running error returns isError: True.
        with mock.patch.object(mcp, "ask", side_effect=FileNotFoundError("No such file or directory")):
            res = mcp.answer("tools/call", {"name": "softfall", "arguments": {"request": "scroll down"}})
            self.assertTrue(res["isError"])
            self.assertIn("Softfall is not running", res["content"][0]["text"])

        # Unknown tool or missing/empty request argument returns isError: True without calling ask().
        with mock.patch.object(mcp, "ask") as fake_ask:
            res_unknown = mcp.answer("tools/call", {"name": "other", "arguments": {"request": "hi"}})
            self.assertTrue(res_unknown["isError"])
            self.assertIn("Unknown tool", res_unknown["content"][0]["text"])

            res_missing = mcp.answer("tools/call", {"name": "softfall", "arguments": {}})
            self.assertTrue(res_missing["isError"])
            self.assertIn("Missing required argument", res_missing["content"][0]["text"])

            res_empty = mcp.answer("tools/call", {"name": "softfall", "arguments": {"request": "   "}})
            self.assertTrue(res_empty["isError"])
            fake_ask.assert_not_called()

    def test_jsonrpc_framing_errors_and_recovery(self):
        replies = self._exchange([
            "{not valid json",
            json.dumps([1, 2, 3]),
            json.dumps({"jsonrpc": "2.0", "id": 5}),
            json.dumps({"jsonrpc": "2.0", "id": 6, "method": "resources/list"}),
            json.dumps({"jsonrpc": "2.0", "id": 7, "method": "ping"}),
        ])
        self.assertEqual([r["error"]["code"] for r in replies[:4]], [-32700, -32600, -32600, -32601])
        self.assertEqual(replies[2]["id"], 5)
        self.assertEqual(replies[3]["id"], 6)
        # Server recovered and handled subsequent valid request cleanly.
        self.assertEqual(replies[4], {"jsonrpc": "2.0", "id": 7, "result": {}})

    @unittest.skipUnless(sys.platform == "darwin", "Unix socket path is used on macOS")
    def test_darwin_unix_socket_roundtrip_timeout_and_eof(self):
        # Keep temp dir path short enough for AF_UNIX sun_path limit.
        with tempfile.TemporaryDirectory() as d:
            sock_path = Path(d) / "ask.sock"
            mode = ["ok"]
            received = []
            ready = threading.Event()
            stop = threading.Event()

            def server_loop():
                with socket.socket(socket.AF_UNIX) as srv:
                    srv.bind(str(sock_path))
                    srv.listen(4)
                    srv.settimeout(0.1)
                    ready.set()
                    while not stop.is_set():
                        try:
                            conn, _ = srv.accept()
                        except socket.timeout:
                            continue
                        with conn:
                            data = conn.recv(4096)
                            if not data:
                                continue
                            received.append(json.loads(data.decode()))
                            if mode[0] == "ok":
                                conn.sendall(json.dumps({"text": "Done scrolling"}).encode() + b"\n")
                            elif mode[0] == "slow":
                                time.sleep(0.35)
                            elif mode[0] == "eof":
                                pass

            t = threading.Thread(target=server_loop, daemon=True)
            t.start()
            self.assertTrue(ready.wait(2.0))
            try:
                self.assertEqual(mcp.ask("scroll up", timeout=2.0, sock=sock_path), "Done scrolling")
                self.assertEqual(received[-1], {"text": "scroll up"})

                mode[0] = "slow"
                with self.assertRaises((TimeoutError, socket.timeout)):
                    mcp.ask("slow job", timeout=0.05, sock=sock_path)

                mode[0] = "eof"
                with self.assertRaises(ConnectionError):
                    mcp.ask("eof job", timeout=2.0, sock=sock_path)
            finally:
                stop.set()
                t.join(2.0)

    def test_stdio_subprocess_entrypoint(self):
        script = Path(__file__).resolve().parents[1] / "softfall/mcp.py"
        payload = "\n".join([
            json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}}),
            json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}),
            json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/list"}),
        ])
        proc = subprocess.run(
            [sys.executable, str(script)],
            input=payload,
            capture_output=True,
            text=True,
            timeout=15,
            check=True,
        )
        replies = [json.loads(line) for line in proc.stdout.splitlines() if line.strip()]
        self.assertEqual([r["id"] for r in replies], [1, 2])
        self.assertEqual(replies[0]["result"]["serverInfo"]["name"], "softfall")
        self.assertEqual(replies[1]["result"]["tools"][0]["name"], "softfall")


if __name__ == "__main__":
    unittest.main()
