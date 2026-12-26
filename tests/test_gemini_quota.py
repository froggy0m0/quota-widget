import unittest
import json
import queue
import subprocess
import sys
import threading
from unittest.mock import Mock, patch

from gemini_quota import get_five_hour_usage, GeminiQuotaClient, read_usage


class GeminiUsageTests(unittest.TestCase):
    def setUp(self):
        self.five_hour_bucket = {
            "id": "gemini-5h",
            "window": "5h",
            "remaining_fraction": 0.92,
        }
        self.document = {
            "status": "SUCCESS",
            "command": {
                "name": "usage",
                "data": {
                    "groups": [
                        {"buckets": [{"id": "3p-5h", "window": "5h", "remaining_fraction": 1}]},
                        {
                            "buckets": [
                                {"id": "gemini-weekly", "window": "weekly", "remaining_fraction": 0.13},
                                self.five_hour_bucket,
                            ],
                        },
                    ],
                },
            },
        }

    def test_selects_gemini_five_hour_bucket_and_converts_remaining_to_used(self):
        self.assertEqual(get_five_hour_usage(self.document), 8.0)

    def test_rejects_missing_remaining_fraction(self):
        del self.five_hour_bucket["remaining_fraction"]
        with self.assertRaises(ValueError):
            get_five_hour_usage(self.document)

    def test_cleanup_errors_preserve_query_result_and_original_error(self):
        for error in (OSError("cleanup"), subprocess.TimeoutExpired("cleanup", 2),
                      RuntimeError("cleanup")):
            for succeeds in (True, False):
                with self.subTest(error=type(error).__name__, succeeds=succeeds):
                    process = Mock(returncode=0)
                    process.communicate.return_value = (json.dumps(self.document), "")
                    if not succeeds:
                        process.communicate.side_effect = FileNotFoundError("query")
                    with patch("gemini_quota.terminate_process", side_effect=error):
                        if succeeds:
                            self.assertEqual(read_usage(start_process=Mock(return_value=process)), 8.0)
                        else:
                            with self.assertRaisesRegex(RuntimeError, "Antigravity CLI"):
                                read_usage(start_process=Mock(return_value=process))

    def test_cleanup_error_keeps_worker_alive_and_allows_next_query(self):
        events = queue.Queue()
        client = GeminiQuotaClient(events)
        failed = Mock(returncode=0)
        failed.communicate.side_effect = ValueError("invalid response")
        recovered = Mock(returncode=0)
        recovered.communicate.return_value = (json.dumps(self.document), "")
        with patch.object(client, "_start_process", side_effect=[failed, recovered]), \
                patch("gemini_quota.terminate_process", side_effect=OSError("cleanup")), \
                patch("gemini_quota.POLL_SECONDS", 0.05):
            client.start()
            try:
                kind, message = events.get(timeout=2)
                self.assertEqual(kind, "error")
                self.assertIn("Gemini 연결 안됨", message)
                self.assertEqual(events.get(timeout=2), ("usage", 8.0))
                self.assertTrue(client._thread.is_alive())
            finally:
                client.close()
        self.assertFalse(client._thread.is_alive())


class GeminiShutdownTests(unittest.TestCase):
    def test_close_cancels_running_query_without_publishing_late_error(self):
        events = queue.Queue()
        client = GeminiQuotaClient(events)
        started = threading.Event()
        processes = []
        start_process = GeminiQuotaClient._start_process

        def launch_test_process(owner, _command, **kwargs):
            process = start_process(
                owner, [sys.executable, "-c", "import time; time.sleep(30)"], **kwargs
            )
            processes.append(process)
            started.set()
            return process

        with patch.object(GeminiQuotaClient, "_start_process", launch_test_process):
            client.start()
            try:
                self.assertTrue(started.wait(timeout=5))
                client.close()
                self.assertFalse(client._thread.is_alive())
                self.assertIsNotNone(processes[0].poll())
                self.assertTrue(events.empty())
            finally:
                for process in processes:
                    if process.poll() is None:
                        process.kill()
                        process.wait(timeout=3)
