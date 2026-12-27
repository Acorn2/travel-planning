from __future__ import annotations

import importlib.util
import json
import os
import signal
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch


MODULE_PATH = Path(__file__).resolve().parents[1] / "skills" / "xiaohongshu" / "scripts" / "setup.py"
SPEC = importlib.util.spec_from_file_location("setup_xhs_mcp", MODULE_PATH)
assert SPEC and SPEC.loader
setup_xhs_mcp = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(setup_xhs_mcp)


setup = setup_xhs_mcp


class SetupXhsMcpTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        with patch.dict(os.environ, {"TRAVEL_XHS_MCP_HOME": tmp.name, "XHS_SEARCH_PORT": "18062"}):
            self.runtime = setup.Runtime()
        self.assertEqual(self.runtime.root, Path(tmp.name).resolve())
        self.assertEqual(self.runtime.port, 18061)
        self.runtime.state.mkdir()
        self.identity = {"pid": 12345, "started_at": "fixture",
                         "command": " ".join(self.runtime.command(18061))}
        self.runtime.record.write_text(json.dumps(self.identity))

    def test_invalid_pids_never_address_process_groups(self):
        with patch.object(os, "kill") as kill:
            for pid in (-1, 0, 1, True, "123", None, 2**31):
                self.assertFalse(setup.process_alive(pid))
                self.assertIsNone(setup.process_identity(pid))
            kill.assert_not_called()

    def test_stop_refuses_live_pid_without_matching_identity(self):
        with patch.object(setup, "process_alive", return_value=True), patch.object(os, "kill") as kill:
            for current in (None, dict(self.identity, started_at="changed"), dict(self.identity, command="other")):
                with patch.object(setup, "process_identity", return_value=current), self.assertRaises(RuntimeError):
                    self.runtime.stop()
            kill.assert_not_called()
            self.assertTrue(self.runtime.record.exists())

    def test_upgrade_recognizes_old_service_only_for_explicit_stop(self):
        old = dict(self.identity, command=self.identity["command"].replace("search-ready-v5", "search-ready-v4"))
        self.runtime.record.write_text(json.dumps(old))
        with patch.object(setup, "process_identity", return_value=old):
            record = self.runtime.read_record()
            self.assertIsNone(self.runtime.managed_identity(record))
            self.assertEqual(self.runtime.managed_identity(record, allow_previous=True), old)

    def test_stop_signals_only_matching_process_and_clears_record(self):
        with patch.object(setup, "process_alive", side_effect=[True, False]), \
             patch.object(setup, "process_identity", return_value=self.identity), patch.object(os, "kill") as kill:
            self.assertEqual(self.runtime.stop()["status"], "stopped")
            kill.assert_called_once_with(12345, signal.SIGTERM)
            self.assertFalse(self.runtime.record.exists())
            self.assertFalse(self.runtime.auth.exists())

    def test_identity_change_before_signal_is_not_stopped(self):
        with patch.object(setup, "process_alive", return_value=True), patch.object(os, "kill") as kill, \
             patch.object(setup, "process_identity", side_effect=[self.identity, None]), self.assertRaises(RuntimeError):
            self.addCleanup(kill.assert_not_called)
            self.runtime.stop()

    def test_start_records_identity_with_private_permissions(self):
        process = MagicMock(pid=12345)
        process.poll.return_value = None
        with patch.object(self.runtime, "verified", return_value=True), patch.object(setup, "socket") as sockets, \
             patch.object(setup, "process_alive", return_value=False), patch.object(self.runtime, "health", return_value=True), \
             patch.object(setup, "process_identity", return_value=self.identity), \
             patch.object(setup.subprocess, "Popen", return_value=process) as launch:
            self.assertEqual(self.runtime.start(5)["status"], "ready")
            sockets.socket.return_value.__enter__.return_value.bind.assert_called_once_with(("127.0.0.1", 18061))
            self.assertEqual(launch.call_args.args[0][1:], ["-headless=true", "-port=127.0.0.1:18061"])
            self.assertEqual(launch.call_args.kwargs["stdout"], setup.subprocess.DEVNULL)
            auth = json.loads(self.runtime.auth.read_text())
            self.assertEqual(auth["endpoint"], "http://127.0.0.1:18061/mcp")
            self.assertEqual(len(auth["key"]), 64)
            self.assertEqual(launch.call_args.kwargs["env"]["AUTH_TOKEN"], auth["key"])
            self.assertNotIn(auth["key"], " ".join(launch.call_args.args[0]))
            self.assertEqual(self.runtime.read_record(), dict(self.identity, port=18061))
            for file in (self.runtime.record, self.runtime.auth, self.runtime.log):
                self.assertEqual(file.stat().st_mode & 0o777, 0o600)

    def test_real_process_identity_can_be_read_without_signaling(self):
        self.assertEqual(setup.process_identity(os.getpid())["pid"], os.getpid())

    def test_status_reports_verified_pinned_install_with_legacy_record(self):
        with patch.object(self.runtime, "verified", return_value=True), patch.object(self.runtime, "health", return_value=True), \
             patch.object(setup, "process_identity", return_value=self.identity):
            status = self.runtime.status()
            self.assertEqual(status["status"], "ready")
            self.assertEqual(status["service"]["endpoint"], "http://127.0.0.1:18061/mcp")
            self.assertTrue(status["runtime_version"].endswith("search-ready-v5"))

    def test_diagnostics_reads_pause_signal_without_network(self):
        self.assertEqual(self.runtime.diagnostics()["status"], "no_pause")
        pause = self.runtime.state / "research-pause.json"
        setup.write_json(pause, {"status": "risk_control", "signal": "access_frequency",
                                 "operation": "search_feeds", "at": "2026-12-26T12:00:00+00:00"})
        report = self.runtime.diagnostics()
        self.assertEqual(report["status"], "paused")
        self.assertEqual(report["failure_kind"], "restriction_unknown")
        self.assertEqual(report["signal"], "access_frequency")
        self.assertEqual(report["operation"], "search_feeds")

    def test_login_tool_must_match_locked_digest(self):
        binary = self.runtime.binary("login")
        binary.parent.mkdir(parents=True)
        binary.write_bytes(b"mismatch")
        binary.chmod(0o755)
        self.assertFalse(self.runtime.verified("login"))
        with patch.object(setup.subprocess, "run") as invoke:
            with self.assertRaises(RuntimeError):
                self.runtime.login()
            invoke.assert_not_called()

    def test_start_refuses_healthy_unmanaged_runtime(self):
        with patch.object(self.runtime, "verified", return_value=True), patch.object(setup, "process_alive", return_value=False), \
             patch.object(setup, "socket") as sockets, patch.object(setup.subprocess, "Popen") as launch:
            sockets.socket.return_value.__enter__.return_value.bind.side_effect = OSError()
            with self.assertRaises(RuntimeError):
                self.runtime.start(5)
            launch.assert_not_called()

    def test_install_refuses_to_replace_live_runtime(self):
        with patch.object(setup, "process_alive", return_value=True), patch.object(setup.build_runtime, "build") as build:
            with self.assertRaises(RuntimeError):
                self.runtime.install()
            build.assert_not_called()

    def test_unmanaged_healthy_service_is_not_reported_ready(self):
        with patch.object(self.runtime, "verified", return_value=True), patch.object(self.runtime, "health", return_value=True), \
             patch.object(setup, "process_identity", return_value=None):
            self.assertEqual(self.runtime.status()["status"], "installed")
