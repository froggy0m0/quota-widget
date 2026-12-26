import json
import queue
import os
import subprocess
import threading
import ctypes
import sys
import tempfile
import time
import unittest
from pathlib import Path

from quota import ALLOWED_METHODS, QuotaClient, find_codex, get_five_hour_usage, get_quota_snapshot
from quota_details import QuotaSnapshot


class UsageParsingTests(unittest.TestCase):
    def test_accepts_boundaries_and_secondary_window(self):
        self.assertEqual(get_five_hour_usage({"rateLimits": {"primary": {"usedPercent": 0, "windowDurationMins": 300}}}), 0)
        self.assertEqual(get_five_hour_usage({"rateLimits": {"primary": {"usedPercent": 100, "windowDurationMins": 300}}}), 100)
        self.assertEqual(get_five_hour_usage({"rateLimits": {"primary": {"usedPercent": 80, "windowDurationMins": 10080}, "secondary": {"usedPercent": 42, "windowDurationMins": 300}}}), 42)

    def test_prefers_codex_bucket_and_supports_legacy_fallback(self):
        result = {
            "rateLimits": {"primary": {"usedPercent": 8, "windowDurationMins": 300}},
            "rateLimitsByLimitId": {"codex": {"secondary": {"usedPercent": 12, "windowDurationMins": 300}}},
        }
        self.assertEqual(get_five_hour_usage(result), 12)
        self.assertEqual(get_five_hour_usage({"rateLimits": result["rateLimits"], "rateLimitsByLimitId": None}), 8)

    def test_rejects_invalid_percentages_and_other_limits(self):
        for value in (-1, 101, "42", True, None, float("nan")):
            with self.subTest(value=value), self.assertRaises(ValueError):
                get_five_hour_usage({"rateLimits": {"primary": {"usedPercent": value, "windowDurationMins": 300}}})
        with self.assertRaises(ValueError):
            get_five_hour_usage({"rateLimits": {"limitId": "other", "primary": {"usedPercent": 42, "windowDurationMins": 300}}})
        with self.assertRaises(ValueError):
            get_five_hour_usage({"rateLimits": {"primary": {"usedPercent": 42, "windowDurationMins": 10080}}})

    def test_snapshot_uses_both_windows_and_preserves_partial_data(self):
        weekly = {"usedPercent": 75, "windowDurationMins": 10080, "resetsAt": 2000}
        five_hour = {"usedPercent": 42, "windowDurationMins": 300}
        codex = {"primary": weekly, "secondary": five_hour}
        result = {"rateLimitsByLimitId": {"codex": codex}, "rateLimits": {"primary": weekly}}
        details = get_quota_snapshot(result)
        self.assertEqual(details.five_hour.used_percent, 42.0)
        self.assertEqual(details.five_hour.reset_status, "missing")
        self.assertEqual(details.weekly.resets_at, 2000.0)
        five_hour["resetsAt"] = True
        weekly["usedPercent"] = -1
        details = get_quota_snapshot(result)
        self.assertEqual(details.five_hour.reset_status, "invalid")
        self.assertEqual(details.weekly.status, "invalid")
        five_hour["resetsAt"] = 10**400
        self.assertEqual(get_quota_snapshot(result).five_hour.reset_status, "invalid")
        del codex["primary"]
        self.assertEqual(get_quota_snapshot(result).weekly.status, "missing")
        del codex["secondary"]
        with self.assertRaises(ValueError):
            get_quota_snapshot(result)

    def test_rpc_allowlist_is_narrow(self):
        self.assertEqual(ALLOWED_METHODS, {"initialize", "initialized", "account/rateLimits/read"})


class AppServerTests(unittest.TestCase):
    def test_handshake_and_quota_read(self):
        fake_server = r'''import json, sys
for line in sys.stdin:
    message = json.loads(line)
    method = message["method"]
    if method == "initialize":
        print(json.dumps({"id": message["id"], "result": {}}), flush=True)
    elif method == "account/rateLimits/read":
        print(json.dumps({"id": message["id"], "result": {"rateLimits": {"primary": {"usedPercent": 42, "windowDurationMins": 300}}}}), flush=True)
    elif method != "initialized":
        sys.exit(9)
'''
        events = queue.Queue()
        for details in (False, True):
            client = QuotaClient("unused", events, command_prefix=[sys.executable, "-u", "-c", fake_server])
            client.start(**({"details": True} if details else {}))
            try:
                kind, value = events.get(timeout=3)
                self.assertEqual(kind, "usage")
                if details:
                    self.assertIsInstance(value, QuotaSnapshot)
                    self.assertEqual(value.five_hour.used_percent, 42.0)
                else:
                    self.assertEqual(value, 42.0)
            finally:
                client.close()
            self.assertFalse(client._thread.is_alive())

    @unittest.skipUnless(os.name == "nt", "Windows subprocess tree regression")
    def test_close_finishes_when_descendant_keeps_output_pipe_open(self):
        with tempfile.TemporaryDirectory() as directory:
            pid_file = Path(directory) / "child.pid"
            server = r'''import json, subprocess, sys
from pathlib import Path
child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"],
                         stdout=sys.stdout, stderr=sys.stderr)
Path(sys.argv[1]).write_text(str(child.pid))
for line in sys.stdin:
    message = json.loads(line)
    if message.get("method") == "initialize":
        print(json.dumps({"id": message["id"], "result": {}}), flush=True)
    elif message.get("method") == "account/rateLimits/read":
        print(json.dumps({"id": message["id"], "result": {"rateLimits": {
            "primary": {"usedPercent": 42, "windowDurationMins": 300}}}}), flush=True)
'''
            events = queue.Queue()
            client = QuotaClient("unused", events, command_prefix=[
                sys.executable, "-u", "-c", server, str(pid_file)
            ])
            client.start()
            closer = None
            try:
                self.assertEqual(events.get(timeout=5), ("usage", 42.0))
                closer = threading.Thread(target=client.close, daemon=True)
                closer.start()
                closer.join(timeout=5)
                self.assertFalse(closer.is_alive(), "cleanup blocked on inherited pipe")
                kernel = ctypes.WinDLL("kernel32", use_last_error=True)
                kernel.OpenProcess.argtypes = [ctypes.c_ulong, ctypes.c_bool, ctypes.c_ulong]
                kernel.OpenProcess.restype = ctypes.c_void_p
                kernel.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
                kernel.CloseHandle.argtypes = [ctypes.c_void_p]
                handle = kernel.OpenProcess(0x00100000, False, int(pid_file.read_text()))
                if handle:
                    try:
                        self.assertEqual(kernel.WaitForSingleObject(handle, 2000), 0)
                    finally:
                        kernel.CloseHandle(handle)
            finally:
                if pid_file.exists():
                    subprocess.run(
                        ["taskkill", "/PID", pid_file.read_text(), "/T", "/F"],
                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=3,
                    )
                if client._process is not None and client._process.poll() is None:
                    client._process.kill()
                if closer is not None:
                    closer.join(timeout=3)

    def test_codex_path_validation(self):
        with tempfile.TemporaryDirectory() as directory:
            file = Path(directory) / "codex.exe"
            file.write_text("", encoding="utf-8")
            self.assertEqual(find_codex(str(file)), str(file.resolve()))
            with self.assertRaises(FileNotFoundError):
                find_codex(str(file) + ".missing")


if __name__ == "__main__":
    unittest.main()
