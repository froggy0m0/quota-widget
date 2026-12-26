from __future__ import annotations

import time
# Capture before the GUI and image imports that affect the first visible frame.
_STARTUP_STARTED = time.perf_counter()

import argparse
from contextlib import ExitStack
from dataclasses import replace
import json
import os
import queue
import sys
import tempfile
import threading
import tkinter as tk
from tkinter import messagebox
from pathlib import Path
from PIL import Image, ImageFont, ImageOps

from quota import QuotaClient, find_codex
from layered_window import LayeredWindow, enable_dpi_awareness
from rendering import render_frame, render_panel_frame, panel_layout, bubble_row_top
from claude_quota import ClaudeQuotaClient
from gemini_quota import GeminiQuotaClient
from quota_details import QuotaSnapshot, epoch_window, unavailable_window
from quota_tooltip import popup_position, window_row

PROVIDERS = {"codex": "Codex", "gemini": "Gemini", "claude": "Claude"}
DISPLAY_MODES = {"classic": "사슴 · 숫자", "bubble": "사슴 · 말풍선", "bars": "막대 패널"}
STYLES = {"round": "동글 사슴", "antlers": "작은 뿔 사슴"}
SIZES = (128, 160)
DEFAULT_SIZE = 128
RESOURCE_ROOT = (Path(sys._MEIPASS) if getattr(sys, "frozen", False)
                 else Path(__file__).resolve().parents[1])
VERSION = (RESOURCE_ROOT / "VERSION").read_text(encoding="utf-8").strip()
_STARTUP_PROFILE_PATH: Path | None = None


def _profile_startup(stage: str) -> None:
    if _STARTUP_PROFILE_PATH is None:
        return
    elapsed_ms = (time.perf_counter() - _STARTUP_STARTED) * 1000
    try:
        with _STARTUP_PROFILE_PATH.open("a", encoding="utf-8") as stream:
            stream.write(
                f"[DEBUG-startup-a91d] pid={os.getpid()} {elapsed_ms:.1f} ms {stage}\n"
            )
    except OSError:
        pass


class Tooltip:
    def __init__(self, widget: tk.Widget) -> None:
        self.widget = widget
        self.text = ""
        self.window: tk.Toplevel | None = None
        self.detail_rows = None
        self.detail_anchor = None
        self.detail_position = None

    def show(self, text: str) -> None:
        self.hide()
        if not text:
            return
        self.text = text
        self.window = tk.Toplevel(self.widget)
        self.window.wm_overrideredirect(True)
        self.window.wm_attributes("-topmost", True)
        label = tk.Label(self.window, text=text, bg="#2b2016", fg="white", padx=6, pady=4)
        label.pack()
        x = self.widget.winfo_pointerx() + 12
        y = self.widget.winfo_pointery() + 16
        self.window.wm_geometry(f"+{x}+{y}")

    def show_details(self, rows, surface: LayeredWindow) -> None:
        if self.detail_rows == rows:
            return
        if self.detail_anchor is None:
            self.hide()
            self.detail_anchor = (self.widget.winfo_pointerx(), self.widget.winfo_pointery())
            self.window = tk.Toplevel(self.widget)
            self.window.withdraw()
            self.window.wm_overrideredirect(True)
            self.window.wm_attributes("-topmost", True)
            self.window.configure(bg="#2b2016")

        window = self.window
        work = surface.work_area_at(*self.detail_anchor)
        max_width = max(1, work[2] - work[0] - 48)
        for child in window.winfo_children():
            child.destroy()
        for row_index, row in enumerate(rows):
            for column, value in enumerate(row):
                full_width = len(row) == 1
                right_aligned = not full_width and column in (1, 2)
                wrap = max(1, max_width // 2) if column == 3 else 0
                if full_width:
                    wrap = max_width
                label = tk.Label(
                    window, text=value, bg="#2b2016", fg="white", justify="left", wraplength=wrap,
                )
                label.grid(
                    row=row_index, column=column, columnspan=4 if full_width else 1,
                    sticky="e" if right_aligned else "w", padx=6, pady=2,
                )
        window.update_idletasks()
        if not window.winfo_viewable():
            window.deiconify()
            window.update_idletasks()
        self._place_details(surface, work)
        self.detail_rows = rows

    def follow_pointer(self, x: int, y: int, surface: LayeredWindow) -> None:
        if self.detail_anchor is None or self.detail_anchor == (x, y):
            return
        self.detail_anchor = (x, y)
        self._place_details(surface, surface.work_area_at(x, y))

    def _place_details(self, surface: LayeredWindow, work: tuple[int, int, int, int]) -> None:
        window = self.window
        size = (window.winfo_reqwidth(), window.winfo_reqheight())
        position = popup_position(
            self.detail_anchor, size, work, round(12 * surface.dpi_scale()),
            panel=surface.window_bounds(),
        )
        if position != self.detail_position:
            surface.move_popup(window, *position)
            self.detail_position = position

    def hide(self) -> None:
        self.detail_rows = None
        self.detail_anchor = None
        self.detail_position = None
        if self.window is not None:
            self.window.destroy()
            self.window = None


class DeerWidget:
    def __init__(self, args: argparse.Namespace) -> None:
        self.args = args
        if os.name == "nt":
            enable_dpi_awareness()
        self.root = tk.Tk(className="QuotaWidget")
        _profile_startup("Tk root created")
        self.root.withdraw()
        self.root.title("Quota Widget")
        self.root.overrideredirect(True)
        self.root.attributes("-topmost", True)
        try:
            self.root.wm_attributes("-toolwindow", True)
        except tk.TclError:
            pass
        self.clients = {}
        self.provider_events = {}
        self.provider_states = {}
        self.provider_snapshots: dict[str, QuotaSnapshot] = {}
        self._closing = False
        self._cleanup_thread: threading.Thread | None = None
        self.usage: float | None = None
        self.error = ""
        self.healthy = False
        self.started = time.monotonic()
        self.started_wall = time.time()
        self.size = DEFAULT_SIZE
        self.style = "round"
        self.provider = "codex"
        self.visible_providers = ["codex"]
        self.display_mode = "classic"
        self.panel_width = 148
        self.settings_path = Path(args.settings_path) if args.settings_path else self.default_settings_path()
        self._load_settings()
        _profile_startup("settings loaded")
        if args.provider:
            self.provider = args.provider
            if self.provider not in self.visible_providers:
                self.visible_providers.append(self.provider)
        self.visible_providers = [p for p in PROVIDERS if p in self.visible_providers]

        self.canvas = tk.Canvas(self.root, highlightthickness=0, bd=0)
        self.canvas.pack(fill="both", expand=True)
        self.images: dict[str, tuple[Image.Image, Image.Image]] = {}
        try:
            self.value_font = ImageFont.truetype(str(Path(os.environ["WINDIR"]) / "Fonts" / "consolab.ttf"), 16)
        except OSError:
            self.value_font = ImageFont.load_default(size=16)
        for style in STYLES:
            with Image.open(RESOURCE_ROOT / "assets" / f"deer-{style}.png") as image:
                color = image.convert("RGBA")
                gray = ImageOps.grayscale(color).convert("RGBA")
                gray.putalpha(color.getchannel("A"))
                self.images[style] = (color, gray)
        _profile_startup("font and image assets loaded")
        try:
            self.panel_font = ImageFont.truetype(str(Path(os.environ["WINDIR"]) / "Fonts" / "seguisb.ttf"), 14)
        except OSError:
            self.panel_font = self.value_font
        self.surface = LayeredWindow(self.root)
        self.display_scale = self.surface.dpi_scale()
        _profile_startup("Win32 layered surface initialized")
        self.tooltip = Tooltip(self.root)
        self.menu = self._make_menu()
        for widget in (self.root, self.canvas):
            widget.bind("<ButtonPress-1>", self._drag_start)
            widget.bind("<B1-Motion>", self._drag)
            widget.bind("<ButtonRelease-1>", self._click_panel)
            widget.bind("<Button-3>", self._popup)
            widget.bind("<Enter>", self._show_tooltip)
            widget.bind("<Leave>", lambda _event: self.tooltip.hide())
        self.canvas.bind("<Motion>", self._move_tooltip)
        self.root.protocol("WM_DELETE_WINDOW", self.close)
        self._set_appearance(self.style, self.size, save=False)
        _profile_startup("initial frame rendered")
        self.root.deiconify()
        _profile_startup("window shown")
        self.root.after_idle(lambda: _profile_startup("first Tk idle; window mapped"))
        self.root.after(100, self._tick)
        self._start_client()
        _profile_startup("initial client start returned")

    def _start_client(self) -> None:
        required = [self.provider] if self.display_mode == "classic" else self.visible_providers
        for provider in list(self.provider_events):
            if provider not in required:
                client = self.clients.pop(provider, None)
                if client is not None:
                    client.close()
                self.provider_events.pop(provider, None)
                self.provider_states.pop(provider, None)
                self.provider_snapshots.pop(provider, None)
        for provider in required:
            if provider in self.clients or (self.args.demo and provider in self.provider_events):
                continue
            events = queue.Queue()
            self.provider_events[provider] = events
            self.provider_states[provider] = (None, False, "")
            self.provider_snapshots.pop(provider, None)
            if self.args.demo:
                used = {"codex": 43.0, "gemini": 8.0, "claude": 21.0}[provider]
                self.provider_states[provider] = (used, True, "")
                self.provider_snapshots[provider] = QuotaSnapshot(
                    epoch_window(used, self.started_wall + 5460),
                    unavailable_window("unsupported") if provider == "claude"
                    else epoch_window(23.0 if provider == "codex" else 13.0,
                                      self.started_wall + 187200),
                )
                continue
            client = None
            try:
                if provider == "claude":
                    client = ClaudeQuotaClient(events)
                elif provider == "gemini":
                    client = GeminiQuotaClient(events)
                else:
                    client = QuotaClient(find_codex(self.args.codex_path), events)
                client.start(details=True)
                self.clients[provider] = client
            except Exception as exc:
                if client is not None:
                    client.close()
                self.provider_states[provider] = (None, False, str(exc))
        self.root.title(f"{PROVIDERS[self.provider]} Quota")
        self._render()

    def _select_provider(self, provider: str) -> None:
        if provider not in PROVIDERS or provider == self.provider:
            return
        self.provider = provider
        if provider not in self.visible_providers:
            self.visible_providers.append(provider)
        self._refresh_options()

    def _toggle_provider(self, provider: str) -> None:
        if provider == self.provider:
            self.visible_vars[provider].set(True)
            return
        if provider in self.visible_providers:
            self.visible_providers.remove(provider)
        else:
            self.visible_providers.append(provider)
        self._refresh_options()

    def _set_display_mode(self, mode: str) -> None:
        self.display_mode = mode
        self._refresh_options()

    def _refresh_options(self) -> None:
        if self.tooltip.detail_anchor is not None:
            self.tooltip.hide()
        self.visible_providers = [p for p in PROVIDERS if p in self.visible_providers]
        self._save_settings()
        self._sync_menu()
        self._set_appearance(self.style, self.size, save=False, render=False)
        self._start_client()

    def _sync_menu(self) -> None:
        self.mode_var.set(self.display_mode)
        self.provider_var.set(self.provider)
        self._sync_appearance_menu()
        for index, (provider, title) in enumerate(PROVIDERS.items()):
            self.visible_vars[provider].set(provider in self.visible_providers)
            self.visible_menu.entryconfigure(
                index, label=f"{title} (메인)" if provider == self.provider else title
            )

    def _sync_appearance_menu(self) -> None:
        last = self.menu.index("end")
        labels = [self.menu.entrycget(i, "label") for i in range(last + 1)
                  if self.menu.type(i) != "separator"]
        if self.display_mode == "bars":
            for label in ("사슴 모양", "크기"):
                if label in labels:
                    self.menu.delete(label)
        elif "사슴 모양" not in labels:
            index = self.menu.index("end") - 1
            self.menu.insert_cascade(index, label="사슴 모양", menu=self.style_menu)
            self.menu.insert_cascade(index + 1, label="크기", menu=self.size_menu)

    def _menu_action(self, action, *args) -> None:
        # Apply after the native menu has finished tracking pointer input.
        if os.name == "nt":
            import ctypes
            ctypes.WinDLL("user32", use_last_error=True).EndMenu()
        self.root.after_idle(lambda: action(*args))

    def _edit_panel_width(self) -> None:
        if getattr(self, "_width_window", None) is not None:
            self._width_window.lift()
            return
        window = self._width_window = tk.Toplevel(self.root)
        window.title("패널 가로 폭")
        window.attributes("-topmost", True)
        width = tk.IntVar(value=self.panel_width)

        def resize(_value):
            self.panel_width = width.get()
            self._set_appearance(self.style, self.size, save=False)

        def finish():
            self._save_settings()
            self._width_window = None
            window.destroy()

        tk.Scale(window, from_=110, to=200, orient="horizontal", variable=width,
                 command=resize, length=round(240 * self.display_scale), label="패널 가로 폭 (px)").pack(padx=16, pady=12)
        tk.Button(window, text="완료", command=finish).pack(pady=(0, 12))
        window.protocol("WM_DELETE_WINDOW", finish)

    @staticmethod
    def default_settings_path() -> Path:
        base = os.environ.get("LOCALAPPDATA")
        if base:
            return Path(base) / "QuotaWidget" / "settings.json"
        return Path.home() / ".quota-widget" / "settings.json"

    def _load_settings(self) -> None:
        try:
            settings_path = self.settings_path
            if not getattr(self.args, "settings_path", None) and not settings_path.exists():
                base = os.environ.get("LOCALAPPDATA")
                settings_path = (Path(base) / "CodexQuotaWidgetPython" / "settings.json"
                                 if base else Path.home() / ".codex-quota-widget-python" / "settings.json")
            saved = json.loads(settings_path.read_text(encoding="utf-8"))
            if saved.get("style") in STYLES:
                self.style = saved["style"]
            if saved.get("size") in SIZES:
                self.size = saved["size"]
            if saved.get("provider") in PROVIDERS:
                self.provider = saved["provider"]
            self.visible_providers = [self.provider]
            visible = saved.get("visible_providers")
            if isinstance(visible, list):
                self.visible_providers = [
                    p for p in PROVIDERS if p in visible or p == self.provider
                ]
            if saved.get("display_mode") in DISPLAY_MODES:
                self.display_mode = saved["display_mode"]
            width = saved.get("panel_width")
            if type(width) is int and 110 <= width <= 200:
                self.panel_width = width
        except (OSError, ValueError, AttributeError):
            pass

    def _save_settings(self) -> None:
        try:
            self.settings_path.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(
                "w", encoding="utf-8", dir=self.settings_path.parent,
                delete=False, suffix=".tmp",
            ) as stream:
                json.dump({
                    "style": self.style, "size": self.size, "provider": self.provider,
                    "visible_providers": self.visible_providers,
                    "display_mode": self.display_mode, "panel_width": self.panel_width,
                }, stream)
                temporary = Path(stream.name)
            temporary.replace(self.settings_path)
        except OSError:
            self.error = "설정을 저장하지 못했습니다."
            if self.display_mode == "bars":
                self.tooltip.show(self.error)
            else:
                self._show_tooltip(None)

    def _make_menu(self) -> tk.Menu:
        menu = tk.Menu(self.root, tearoff=False)
        mode_menu = tk.Menu(menu, tearoff=False)
        self.mode_var = tk.StringVar(value=self.display_mode)
        for key, title in DISPLAY_MODES.items():
            mode_menu.add_radiobutton(
                label=title, value=key, variable=self.mode_var,
                command=lambda mode=key: self._menu_action(self._set_display_mode, mode),
            )
        menu.add_cascade(label="테마", menu=mode_menu)
        visible_menu = self.visible_menu = tk.Menu(menu, tearoff=False)
        self.visible_vars = {}
        for key, title in PROVIDERS.items():
            variable = tk.BooleanVar(value=key in self.visible_providers)
            self.visible_vars[key] = variable
            visible_menu.add_checkbutton(
                label=f"{title} (메인)" if key == self.provider else title,
                variable=variable,
                command=lambda provider=key: self._menu_action(self._toggle_provider, provider),
            )
        menu.add_cascade(label="프로바이더", menu=visible_menu)
        primary_menu = tk.Menu(menu, tearoff=False)
        self.provider_var = tk.StringVar(value=self.provider)
        for key, title in PROVIDERS.items():
            primary_menu.add_radiobutton(
                label=title, value=key, variable=self.provider_var,
                command=lambda provider=key: self._menu_action(self._select_provider, provider),
            )
        menu.add_cascade(label="메인 프로바이더", menu=primary_menu)
        menu.add_command(label="패널 가로 폭…", command=lambda: self._menu_action(self._edit_panel_width))
        menu.add_separator()
        style_menu = self.style_menu = tk.Menu(menu, tearoff=False)
        self.style_var = tk.StringVar(value=self.style)
        for key, title in STYLES.items():
            style_menu.add_radiobutton(
                label=title, value=key, variable=self.style_var,
                command=lambda style=key: self._menu_action(self._set_appearance, style, self.size),
            )
        size_menu = self.size_menu = tk.Menu(menu, tearoff=False)
        self.size_var = tk.IntVar(value=self.size)
        for size in SIZES:
            size_menu.add_radiobutton(
                label=f"{size} px", value=size, variable=self.size_var,
                command=lambda value=size: self._menu_action(self._set_appearance, self.style, value),
            )
        if self.display_mode != "bars":
            menu.add_cascade(label="사슴 모양", menu=style_menu)
            menu.add_cascade(label="크기", menu=size_menu)
        menu.add_separator()
        menu.add_command(label="종료", command=self._request_close)
        return menu

    def _set_appearance(self, style: str, size: int, *, save: bool = True, render: bool = True) -> None:
        if style not in STYLES or size not in SIZES:
            return
        self.display_scale = self.surface.dpi_scale()
        self.style, self.size = style, size
        self.style_var.set(style) if hasattr(self, "style_var") else None
        self.size_var.set(size) if hasattr(self, "size_var") else None
        if self.display_mode == "classic":
            width = height = round(size * self.display_scale)
        else:
            width, height, _, _ = panel_layout(
                self.display_mode, size, self.panel_width, len(self.visible_providers), self.display_scale
            )
        self.canvas.configure(width=width, height=height)
        self.surface.resize(width, height, initial=not self.root.winfo_viewable())
        if getattr(self, "tooltip", None) is not None:
            self.tooltip.hide()
        if render:
            self._render()
        if save:
            self._save_settings()

    def _render(self) -> None:
        self.root.update_idletasks()
        color, gray = self.images[self.style]
        self.usage, self.healthy, self.error = self.provider_states.get(
            self.provider, (None, False, "")
        )
        if self.display_mode == "classic":
            frame = render_frame(
                color, gray, self.size, self.usage, self.healthy, self.value_font,
                missing_text="—" if self.provider != "codex" else "--", scale=self.display_scale,
            )
        else:
            rows = [
                (p, PROVIDERS[p], *self.provider_states.get(p, (None, False, ""))[:2])
                for p in self.visible_providers
            ]
            frame = render_panel_frame(
                color, gray, self.size, self.usage, self.healthy,
                self.panel_font, self.value_font, self.display_mode,
                self.panel_width, rows, self.provider, scale=self.display_scale,
            )
        self.surface.present(frame)

    def _drag_start(self, event: tk.Event) -> None:
        self.tooltip.hide()
        self._drag_origin = (event.x_root, event.y_root)
        self.drag_x, self.drag_y = event.x_root - self.root.winfo_x(), event.y_root - self.root.winfo_y()

    def _drag(self, event: tk.Event) -> None:
        self.surface.move(event.x_root - self.drag_x, event.y_root - self.drag_y)

    def _click_panel(self, event: tk.Event) -> None:
        if self.display_mode != "bubble":
            return
        origin = getattr(self, "_drag_origin", (event.x_root, event.y_root))
        if abs(event.x_root - origin[0]) + abs(event.y_root - origin[1]) > round(4 * self.display_scale):
            return
        width, _, panel_x, panel_y = panel_layout(
            self.display_mode, self.size, self.panel_width, len(self.visible_providers),
            self.display_scale,
        )
        x = (event.x_root - self.root.winfo_x()) / self.display_scale
        y = (event.y_root - self.root.winfo_y()) / self.display_scale
        left = (panel_x + round(6 * self.display_scale)) / self.display_scale
        right = (width - round(7 * self.display_scale)) / self.display_scale
        if left <= x < right:
            for index, provider in enumerate(self.visible_providers):
                start = bubble_row_top(panel_y, index, self.display_scale) / self.display_scale
                end = bubble_row_top(panel_y, index + 1, self.display_scale) / self.display_scale
                if start <= y < end:
                    self._select_provider(provider)
                    break

    def _popup(self, event: tk.Event) -> None:
        self.tooltip.hide()
        self.menu.tk_popup(event.x_root, event.y_root)

    def _request_close(self) -> None:
        # End the Win32 popup loop before destroying its Tk owner window.
        if os.name == "nt":
            try:
                import ctypes

                ctypes.WinDLL("user32", use_last_error=True).EndMenu()
            except (AttributeError, OSError):
                pass
        self.root.after_idle(self.close)

    def _show_tooltip(self, _event: tk.Event | None) -> None:
        if self.display_mode == "bars":
            now = time.time()
            if self._expire_claude(now):
                self._render()
            self.tooltip.show_details(self._bars_rows(now), self.surface)
            return
        text = self.error or f"{PROVIDERS[self.provider]} 5시간 사용률 · 1분 간격 조회"
        if self.args.demo:
            text = f"{PROVIDERS[self.provider]} 데모 화면 · 실제 사용량이 아닙니다."
        if self.display_mode != "classic" and not self.args.demo:
            text = "\n".join(
                f"{PROVIDERS[p]} · {state[2] or ('조회 중' if state[0] is None else f'{state[0]:.0f}%')}"
                for p in self.visible_providers
                for state in [self.provider_states.get(p, (None, False, ""))]
            )
        self.tooltip.show(text)

    def _move_tooltip(self, event: tk.Event) -> None:
        if self.display_mode == "bars":
            self.tooltip.follow_pointer(event.x_root, event.y_root, self.surface)

    def _bars_rows(self, now: float) -> tuple[tuple[str, ...], ...]:
        rows = [("데모 · 예시 데이터",)] if self.args.demo else []
        rows.append(("기간", "사용", "잔여", "리셋까지"))
        for provider in PROVIDERS:
            if provider not in self.visible_providers:
                continue
            rows.append((PROVIDERS[provider],))
            used, _, error = self.provider_states.get(provider, (None, False, ""))
            snapshot = self.provider_snapshots.get(provider)
            stale = bool(error and used is not None)
            if stale:
                rows.append(("조회 실패 · 이전 조회 값",))
            if error:
                rows.append((error,))
            if snapshot is None:
                if used is None:
                    status = "—" if error else "조회 중"
                    rows.append(("5시간", "—", "—", status))
                    rows.append(("주간", "—", "—", "미제공" if provider == "claude" else status))
                    continue
                five_hour = epoch_window(used, None)
                weekly = unavailable_window("unsupported" if provider == "claude" else "missing")
            else:
                five_hour, weekly = snapshot.five_hour, snapshot.weekly
            rows.append(window_row("5시간", five_hour, provider, now, stale))
            rows.append(window_row("주간", weekly, provider, now, stale))
        return tuple(rows)

    def _expire_claude(self, now: float) -> bool:
        snapshot = self.provider_snapshots.get("claude")
        if snapshot is None:
            return False
        window = snapshot.five_hour
        if window.reset_status != "available" or window.resets_at >= now:
            return False
        window = replace(window, used_percent=0.0, reset_status="elapsed")
        self.provider_snapshots["claude"] = replace(snapshot, five_hour=window)
        self.provider_states["claude"] = (0.0, True, "")
        return True

    def _tick(self) -> None:
        changed = False
        if self.surface.dpi_scale() != self.display_scale:
            self._set_appearance(self.style, self.size, save=False, render=False)
            changed = True
        for provider, events in self.provider_events.items():
            while True:
                try:
                    kind, value = events.get_nowait()
                except queue.Empty:
                    break
                used, _, _ = self.provider_states[provider]
                if kind == "usage":
                    if isinstance(value, QuotaSnapshot):
                        self.provider_snapshots[provider] = value
                        used = value.five_hour.used_percent
                    else:
                        self.provider_snapshots.pop(provider, None)
                        used = float(value)
                    self.provider_states[provider] = (used, True, "")
                else:
                    self.provider_states[provider] = (
                        used if provider == "codex" else None, False, str(value)
                    )
                    if provider != "codex":
                        self.provider_snapshots.pop(provider, None)
                changed = True
        now = time.time()
        if self._expire_claude(now) or changed:
            self._render()
        if self.display_mode == "bars" and self.tooltip.detail_anchor is not None:
            self.tooltip.show_details(self._bars_rows(now), self.surface)
        if self.args.close_after_seconds and time.monotonic() - self.started >= self.args.close_after_seconds:
            self.close()
            return
        self.root.after(100, self._tick)

    def close(self) -> None:
        if self._closing:
            return
        self._closing = True
        _profile_startup("close requested")
        clients = list(self.clients.values())
        self.clients.clear()
        self.provider_events.clear()

        # Stop every polling loop before waiting for any client's cleanup.
        for client in clients:
            stop = getattr(client, "_stop", None)
            if stop is None:
                stop = getattr(client, "stop", None)
            signal = getattr(stop, "set", None)
            if callable(signal):
                signal()

        def cleanup():
            with ExitStack() as pending:
                for client in clients:
                    pending.callback(client.close)

        if clients:
            self._cleanup_thread = threading.Thread(
                target=cleanup, name="quota-client-cleanup"
            )
            self._cleanup_thread.start()
        try:
            if getattr(self, "_width_window", None) is not None:
                self._save_settings()
            self.tooltip.hide()
        finally:
            self.root.destroy()
            _profile_startup("Tk root destroyed")

    def run(self) -> None:
        try:
            self.root.mainloop()
        finally:
            if self._cleanup_thread is not None:
                self._cleanup_thread.join()
                _profile_startup("client cleanup finished")


def probe(codex_path: str | None, provider: str = "codex") -> int:
    events: queue.Queue[tuple[str, object]] = queue.Queue()
    client: QuotaClient | ClaudeQuotaClient | GeminiQuotaClient | None = None
    try:
        if provider == "claude":
            client = ClaudeQuotaClient(events)
        elif provider == "gemini":
            client = GeminiQuotaClient(events)
        else:
            client = QuotaClient(find_codex(codex_path), events)
        client.start()
        deadline = time.monotonic() + 25
        while time.monotonic() < deadline:
            try:
                kind, _value = events.get(timeout=0.2)
            except queue.Empty:
                continue
            if kind == "usage":
                if provider == "claude":
                    print(f"PASS: local Claude usage cache, displayed usage {float(_value):.0f}%.")
                elif provider == "gemini":
                    print(f"PASS: agy Gemini five-hour quota, displayed usage {float(_value):.0f}%.")
                else:
                    print("PASS: read the 300-minute Codex quota without a model request.")
                return 0
            raise RuntimeError(str(_value))
        raise TimeoutError("Probe timed out.")
    except Exception as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        return 1
    finally:
        if client is not None:
            client.close()


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Quota Widget: Codex / Claude / Gemini 5-hour quota deer widget")
    parser.add_argument("--version", action="version", version=f"Quota Widget {VERSION}")
    parser.add_argument("--codex-path")
    parser.add_argument("--provider", choices=tuple(PROVIDERS))
    parser.add_argument("--settings-path")
    parser.add_argument("--probe", action="store_true")
    parser.add_argument("--demo", action="store_true")
    parser.add_argument("--profile-startup", action="store_true")
    parser.add_argument("--close-after-seconds", type=int, default=0)
    return parser.parse_args()


def main() -> int:
    global _STARTUP_PROFILE_PATH
    args = parse_args()
    if args.profile_startup:
        profile_path = Path(tempfile.gettempdir()) / "QuotaWidget-startup.log"
        try:
            with profile_path.open("a", encoding="utf-8") as stream:
                stream.write(f"\n[DEBUG-startup-a91d] pid={os.getpid()} run started\n")
        except OSError:
            print("Startup profile could not be created.", file=sys.stderr)
        else:
            _STARTUP_PROFILE_PATH = profile_path
            _profile_startup("module imports and arguments parsed")
    if args.probe:
        return probe(args.codex_path, args.provider or "codex")
    mutex = None
    kernel32 = None
    try:
        if os.name == "nt":
            import ctypes
            from ctypes import wintypes

            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel32.CreateMutexW.argtypes = (ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR)
            kernel32.CreateMutexW.restype = wintypes.HANDLE
            kernel32.ReleaseMutex.argtypes = (wintypes.HANDLE,)
            kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
            ctypes.set_last_error(0)
            mutex = kernel32.CreateMutexW(None, True, r"Local\QuotaWidget-SingleInstance")
            error = ctypes.get_last_error()
            if not mutex:
                raise ctypes.WinError(error)
            if error == 183:  # ERROR_ALREADY_EXISTS
                kernel32.CloseHandle(mutex)
                mutex = None
                return 0
        _profile_startup("GUI construction started")
        widget = DeerWidget(args)
        _profile_startup("GUI construction returned")
        widget.run()
        _profile_startup("GUI closed; cleanup finished")
        return 0
    except Exception as exc:
        try:
            messagebox.showerror("Quota Widget", str(exc))
        except Exception:
            print(f"Quota Widget: {exc}", file=sys.stderr)
        return 1
    finally:
        if mutex:
            kernel32.ReleaseMutex(mutex)
            kernel32.CloseHandle(mutex)


if __name__ == "__main__":
    raise SystemExit(main())
