from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

import main as main_module
from main import DeerWidget


class BlockingClient:
    def __init__(self):
        self.started = threading.Event()
        self.finish = threading.Event()

    def close(self):
        self.started.set()
        self.finish.wait()


class WindowCloseTests(unittest.TestCase):
    def make_widget(self, client):
        widget = DeerWidget.__new__(DeerWidget)
        widget.clients = {"codex": client}
        widget.provider_events = {"codex": Mock()}
        widget._closing = False
        widget.tooltip = Mock()
        widget.root = Mock()
        widget._cleanup_thread = None
        destroyed = threading.Event()
        widget.root.destroy.side_effect = destroyed.set
        return widget, destroyed

    def test_close_destroys_window_while_client_cleanup_is_blocked(self):
        client = BlockingClient()
        widget, destroyed = self.make_widget(client)
        closer = threading.Thread(target=widget.close)
        closer.start()
        try:
            self.assertTrue(client.started.wait(timeout=1))
            self.assertTrue(
                destroyed.wait(timeout=0.5),
                "window destruction waited for client cleanup",
            )
        finally:
            client.finish.set()
            closer.join(timeout=2)
            cleanup = getattr(widget, "_cleanup_thread", None)
            if cleanup is not None:
                cleanup.join(timeout=2)
        self.assertFalse(closer.is_alive())

    def test_run_waits_for_client_cleanup_after_window_is_destroyed(self):
        client = BlockingClient()
        widget, destroyed = self.make_widget(client)
        returned = threading.Event()
        widget.root.mainloop.side_effect = widget.close

        def run_widget():
            widget.run()
            returned.set()

        runner = threading.Thread(target=run_widget)
        runner.start()
        try:
            self.assertTrue(client.started.wait(timeout=1))
            self.assertTrue(destroyed.wait(timeout=1))
            self.assertFalse(
                returned.wait(timeout=0.2),
                "run returned before client cleanup completed",
            )
        finally:
            client.finish.set()
            runner.join(timeout=2)
            cleanup = getattr(widget, "_cleanup_thread", None)
            if cleanup is not None:
                cleanup.join(timeout=2)
        self.assertTrue(returned.is_set())

    def test_repeated_close_requests_destroy_the_window_once(self):
        client = BlockingClient()
        widget, _destroyed = self.make_widget(client)
        widget.close()
        widget.close()
        try:
            self.assertTrue(client.started.wait(timeout=1))
            widget.root.destroy.assert_called_once()
        finally:
            client.finish.set()
            widget._cleanup_thread.join(timeout=2)
        self.assertFalse(widget._cleanup_thread.is_alive())


class StartupProfileTests(unittest.TestCase):
    @patch("sys.argv", ["quota-widget", "--profile-startup"])
    def test_profile_flag_is_available_for_diagnostic_runs(self):
        self.assertTrue(main_module.parse_args().profile_startup)

    def test_profile_is_opt_in_and_writes_a_tagged_phase(self):
        previous_path = main_module._STARTUP_PROFILE_PATH
        with tempfile.TemporaryDirectory() as directory:
            profile_path = Path(directory) / "startup.log"
            try:
                main_module._STARTUP_PROFILE_PATH = profile_path
                main_module._profile_startup("test phase")
                output = profile_path.read_text(encoding="utf-8")
            finally:
                main_module._STARTUP_PROFILE_PATH = previous_path
        self.assertIn("[DEBUG-startup-a91d]", output)
        self.assertIn("test phase", output)


if __name__ == "__main__":
    unittest.main()
