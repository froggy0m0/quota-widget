import argparse
from pathlib import Path
import queue
import tempfile
import unittest
from unittest.mock import Mock, patch

from main import DeerWidget, Tooltip
from quota_details import QuotaSnapshot, epoch_window, unavailable_window
from rendering import panel_layout


class ProviderSwitchTests(unittest.TestCase):
    def make_widget(self):
        widget = DeerWidget.__new__(DeerWidget)
        widget.provider = "codex"
        widget.visible_providers = ["codex"]
        widget.display_mode = "classic"
        widget.panel_width = 148
        widget.args = argparse.Namespace(demo=False, codex_path=None, close_after_seconds=0)
        widget.clients = {"codex": Mock()}
        widget.provider_events = {"codex": queue.Queue()}
        widget.provider_states = {"codex": (80, True, "")}
        widget.provider_snapshots = {}
        widget.tooltip = Mock(detail_anchor=None)
        widget.root = Mock()
        widget.display_scale = 1.0
        widget.surface = Mock()
        widget.surface.dpi_scale.return_value = 1.0
        widget.visible_vars = {p: Mock() for p in ("codex", "gemini", "claude")}
        widget.mode_var = Mock()
        widget.provider_var = Mock()
        widget.visible_menu = Mock()
        widget.menu = Mock()
        widget._make_menu = Mock(return_value=Mock())
        widget._sync_appearance_menu = Mock()
        widget._set_appearance = Mock()
        widget._render = Mock()
        widget.style = "round"
        widget.size = 128
        return widget

    @patch("main.ClaudeQuotaClient")
    def test_switch_detaches_old_queue_and_restores_new_settings(self, claude):
        widget = self.make_widget()
        old_client = widget.clients["codex"]
        old_events = widget.provider_events["codex"]
        with tempfile.TemporaryDirectory() as directory:
            widget.settings_path = Path(directory) / "settings.json"
            widget._select_provider("claude")
            old_client.close.assert_called_once()
            claude.assert_called_once_with(widget.provider_events["claude"])
            claude.return_value.start.assert_called_once_with(details=True)
            self.assertNotIn("codex", widget.provider_events)
            old_events.put(("usage", 99))
            widget._tick()
            self.assertEqual(widget.provider_states["claude"], (None, False, ""))
            restored = self.make_widget()
            restored.settings_path = widget.settings_path
            restored._load_settings()
            self.assertEqual(restored.provider, "claude")
            self.assertEqual(restored.visible_providers, ["codex", "claude"])

    def test_legacy_settings_keep_provider_and_default_to_classic(self):
        widget = self.make_widget()
        with tempfile.TemporaryDirectory() as directory:
            widget.settings_path = Path(directory) / "settings.json"
            widget.settings_path.write_text('{"provider":"claude","style":"antlers","size":160}')
            widget._load_settings()
        self.assertEqual(widget.provider, "claude")
        self.assertEqual(widget.visible_providers, ["claude"])
        self.assertEqual(widget.display_mode, "classic")
        self.assertEqual(widget.size, 160)

    def test_provider_errors_and_recovery_are_independent(self):
        widget = self.make_widget()
        widget.provider_events["claude"] = queue.Queue()
        widget.provider_states["claude"] = (18, True, "")
        widget.provider_events["claude"].put(("error", "cache missing"))
        widget.provider_events["codex"].put(("error", "offline"))
        widget._tick()
        self.assertEqual(widget.provider_states["claude"], (None, False, "cache missing"))
        self.assertEqual(widget.provider_states["codex"], (80, False, "offline"))
        widget.provider_events["claude"].put(("usage", 21))
        widget._tick()
        self.assertEqual(widget.provider_states["claude"], (21, True, ""))
        self.assertEqual(widget.provider_states["codex"][0], 80)

    def test_gemini_failure_clears_snapshot(self):
        widget = self.make_widget()
        widget.display_mode = "bars"
        widget.visible_providers.append("gemini")
        events = widget.provider_events["gemini"] = queue.Queue()
        widget.provider_states["gemini"] = (None, False, "")
        events.put(("usage", QuotaSnapshot(epoch_window(8, None), epoch_window(87, None))))
        widget._tick()
        self.assertIn(("주간", "87%", "13%", "리셋 시각 미제공"), widget._bars_rows(1000))
        events.put(("error", "Gemini 연결 안됨"))
        widget._tick()
        self.assertNotIn("gemini", widget.provider_snapshots)
        self.assertIn(("Gemini 연결 안됨",), widget._bars_rows(1000))
        self.assertIn(("주간", "—", "—", "—"), widget._bars_rows(1000))

    @patch("main.GeminiQuotaClient")
    def test_bubble_retains_primary_worker_and_adds_selected_provider(self, gemini):
        widget = self.make_widget()
        widget.display_mode = "bubble"
        widget.visible_providers = ["codex", "gemini"]
        widget._save_settings = Mock()
        codex = widget.clients["codex"]
        widget._start_client()
        gemini.assert_called_once_with(widget.provider_events["gemini"])
        codex.close.assert_not_called()
        widget._select_provider("gemini")
        self.assertEqual(widget.provider, "gemini")
        codex.close.assert_not_called()
        gemini.return_value.start.assert_called_once_with(details=True)

    @patch("main.GeminiQuotaClient")
    def test_failed_start_retries_and_hidden_provider_gets_fresh_queue(self, gemini):
        widget = self.make_widget()
        widget.display_mode = "bubble"
        widget.visible_providers.append("gemini")
        gemini.side_effect = RuntimeError("not installed")
        widget._start_client()
        failed_queue = widget.provider_events["gemini"]
        self.assertFalse(widget.provider_states["gemini"][1])
        gemini.side_effect = None
        widget._start_client()
        self.assertIsNot(widget.provider_events["gemini"], failed_queue)
        worker = widget.clients["gemini"]
        widget.visible_providers.remove("gemini")
        widget._start_client()
        worker.close.assert_called_once()
        self.assertNotIn("gemini", widget.provider_events)

    def test_option_refresh_keeps_existing_context_menu(self):
        widget = self.make_widget()
        widget._save_settings = Mock()
        widget._sync_menu = Mock()
        widget._start_client = Mock()
        widget._refresh_options()
        widget.menu.destroy.assert_not_called()
        widget._sync_menu.assert_called_once()

    def test_high_dpi_click_selects_the_correct_provider_on_negative_monitor(self):
        widget = self.make_widget()
        widget.display_mode = "bubble"
        widget.visible_providers = ["codex", "gemini", "claude"]
        widget._select_provider = Mock()
        widget.root.winfo_x.return_value = -1000
        widget.root.winfo_y.return_value = 100
        for scale in (1.0, 1.25, 1.5, 2.0):
            with self.subTest(scale=scale):
                widget.display_scale = scale
                _, _, panel_x, panel_y = panel_layout("bubble", 128, 148, 3)
                event = Mock(
                    x_root=-1000 + round((panel_x + 30) * scale),
                    y_root=100 + round((panel_y + 6 + 60) * scale),
                )
                widget._drag_origin = (event.x_root, event.y_root)
                widget._click_panel(event)
                widget._select_provider.assert_called_with("gemini")

    def test_fractional_dpi_click_uses_rounded_row_boundary(self):
        widget = self.make_widget()
        widget.display_mode = "bubble"
        widget.size = 160
        widget.display_scale = 1.75
        widget.visible_providers = ["codex", "gemini", "claude"]
        widget._select_provider = Mock()
        widget.root.winfo_x.return_value = -1000
        widget.root.winfo_y.return_value = 100
        for y, provider in ((103, "codex"), (104, "gemini"), (105, "gemini")):
            with self.subTest(y=y):
                event = Mock(x_root=-650, y_root=100 + y)
                widget._drag_origin = (event.x_root, event.y_root)
                widget._click_panel(event)
                widget._select_provider.assert_called_with(provider)

        width, _, panel_x_scaled, _ = panel_layout("bubble", 160, 148, 3, 1.75)
        left = panel_x_scaled + round(6 * 1.75)
        right = width - round(7 * 1.75)
        for x, selected in ((left - 1, False), (left, True),
                            (right - 1, True), (right, False)):
            with self.subTest(x=x):
                widget._select_provider.reset_mock()
                event = Mock(x_root=-1000 + x, y_root=204)
                widget._drag_origin = (event.x_root, event.y_root)
                widget._click_panel(event)
                if selected:
                    widget._select_provider.assert_called_once_with("gemini")
                else:
                    widget._select_provider.assert_not_called()

    def test_dpi_change_resizes_and_redraws_without_saving_logical_settings(self):
        widget = self.make_widget()
        widget.surface.dpi_scale.return_value = 2.0
        widget._tick()
        widget._set_appearance.assert_called_once_with(
            "round", 128, save=False, render=False
        )
        widget._render.assert_called_once()

    def test_primary_cannot_be_hidden_and_settings_round_trip(self):
        widget = self.make_widget()
        widget._refresh_options = Mock()
        widget._toggle_provider("codex")
        widget._refresh_options.assert_not_called()
        widget.display_mode = "bars"
        widget.visible_providers = ["codex", "gemini", "claude"]
        widget.panel_width = 173
        with tempfile.TemporaryDirectory() as directory:
            widget.settings_path = Path(directory) / "settings.json"
            widget._save_settings()
            restored = self.make_widget()
            restored.settings_path = widget.settings_path
            restored._load_settings()
        self.assertEqual(restored.visible_providers, ["codex", "gemini", "claude"])
        self.assertEqual(restored.display_mode, "bars")
        self.assertEqual(restored.panel_width, 173)

    def test_codex_first_failure_stale_snapshot_and_replacement(self):
        widget = self.make_widget()
        widget.display_mode = "bars"
        widget.tooltip.detail_anchor = (0, 0)
        events = widget.provider_events["codex"]
        widget.provider_states["codex"] = (None, False, "")
        self.assertIn(("5시간", "—", "—", "조회 중"), widget._bars_rows(1000))
        with patch("main.time.time", return_value=1000):
            events.put(("error", "offline"))
            widget._tick()
            rows, _ = widget.tooltip.show_details.call_args.args
            self.assertIn(("offline",), rows)
            self.assertIn(("5시간", "—", "—", "—"), rows)
            self.assertNotIn(("조회 실패 · 이전 조회 값",), rows)

            events.put(("usage", QuotaSnapshot(epoch_window(42.5, 2000), epoch_window(25, 3000))))
            widget._tick()
            rows, _ = widget.tooltip.show_details.call_args.args
            self.assertIn(("5시간", "42%", "58%", "16분"), rows)
            self.assertIn(("주간", "25%", "75%", "33분"), rows)
            with patch("main.time.time", return_value=1041):
                widget._tick()
            rows, _ = widget.tooltip.show_details.call_args.args
            self.assertIn(("5시간", "42%", "58%", "15분"), rows)

            events.put(("error", "offline"))
            widget._tick()
            self.assertEqual(widget.provider_states["codex"], (42.5, False, "offline"))
            rows, _ = widget.tooltip.show_details.call_args.args
            self.assertIn(("조회 실패 · 이전 조회 값",), rows)
            self.assertIn(("주간", "25%", "75%", "—"), rows)

            events.put(("usage", QuotaSnapshot(epoch_window(10, None), unavailable_window("missing"))))
            widget._tick()
            self.assertIn(("주간", "—", "—", "응답에 없음"), widget._bars_rows(1000))
            self.assertEqual(widget.provider_states["codex"], (10, True, ""))

            events.put(("usage", 11))
            widget._tick()
            self.assertNotIn("codex", widget.provider_snapshots)

    def test_claude_expiry_updates_bar_and_open_tooltip_without_event(self):
        widget = self.make_widget()
        widget.display_mode = "bars"
        widget.visible_providers = ["claude", "codex"]
        widget.provider_events["claude"] = queue.Queue()
        widget.provider_states["claude"] = (None, False, "")
        widget.tooltip.detail_anchor = (0, 0)
        widget.provider_events["claude"].put((
            "usage", QuotaSnapshot(epoch_window(41, 1000), unavailable_window("unsupported")),
        ))
        with patch("main.time.time", return_value=1000):
            widget._tick()
        self.assertEqual(widget.provider_states["claude"], (41, True, ""))
        widget._render.reset_mock()
        with patch("main.time.time", return_value=1001):
            widget._tick()
        widget._render.assert_called_once()
        self.assertEqual(widget.provider_states["claude"], (0.0, True, ""))
        rows, _ = widget.tooltip.show_details.call_args.args
        self.assertLess(rows.index(("Codex",)), rows.index(("Claude",)))
        self.assertIn(("5시간", "0%", "100%", "새 캐시 대기"), rows)
        self.assertIn(("주간", "—", "—", "미제공"), rows)
        widget.provider_events["claude"].put(("error", "cache missing"))
        widget._tick()
        self.assertNotIn("claude", widget.provider_snapshots)
        self.assertEqual(widget.provider_states["claude"], (None, False, "cache missing"))

    def test_demo_and_other_theme_tooltips(self):
        widget = self.make_widget()
        widget.args.demo = True
        widget.display_mode = "bars"
        widget.started_wall = 1000
        widget.visible_providers = ["codex", "gemini", "claude"]
        widget.clients.clear()
        widget.provider_events.clear()
        widget._start_client()
        with patch("main.time.time", return_value=1000):
            widget._show_tooltip(None)
        rows, _ = widget.tooltip.show_details.call_args.args
        self.assertIn(("데모 · 예시 데이터",), rows)
        self.assertIn(("5시간", "43%", "57%", "1시간 31분"), rows)
        self.assertIn(("주간", "13%", "87%", "2일 4시간"), rows)
        widget.args.demo = False
        widget.error = ""
        widget.display_mode = "bubble"
        widget._show_tooltip(None)
        widget.tooltip.show.assert_called_with("Codex · 43%\nGemini · 8%\nClaude · 21%")
        widget.display_mode = "classic"
        widget._show_tooltip(None)
        widget.tooltip.show.assert_called_with("Codex 5시간 사용률 · 1분 간격 조회")

    def test_drag_and_context_menu_dismiss_open_tooltip(self):
        widget = self.make_widget()
        widget.root.winfo_x.return_value = -530
        widget.root.winfo_y.return_value = 575
        event = Mock(x_root=-500, y_root=600)
        widget._drag_start(event)
        widget.tooltip.hide.assert_called_once()
        widget.tooltip.hide.reset_mock()
        widget._popup(event)
        widget.tooltip.hide.assert_called_once()
        widget.menu.tk_popup.assert_called_with(-500, 600)

    @patch("main.tk.Label")
    @patch("main.tk.Toplevel")
    def test_tooltip_updates_grid_without_reopening_and_places_signed_hwnd(self, toplevel, label):
        owner = Mock()
        owner.winfo_pointerx.return_value = -500
        owner.winfo_pointery.return_value = -300
        surface = Mock()
        surface.work_area_at.return_value = (-1000, -800, 0, 0)
        surface.window_bounds.return_value = (-625, -410, -475, -240)
        surface.dpi_scale.return_value = 1
        window = toplevel.return_value
        window.winfo_children.return_value = []
        window.winfo_reqwidth.return_value = 200
        window.winfo_reqheight.return_value = 100
        window.winfo_viewable.side_effect = [False, True]
        tooltip = Tooltip(owner)
        rows = (("Codex",), ("5시간", "42%", "58%", "2분"))
        tooltip.show_details(rows, surface)
        surface.move_popup.assert_called_with(window, -625, -522)
        # The old pointer-relative popup covered this point inside the panel.
        tooltip.follow_pointer(-600, -400, surface)
        self.assertEqual(surface.move_popup.call_count, 1)
        label.return_value.grid.assert_any_call(row=1, column=2, columnspan=1, sticky="e", padx=6, pady=2)
        tooltip.show_details(rows, surface)
        self.assertEqual(surface.move_popup.call_count, 1)
        tooltip.show_details((rows[0], ("5시간", "42%", "58%", "1분")), surface)
        toplevel.assert_called_once_with(owner)
        window.destroy.assert_not_called()
        tooltip.hide()
        window.destroy.assert_called_once()

    @patch("main.tk.Label")
    @patch("main.tk.Toplevel")
    def test_motion_repositions_unchanged_tooltip_when_panel_has_no_free_side(self, toplevel, label):
        widget = self.make_widget()
        widget.display_mode = "bars"
        widget.root.winfo_pointerx.return_value = 240
        widget.root.winfo_pointery.return_value = 140
        widget.surface.work_area_at.return_value = (0, 0, 300, 200)
        widget.surface.window_bounds.return_value = (50, 50, 250, 150)
        window = toplevel.return_value
        window.winfo_children.return_value = []
        window.winfo_reqwidth.return_value = 160
        window.winfo_reqheight.return_value = 90
        widget.tooltip = Tooltip(widget.root)
        widget._show_tooltip(None)
        widget.surface.move_popup.assert_called_with(window, 68, 38)
        initial_label_count = label.call_count

        widget._move_tooltip(Mock(x_root=100, y_root=70))

        widget.surface.move_popup.assert_called_with(window, 112, 82)
        self.assertEqual(label.call_count, initial_label_count)
        toplevel.assert_called_once_with(widget.root)


if __name__ == "__main__":
    unittest.main()
