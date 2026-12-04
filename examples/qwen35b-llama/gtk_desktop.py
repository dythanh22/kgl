"""GTK 4 desktop launcher window for KGL Qwen.

Runs on system Python (/usr/bin/python3 with PyGObject + GTK 4) for native Pango
Vietnamese/English typography and Wayland/HiDPI scaling, while delegating all
session, Kaggle SDK, and proxy state mutations to the backend Python (myenv).
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import threading
import time
import webbrowser

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

# Default to built-in Adwaita dark so broken GTK3-exported user themes do not emit CSS warnings.
os.environ.setdefault("GTK_THEME", "Adwaita:dark")

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
from gi.repository import Gdk, GLib, Gtk, Pango

from i18n import (
    APP_ID,
    DEFAULT_PROXY_URL,
    I18N,
    PALETTE,
    STEP_INDEX,
    STEP_KEYS,
    format_quota_info,
    normalize_notebook,
)

LAUNCH_SCRIPT = HERE / "launch.py"

GRAPHITE_CSS = f"""
window.kgl-window, window.kgl-dialog {{
    background-color: {PALETTE["bg"]};
    color: {PALETTE["text"]};
}}
.kgl-title {{
    font-size: 1.25em;
    font-weight: 700;
    color: {PALETTE["text"]};
}}
.kgl-subtitle {{
    font-size: 0.90em;
    color: {PALETTE["muted"]};
}}
.kgl-card {{
    background-color: {PALETTE["card"]};
    border: 1px solid {PALETTE["border"]};
    border-radius: 10px;
    padding: 12px 14px;
}}
.kgl-quota-card {{
    background-color: {PALETTE["card"]};
    border: 1px solid {PALETTE["border"]};
    border-radius: 8px;
    padding: 6px 10px;
}}
.kgl-status {{
    font-weight: 600;
    color: {PALETTE["text"]};
}}
.kgl-muted {{
    font-size: 0.90em;
    color: {PALETTE["muted"]};
}}
.kgl-footer {{
    font-size: 0.86em;
    color: {PALETTE["faint"]};
}}
.kgl-lamp {{
    min-width: 10px;
    min-height: 10px;
    border-radius: 99px;
    background-color: {PALETTE["faint"]};
}}
.kgl-lamp-ok {{ background-color: {PALETTE["ok"]}; }}
.kgl-lamp-warn {{ background-color: {PALETTE["warn"]}; }}
.kgl-lamp-danger {{ background-color: {PALETTE["danger"]}; }}

entry.kgl-entry, passwordentry.kgl-entry, passwordentry.kgl-entry > text {{
    background-color: {PALETTE["raise"]};
    color: {PALETTE["text"]};
    border: 1px solid {PALETTE["border"]};
    border-radius: 7px;
    min-height: 34px;
    padding: 2px 8px;
}}
entry.kgl-entry:disabled {{
    background-color: {PALETTE["card"]};
    color: {PALETTE["muted"]};
}}

button.kgl-btn-accent {{
    background-image: none;
    background-color: {PALETTE["accent"]};
    color: {PALETTE["ink"]};
    border: 1px solid {PALETTE["accent"]};
    border-radius: 7px;
    font-weight: 700;
    padding: 6px 14px;
}}
button.kgl-btn-accent:hover {{
    background-color: {PALETTE["accent_hover"]};
}}
button.kgl-btn-secondary, menubutton.kgl-btn-secondary > button {{
    background-image: none;
    background-color: {PALETTE["raise"]};
    color: {PALETTE["text"]};
    border: 1px solid {PALETTE["border"]};
    border-radius: 7px;
    padding: 6px 12px;
}}
button.kgl-btn-secondary:hover, menubutton.kgl-btn-secondary > button:hover {{
    background-color: {PALETTE["hover"]};
}}
button.kgl-btn-danger {{
    background-image: none;
    background-color: {PALETTE["danger_bg"]};
    color: {PALETTE["danger"]};
    border: 1px solid {PALETTE["border"]};
    border-radius: 7px;
    font-weight: 700;
    padding: 6px 14px;
}}
button.kgl-btn-danger:hover {{
    background-color: {PALETTE["danger_hover"]};
}}
button.kgl-btn-small, menubutton.kgl-btn-small > button {{
    background-image: none;
    background-color: {PALETTE["raise"]};
    color: {PALETTE["muted"]};
    border: 1px solid {PALETTE["border"]};
    border-radius: 6px;
    font-size: 0.88em;
    padding: 3px 9px;
}}
button.kgl-btn-small:hover, menubutton.kgl-btn-small > button:hover {{
    background-color: {PALETTE["hover"]};
    color: {PALETTE["text"]};
}}
button:disabled {{
    opacity: 0.45;
}}

popover.kgl-popover > contents {{
    background-color: {PALETTE["card"]};
    color: {PALETTE["text"]};
    border: 1px solid {PALETTE["border"]};
    padding: 6px;
}}
button.kgl-recent-item {{
    background-image: none;
    background-color: transparent;
    color: {PALETTE["text"]};
    border: none;
    border-radius: 5px;
    padding: 5px 10px;
}}
button.kgl-recent-item:hover {{
    background-color: {PALETTE["hover"]};
}}

.kgl-step-wait {{ font-size: 0.90em; color: {PALETTE["faint"]}; }}
.kgl-step-done {{ font-size: 0.90em; color: {PALETTE["ok"]}; font-weight: 600; }}
.kgl-step-active {{ font-size: 0.90em; color: {PALETTE["warn"]}; font-weight: 600; }}
.kgl-step-fail {{ font-size: 0.90em; color: {PALETTE["danger"]}; font-weight: 600; }}
.kgl-step-skip {{ font-size: 0.90em; color: {PALETTE["muted"]}; }}

progressbar.kgl-progress trough {{
    background-color: {PALETTE["raise"]};
    border-radius: 99px;
    min-height: 6px;
}}
progressbar.kgl-progress progress {{
    background-color: {PALETTE["accent"]};
    border-radius: 99px;
    min-height: 6px;
}}
progressbar.kgl-quota-ok progress {{ background-color: {PALETTE["ok"]}; min-height: 4px; }}
progressbar.kgl-quota-warn progress {{ background-color: {PALETTE["warn"]}; min-height: 4px; }}
progressbar.kgl-quota-danger progress {{ background-color: {PALETTE["danger"]}; min-height: 4px; }}
progressbar.kgl-quota-bar trough {{ background-color: {PALETTE["raise"]}; min-height: 4px; border-radius: 99px; }}
"""

_CSS_INSTALLED = False


def install_css() -> None:
    global _CSS_INSTALLED
    if _CSS_INSTALLED:
        return
    display = Gdk.Display.get_default()
    if display is None:
        return
    provider = Gtk.CssProvider()
    provider.load_from_string(GRAPHITE_CSS)
    Gtk.StyleContext.add_provider_for_display(
        display, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
    )
    _CSS_INSTALLED = True


def default_desktop_home() -> Path:
    base = Path(os.environ.get("KGL_HOME") or (Path.home() / ".config/kgl"))
    return (base / "desktop").resolve()


def desktop_entry_exists() -> bool:
    data_home = Path(os.environ.get("XDG_DATA_HOME") or (Path.home() / ".local/share"))
    return (data_home / "applications" / f"{APP_ID}.desktop").is_file()


def resolve_backend_python(explicit: str | None = None, desktop_home: Path | None = None) -> str:
    """Resolve the Python interpreter that owns kgl and kagglesdk (never silently /usr/bin/python3)."""
    candidates = []
    if explicit:
        candidates.append(explicit)
    if os.environ.get("KGL_BACKEND_PYTHON"):
        candidates.append(os.environ["KGL_BACKEND_PYTHON"])
    conda_prefix = os.environ.get("CONDA_PREFIX")
    if conda_prefix:
        candidates.append(str(Path(conda_prefix) / "bin/python"))
    home = desktop_home or default_desktop_home()
    try:
        saved = json.loads((home / "backend.json").read_text()).get("backend_python")
        if saved:
            candidates.append(str(saved))
    except (FileNotFoundError, ValueError, OSError):
        pass
    for item in candidates:
        path = Path(item)
        if path.is_file() and os.access(path, os.X_OK):
            return str(path.resolve())
    return ""


class BackendRunner:
    """Short-lived subprocess bridge to examples/qwen35b-llama/launch.py."""

    def __init__(self, python_exe: str, script: Path = LAUNCH_SCRIPT, env: dict[str, str] | None = None) -> None:
        self.python_exe = python_exe
        self.script = Path(script)
        self.env = dict(os.environ if env is None else env)
        self._lock = threading.Lock()
        self._proc: subprocess.Popen[str] | None = None
        self._quota_processes: set[subprocess.Popen[str]] = set()
        self._closing = False

    def _cmd(self, *args: str) -> list[str]:
        return [self.python_exe, str(self.script), *args]

    def call_json(self, *args: str, timeout: float = 15.0) -> dict:
        if not self.python_exe:
            raise RuntimeError("backend_missing")
        out = subprocess.check_output(
            self._cmd(*args), text=True, stderr=subprocess.PIPE, env=self.env, timeout=timeout, close_fds=True
        )
        return json.loads(out)

    def ui_state(self) -> dict:
        return self.call_json("ui-state")

    def fetch_quota_async(self, on_quota) -> None:
        if not self.python_exe:
            return

        def work():
            try:
                with self._lock:
                    if self._closing:
                        return
                    proc = subprocess.Popen(
                        self._cmd("quota"), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                        stderr=subprocess.DEVNULL, env=self.env, text=True, close_fds=True,
                    )
                    self._quota_processes.add(proc)
                try:
                    with proc:
                        try:
                            output, _ = proc.communicate(timeout=20)
                        except subprocess.TimeoutExpired:
                            proc.kill()
                            return
                    if proc.returncode == 0:
                        quota = json.loads(output).get("quota")
                        with self._lock:
                            if not self._closing and isinstance(quota, dict):
                                GLib.idle_add(on_quota, quota)
                finally:
                    with self._lock:
                        self._quota_processes.discard(proc)
            except Exception:
                pass

        threading.Thread(target=work, daemon=True).start()

    def stop_background_queries(self) -> None:
        with self._lock:
            self._closing = True
            processes = tuple(self._quota_processes)
            for proc in processes:
                try:
                    proc.kill()
                except ProcessLookupError:
                    pass
        for proc in processes:
            proc.wait()

    def set_lang(self, lang: str) -> None:
        if not self.python_exe:
            return
        self.call_json("set-lang", "--lang", lang, timeout=5.0)

    def install_desktop_sync(self) -> dict:
        return self.call_json("install-desktop", timeout=10.0)

    def start_action(self, action: str, *, notebook: str = "", stdin_data: str = "",
                     expected_run: str | None = None, on_event=None, on_done=None) -> None:
        if not self.python_exe:
            if on_done:
                GLib.idle_add(on_done, 1, None, "backend_missing")
            return

        argv = ["status", "--refresh"] if action == "refresh" else [action]
        if action in ("start", "attach") and notebook:
            argv.extend(["--notebook", notebook])
        elif action == "attach":
            argv.extend(["--notebook", notebook])
        if expected_run is not None:
            argv.extend(["--expected-run", expected_run])

        def work():
            try:
                proc = subprocess.Popen(
                    self._cmd(*argv),
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                    env=self.env,
                    close_fds=True,
                )
            except OSError as exc:
                if on_done:
                    GLib.idle_add(on_done, 1, None, str(exc))
                return
            with proc:
                with self._lock:
                    self._proc = proc
                try:
                    if proc.stdin:
                        if stdin_data:
                            proc.stdin.write(stdin_data.strip() + "\n")
                        proc.stdin.close()
                except BrokenPipeError:
                    pass

                err_lines: list[str] = []
                assert proc.stderr is not None
                for raw_line in proc.stderr:
                    line = raw_line.strip()
                    if not line:
                        continue
                    try:
                        ev = json.loads(line)
                    except ValueError:
                        err_lines.append(line)
                    else:
                        if isinstance(ev, dict) and "phase" in ev and on_event:
                            GLib.idle_add(on_event, ev)

                stdout_text = proc.stdout.read().strip() if proc.stdout else ""
                rc = proc.wait()
                with self._lock:
                    self._proc = None

            record = None
            if stdout_text:
                try:
                    parsed = json.loads(stdout_text.splitlines()[-1])
                    if isinstance(parsed, dict) and "phase" in parsed:
                        record = parsed
                except ValueError:
                    err_lines.append(stdout_text)
            error_msg = "\n".join(err_lines).strip() if rc != 0 else ""
            if on_done:
                GLib.idle_add(on_done, rc, record, error_msg)

        threading.Thread(target=work, daemon=False).start()

    def cancel(self) -> bool:
        with self._lock:
            proc = self._proc
            if proc is None or proc.poll() is not None:
                return False
            try:
                proc.send_signal(signal.SIGUSR1)
                return True
            except ProcessLookupError:
                return False


class KglGtkWindow(Gtk.Window):
    """Main GTK 4 control panel window."""

    def __init__(self, runner: BackendRunner, *, application: Gtk.Application | None = None,
                 dialog_handler=None) -> None:
        super().__init__(application=application, title="KGL Desktop (GTK 4)")
        install_css()
        self.add_css_class("kgl-window")
        self.set_default_size(600, -1)
        self.set_resizable(True)

        self.runner = runner
        self.dialog_handler = dialog_handler
        self.running = False
        self.cancellable = False
        self.cancel_sent = False
        self.checked_ready = False
        self.launch_mode = ""
        self.started = 0.0
        self.step_started = 0.0
        self.current = "idle"
        self.done_steps: set[str] = set()
        self.failed_step = ""
        self.last_quota: dict | None = None
        self.custom_notice = ""

        self.lang = "vi"
        self.can_create = False
        self.recent: list[str] = []
        self.record: dict = {
            "notebook": "", "run": "", "source": "", "phase": "idle",
            "session_id": 0, "kernel": "", "owned_worker": "", "checked": 0.0, "error_code": "",
        }

        self._load_initial_state()
        self._build_ui()
        self._apply_static_texts()
        self.show_record()

        self.connect("close-request", self._on_close_request)
        self._timer_id = GLib.timeout_add(200, self._on_tick)

        if self.can_create:
            self.runner.fetch_quota_async(self._render_quota)
        if self.record.get("phase") in ("ready", "busy"):
            self.click("refresh")

    def _load_initial_state(self) -> None:
        try:
            data = self.runner.ui_state()
        except Exception as exc:
            if str(exc) == "backend_missing":
                self.custom_notice = I18N[self.lang]["backend_missing"]
            else:
                self.custom_notice = str(exc) or I18N[self.lang]["generic_error"]
            return
        rec = data.get("record")
        if isinstance(rec, dict):
            self.record.update(rec)
        if isinstance(data.get("recent"), list):
            self.recent = [str(x) for x in data["recent"] if x]
        self.lang = "en" if data.get("lang") == "en" else "vi"
        self.can_create = bool(data.get("can_create"))

    def _tr(self) -> dict:
        return I18N[self.lang]

    def _build_ui(self) -> None:
        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        outer.set_margin_top(16)
        outer.set_margin_bottom(16)
        outer.set_margin_start(18)
        outer.set_margin_end(18)
        self.set_child(outer)

        # 1. Header
        header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        titles = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        titles.set_hexpand(True)
        title_lbl = Gtk.Label(label="KGL Desktop", xalign=0.0)
        title_lbl.add_css_class("kgl-title")
        self.subtitle_lbl = Gtk.Label(xalign=0.0, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR)
        self.subtitle_lbl.add_css_class("kgl-subtitle")
        titles.append(title_lbl)
        titles.append(self.subtitle_lbl)
        header.append(titles)

        right_head = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        right_head.set_valign(Gtk.Align.START)

        self.quota_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        self.quota_box.add_css_class("kgl-quota-card")
        self.quota_box.set_visible(False)
        self.quota_lbl = Gtk.Label(xalign=1.0)
        self.quota_lbl.add_css_class("kgl-muted")
        self.quota_bar = Gtk.ProgressBar()
        self.quota_bar.add_css_class("kgl-quota-bar")
        self.quota_bar.set_size_request(148, 4)
        self.quota_box.append(self.quota_lbl)
        self.quota_box.append(self.quota_bar)
        right_head.append(self.quota_box)

        self.lang_btn = Gtk.Button()
        self.lang_btn.add_css_class("kgl-btn-small")
        self.lang_btn.set_valign(Gtk.Align.START)
        self.lang_btn.connect("clicked", lambda *_: self.toggle_language())
        right_head.append(self.lang_btn)

        header.append(right_head)
        outer.append(header)

        # 2. Session & Status Card
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        card.add_css_class("kgl-card")

        status_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.lamp = Gtk.Box()
        self.lamp.add_css_class("kgl-lamp")
        self.lamp.set_valign(Gtk.Align.CENTER)
        self.status_lbl = Gtk.Label(xalign=0.0, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR)
        self.status_lbl.set_hexpand(True)
        self.status_lbl.add_css_class("kgl-status")
        status_row.append(self.lamp)
        status_row.append(self.status_lbl)
        card.append(status_row)

        nb_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        self.nb_lbl = Gtk.Label(xalign=0.0)
        self.nb_lbl.add_css_class("kgl-muted")
        self.entry = Gtk.Entry()
        self.entry.set_hexpand(True)
        self.entry.add_css_class("kgl-entry")
        self.entry.set_text(self.record.get("notebook") or "")

        self.recent_popover = Gtk.Popover()
        self.recent_popover.add_css_class("kgl-popover")
        self.recent_list_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        self.recent_popover.set_child(self.recent_list_box)
        self.recent_btn = Gtk.MenuButton(popover=self.recent_popover)
        self.recent_btn.add_css_class("kgl-btn-small")

        nb_row.append(self.nb_lbl)
        nb_row.append(self.entry)
        nb_row.append(self.recent_btn)
        card.append(nb_row)

        self.endpoint_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.endpoint_row.set_visible(False)
        self.endpoint_lbl = Gtk.Label(xalign=0.0, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR)
        self.endpoint_lbl.set_hexpand(True)
        self.endpoint_lbl.add_css_class("kgl-muted")
        self.copy_btn = Gtk.Button()
        self.copy_btn.add_css_class("kgl-btn-small")
        self.copy_btn.set_valign(Gtk.Align.CENTER)
        self.copy_btn.connect("clicked", lambda *_: self.copy_api())
        self.endpoint_row.append(self.endpoint_lbl)
        self.endpoint_row.append(self.copy_btn)
        card.append(self.endpoint_row)

        outer.append(card)

        # 3. 6-Step Progress Card
        self.stepper = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.stepper.add_css_class("kgl-card")
        self.stepper.set_visible(False)
        self.progress = Gtk.ProgressBar()
        self.progress.add_css_class("kgl-progress")
        self.stepper.append(self.progress)

        grid = Gtk.Grid(column_spacing=14, row_spacing=4, column_homogeneous=True)
        self.step_labels: dict[str, Gtk.Label] = {}
        for idx, key in enumerate(STEP_KEYS):
            lbl = Gtk.Label(xalign=0.0, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR)
            lbl.add_css_class("kgl-step-wait")
            grid.attach(lbl, idx % 2, idx // 2, 1, 1)
            self.step_labels[key] = lbl
        self.stepper.append(grid)
        outer.append(self.stepper)

        # 4. Contextual Action Bar
        self.action_bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.left_actions = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.left_actions.set_hexpand(True)
        self.right_actions = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.action_bar.append(self.left_actions)
        self.action_bar.append(self.right_actions)

        self.buttons: dict[str, Gtk.Button] = {}
        specs = [
            ("start", "kgl-btn-accent", self.left_actions),
            ("chat", "kgl-btn-accent", self.left_actions),
            ("attach", "kgl-btn-secondary", self.left_actions),
            ("refresh", "kgl-btn-secondary", self.left_actions),
            ("stop-worker", "kgl-btn-secondary", self.left_actions),
            ("end-session", "kgl-btn-danger", self.right_actions),
            ("detach", "kgl-btn-secondary", self.right_actions),
            ("cancel", "kgl-btn-danger", self.right_actions),
        ]
        for action, css_cls, container in specs:
            btn = Gtk.Button()
            btn.add_css_class(css_cls)
            btn.connect("clicked", lambda _b, a=action: self.click(a))
            container.append(btn)
            self.buttons[action] = btn
        outer.append(self.action_bar)

        # 5. Footer
        footer = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.footer_lbl = Gtk.Label(xalign=0.0, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR)
        self.footer_lbl.set_hexpand(True)
        self.footer_lbl.add_css_class("kgl-footer")
        self.shortcut_btn = Gtk.Button()
        self.shortcut_btn.add_css_class("kgl-btn-small")
        self.shortcut_btn.set_valign(Gtk.Align.CENTER)
        self.shortcut_btn.connect("clicked", lambda *_: self.install_shortcut())
        footer.append(self.footer_lbl)
        footer.append(self.shortcut_btn)
        outer.append(footer)

    def _rebuild_recent_menu(self) -> None:
        child = self.recent_list_box.get_first_child()
        while child is not None:
            nxt = child.get_next_sibling()
            self.recent_list_box.remove(child)
            child = nxt
        for slug in self.recent:
            btn = Gtk.Button(label=slug)
            btn.add_css_class("kgl-recent-item")
            btn.connect("clicked", lambda _b, s=slug: self._pick_recent(s))
            self.recent_list_box.append(btn)
        self.recent_btn.set_visible(bool(self.recent) and not self.running and self.record.get("phase") == "idle")

    def _pick_recent(self, slug: str) -> None:
        self.entry.set_text(slug)
        self.recent_popover.popdown()

    def _apply_static_texts(self) -> None:
        tr = self._tr()
        self.lang_btn.set_label(tr["lang_btn"])
        self.subtitle_lbl.set_label(tr["subtitle"])
        self.nb_lbl.set_label(tr["notebook_label"])
        self.entry.set_placeholder_text(tr["notebook_placeholder"])
        self.recent_btn.set_label(tr["recent_btn"] + " ▾")
        self.endpoint_lbl.set_label(tr["endpoint_info"])
        self.copy_btn.set_label(tr["copy_api"])
        self.footer_lbl.set_label(tr["footer"])
        self.shortcut_btn.set_label(tr["pinned_menu"] if desktop_entry_exists() else tr["pin_menu"])
        if self.last_quota:
            self._render_quota(self.last_quota)

    def toggle_language(self) -> None:
        next_lang = "en" if self.lang == "vi" else "vi"
        try:
            self.runner.set_lang(next_lang)
        except (OSError, ValueError, subprocess.SubprocessError):
            self.custom_notice = self._tr()["generic_error"]
            self._apply_static_texts()
            self.show_record()
            return
        self.lang = next_lang
        if self.custom_notice in (I18N["vi"]["invalid_slug"], I18N["en"]["invalid_slug"]):
            self.custom_notice = self._tr()["invalid_slug"]
        elif self.custom_notice in (I18N["vi"]["backend_missing"], I18N["en"]["backend_missing"]):
            self.custom_notice = self._tr()["backend_missing"]
        else:
            self.custom_notice = ""
        self._apply_static_texts()
        self.show_record()

    def copy_api(self) -> None:
        display = Gdk.Display.get_default()
        if display is not None:
            display.get_clipboard().set(DEFAULT_PROXY_URL + "/v1")
        self.copy_btn.set_label(self._tr()["copied_api"])
        GLib.timeout_add(1500, self._reset_copy_label)

    def _reset_copy_label(self) -> bool:
        self.copy_btn.set_label(self._tr()["copy_api"])
        return False

    def install_shortcut(self) -> None:
        tr = self._tr()
        try:
            self.runner.install_desktop_sync()
        except Exception as exc:
            self.status_lbl.set_label(tr["pin_error"].format(err=exc))
        else:
            self.shortcut_btn.set_label(tr["pinned_menu"])

    def _render_quota(self, info: dict) -> bool:
        if not isinstance(info, dict) or not all(
            isinstance(info.get(k), (int, float)) and not isinstance(info.get(k), bool)
            for k in ("remaining_s", "total_s")
        ):
            return False
        self.last_quota = info
        text, ratio, color = format_quota_info(info, self.lang)
        self.quota_lbl.set_label(text)
        self.quota_bar.set_fraction(ratio)
        for cls in ("kgl-quota-ok", "kgl-quota-warn", "kgl-quota-danger"):
            self.quota_bar.remove_css_class(cls)
        if color == PALETTE["danger"]:
            self.quota_bar.add_css_class("kgl-quota-danger")
        elif color == PALETTE["warn"]:
            self.quota_bar.add_css_class("kgl-quota-warn")
        else:
            self.quota_bar.add_css_class("kgl-quota-ok")
        self.quota_box.set_visible(True)
        return False

    def _update_lamp(self) -> None:
        for cls in ("kgl-lamp-ok", "kgl-lamp-warn", "kgl-lamp-danger"):
            self.lamp.remove_css_class(cls)
        phase = self.record.get("phase", "idle")
        if self.running or phase == "busy":
            self.lamp.add_css_class("kgl-lamp-warn")
        elif phase == "ready" and self.checked_ready:
            self.lamp.add_css_class("kgl-lamp-ok")
        elif phase == "unknown" or self.record.get("error_code") or self.custom_notice:
            self.lamp.add_css_class("kgl-lamp-danger")

    def _render_stepper(self) -> None:
        show = (self.running and self.cancellable) or bool(self.failed_step)
        self.stepper.set_visible(show)
        if not show:
            return
        tr = self._tr()
        active_key = "worker" if self.current == "health" else self.current
        step_elapsed = int(time.monotonic() - self.step_started) if self.running and self.step_started else 0
        completed_count = len(self.done_steps)
        if self.launch_mode == "attach":
            completed_count = max(completed_count, 1)
        self.progress.set_fraction(min(1.0, (completed_count + (0.5 if self.running else 0.0)) / len(STEP_KEYS)))

        for key, lbl in self.step_labels.items():
            for cls in ("kgl-step-wait", "kgl-step-done", "kgl-step-active", "kgl-step-fail", "kgl-step-skip"):
                lbl.remove_css_class(cls)
            title = tr["steps"][key]
            if key == "create" and self.launch_mode == "attach":
                lbl.set_label(f"—  {tr['manual_step']}")
                lbl.add_css_class("kgl-step-skip")
            elif key == self.failed_step:
                lbl.set_label(f"✕  {title}")
                lbl.add_css_class("kgl-step-fail")
            elif key in self.done_steps:
                lbl.set_label(f"✓  {title}")
                lbl.add_css_class("kgl-step-done")
            elif self.running and key == active_key:
                lbl.set_label(f"●  {title} ({step_elapsed}s)")
                lbl.add_css_class("kgl-step-active")
            else:
                lbl.set_label(f"○  {title}")
                lbl.add_css_class("kgl-step-wait")

    def show_record(self) -> None:
        tr = self._tr()
        phase = self.record.get("phase", "idle")
        checked = float(self.record.get("checked") or 0.0)
        err_code = str(self.record.get("error_code") or "")
        last = time.strftime("%H:%M:%S", time.localtime(checked)) if checked else ""
        reason = tr["errors"].get(err_code, err_code)
        if self.custom_notice:
            self.status_lbl.set_label(self.custom_notice)
        else:
            label = tr["labels"].get(phase, phase)
            self.status_lbl.set_label(" · ".join(filter(None, [label, last, reason])))
        self.endpoint_row.set_visible(phase in ("ready", "busy") and self.checked_ready)
        self._rebuild_recent_menu()
        self._update_lamp()
        self._render_stepper()
        self.controls()

    def controls(self) -> None:
        tr = self._tr()
        btns = tr["buttons"]
        phase = self.record.get("phase", "idle")
        attached = phase != "idle"
        owns_gpu = self.record.get("source") == "created" and bool(
            self.record.get("session_id") or self.record.get("operation"))
        can_start = (not attached and self.can_create) or (attached and bool(self.record.get("kernel")))

        enabled = {
            "start": can_start,
            "attach": not attached,
            "refresh": attached,
            "chat": self.checked_ready,
            "stop-worker": bool(self.record.get("owned_worker")),
            "end-session": owns_gpu,
            "detach": attached and not owns_gpu,
        }
        start_text = btns["restart"] if phase == "worker-stopped" else btns["start"]
        self.buttons["start"].set_label(f"▶ {start_text}")
        self.buttons["chat"].set_label(f"{btns['chat']} ↗")
        for action in ("attach", "refresh", "stop-worker", "end-session", "detach", "cancel"):
            self.buttons[action].set_label(btns[action])

        visible: set[str] = set()
        if self.running:
            if self.cancellable:
                visible.add("cancel")
        elif not attached:
            if self.can_create:
                visible.add("start")
            visible.add("attach")
        elif self.checked_ready and phase == "ready":
            visible.update(("chat", "refresh"))
            if enabled["stop-worker"]:
                visible.add("stop-worker")
            visible.add("end-session" if owns_gpu else "detach")
        else:
            if enabled["start"]:
                visible.add("start")
            visible.add("refresh")
            if enabled["stop-worker"]:
                visible.add("stop-worker")
            visible.add("end-session" if owns_gpu else "detach")

        for action, button in self.buttons.items():
            active = (self.running and self.cancellable and not self.cancel_sent) if action == "cancel" else (
                enabled[action] and not self.running
            )
            button.set_sensitive(active)
            button.set_visible(action in visible)

        self.entry.set_sensitive(not self.running and not attached)
        self._rebuild_recent_menu()

    def _ask_url_modal(self, callback) -> None:
        if self.dialog_handler is not None:
            callback(self.dialog_handler("attach", self._tr()["dialogs"]["attach_prompt"]))
            return
        tr = self._tr()
        dlg = tr["dialogs"]
        btns = tr["buttons"]
        win = Gtk.Window(transient_for=self, modal=True, title=dlg["attach_title"])
        win.add_css_class("kgl-dialog")
        win.set_default_size(460, -1)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        box.set_margin_top(16)
        box.set_margin_bottom(16)
        box.set_margin_start(18)
        box.set_margin_end(18)
        win.set_child(box)

        lbl = Gtk.Label(label=dlg["attach_prompt"], xalign=0.0, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR)
        lbl.add_css_class("kgl-muted")
        pw = Gtk.PasswordEntry(show_peek_icon=True)
        pw.add_css_class("kgl-entry")
        pw.set_property("placeholder-text", dlg["attach_placeholder"])
        box.append(lbl)
        box.append(pw)

        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8, halign=Gtk.Align.END)
        cancel_btn = Gtk.Button(label=btns["close_dialog"])
        cancel_btn.add_css_class("kgl-btn-secondary")
        ok_btn = Gtk.Button(label=btns["ok"])
        ok_btn.add_css_class("kgl-btn-accent")
        row.append(cancel_btn)
        row.append(ok_btn)
        box.append(row)

        result = {"done": False}

        def finish(val: str):
            if result["done"]:
                return
            result["done"] = True
            win.destroy()
            callback(val)

        cancel_btn.connect("clicked", lambda *_: finish(""))
        ok_btn.connect("clicked", lambda *_: finish(pw.get_text().strip()))
        pw.connect("activate", lambda *_: finish(pw.get_text().strip()))
        win.connect("close-request", lambda *_: finish("") or False)
        win.present()

    def _confirm_modal(self, kind: str, title: str, body: str, ok_label: str, cancel_label: str,
                       danger: bool, callback) -> None:
        if self.dialog_handler is not None:
            callback(bool(self.dialog_handler(kind, body)))
            return
        win = Gtk.Window(transient_for=self, modal=True, title=title)
        win.add_css_class("kgl-dialog")
        win.set_default_size(440, -1)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
        box.set_margin_top(16)
        box.set_margin_bottom(16)
        box.set_margin_start(18)
        box.set_margin_end(18)
        win.set_child(box)

        lbl = Gtk.Label(label=body, xalign=0.0, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR)
        box.append(lbl)

        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8, halign=Gtk.Align.END)
        if cancel_label:
            c_btn = Gtk.Button(label=cancel_label)
            c_btn.add_css_class("kgl-btn-secondary")
            row.append(c_btn)
        else:
            c_btn = None
        ok_btn = Gtk.Button(label=ok_label)
        ok_btn.add_css_class("kgl-btn-danger" if danger else "kgl-btn-accent")
        row.append(ok_btn)
        box.append(row)

        done = {"v": False}

        def finish(confirmed: bool):
            if done["v"]:
                return
            done["v"] = True
            win.destroy()
            callback(confirmed)

        if c_btn is not None:
            c_btn.connect("clicked", lambda *_: finish(False))
        ok_btn.connect("clicked", lambda *_: finish(True))
        win.connect("close-request", lambda *_: finish(False) or False)
        win.present()

    def click(self, action: str) -> None:
        tr = self._tr()
        dlg = tr["dialogs"]
        btns = tr["buttons"]
        if action == "chat":
            webbrowser.open(DEFAULT_PROXY_URL + "/")
            return
        if action == "cancel":
            if self.runner.cancel():
                self.cancel_sent = True
                self.status_lbl.set_label(tr["cancelling"])
                self.controls()
            return
        if self.running:
            return

        phase = self.record.get("phase", "idle")
        slug = self.entry.get_text()
        if action == "attach" or (action == "start" and phase == "idle"):
            normalized = normalize_notebook(slug)
            if not normalized:
                self.custom_notice = tr["invalid_slug"]
                self.status_lbl.set_label(self.custom_notice)
                self._update_lamp()
                return
            slug = normalized
            self.entry.set_text(normalized)

        if action == "attach":
            self._ask_url_modal(lambda url: self._begin_action("attach", slug, url) if url else None)
            return
        if action == "end-session":
            warn = dlg["end_busy"] if phase == "busy" else ""
            prompt = dlg["end_prompt"].format(warn=warn, nb=self.record.get("notebook", ""))
            self._confirm_modal(
                "end-session", dlg["end_title"], prompt, btns["end-session"], btns["close_dialog"], True,
                lambda ok: self._begin_action("end-session", "", "") if ok else None,
            )
            return
        if action == "detach":
            if phase == "busy":
                prompt = dlg["detach_busy"]
            elif self.record.get("owned_worker"):
                prompt = dlg["detach_owned"]
            else:
                prompt = dlg["detach_plain"]
            self._confirm_modal(
                "detach", dlg["detach_title"], prompt, btns["detach"], btns["close_dialog"], False,
                lambda ok: self._begin_action("detach", "", "") if ok else None,
            )
            return
        self._begin_action(action, slug if action == "start" else "", "")

    def _begin_action(self, action: str, slug: str, url: str) -> None:
        tr = self._tr()
        phase = self.record.get("phase", "idle")
        self.custom_notice = ""
        self.running = True
        self.cancellable = action in ("start", "attach")
        self.cancel_sent = False
        self.checked_ready = False
        if self.cancellable:
            self.launch_mode = "attach" if action == "attach" or phase != "idle" else "create"
            self.done_steps = {"create", "connect"} if (action == "start" and phase != "idle") else set()
            self.failed_step = ""
        self.started = self.step_started = time.monotonic()
        self.current = action
        self.status_lbl.set_label(tr["checking"])
        self._update_lamp()
        self._render_stepper()
        self.controls()

        self.runner.start_action(
            action,
            notebook=slug if self.cancellable else "",
            stdin_data=url,
            expected_run=str(self.record.get("run") or ""),
            on_event=self._on_backend_event,
            on_done=self._on_backend_done,
        )

    def _on_backend_event(self, event: dict) -> bool:
        phase = str(event.get("phase") or "")
        step_key = "worker" if phase == "health" else phase
        outcome = event.get("outcome")
        if outcome == "started":
            self.current = phase
            self.step_started = time.monotonic()
        elif outcome == "done" and step_key in STEP_INDEX:
            self.done_steps.add(step_key)
        elif outcome == "failed" and step_key in STEP_INDEX:
            self.failed_step = step_key
        self._render_stepper()
        return False

    def _on_backend_done(self, rc: int, record: dict | None, error_msg: str) -> bool:
        self.running = False
        self.cancel_sent = False
        try:
            state = self.runner.ui_state()
            if isinstance(state.get("record"), dict):
                self.record.update(state["record"])
            if isinstance(state.get("recent"), list):
                self.recent = [str(x) for x in state["recent"] if x]
            self.can_create = bool(state.get("can_create"))
        except Exception:
            if isinstance(record, dict):
                self.record.update(record)
        if self.record.get("notebook"):
            self.entry.set_text(str(self.record["notebook"]))
        self.checked_ready = (rc == 0) and self.record.get("phase") == "ready"
        if self.checked_ready:
            self.failed_step = ""
        if error_msg == "backend_missing":
            self.custom_notice = self._tr()["backend_missing"]
        elif rc != 0 and not self.record.get("error_code"):
            self.custom_notice = error_msg or self._tr()["generic_error"]
        else:
            self.custom_notice = ""
        self.show_record()
        if self.can_create and (self.current in ("create", "proxy", "end-session") or rc == 0):
            self.runner.fetch_quota_async(self._render_quota)
        return False

    def _on_tick(self) -> bool:
        if self.running and not self.cancel_sent:
            tr = self._tr()
            elapsed = int(time.monotonic() - self.started)
            label = tr["labels"].get(self.current, tr["checking"])
            self.status_lbl.set_label(tr["elapsed_fmt"].format(label=label, s=elapsed))
            if self.cancellable:
                self._render_stepper()
        return True

    def _on_close_request(self, *_args) -> bool:
        if not self.running:
            self.runner.stop_background_queries()
            if self._timer_id:
                GLib.source_remove(self._timer_id)
                self._timer_id = 0
            return False
        dlg = self._tr()["dialogs"]
        btns = self._tr()["buttons"]
        if self.cancel_sent or not self.cancellable:
            self._confirm_modal("wait", dlg["wait_title"], dlg["wait_body"], btns["ok"], "", False, lambda _: None)
            return True
        self._confirm_modal(
            "close-running", dlg["cancel_title"], dlg["cancel_body"],
            btns["cancel_and_wait"], btns["keep_waiting"], True,
            lambda should_cancel: self.click("cancel") if should_cancel else None,
        )
        return True


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--backend-python", default="", help="Python interpreter with kgl installed")
    args, remaining = parser.parse_known_args(argv)
    backend_py = resolve_backend_python(args.backend_python)
    runner = BackendRunner(backend_py)

    GLib.set_prgname(APP_ID)
    Gtk.Window.set_default_icon_name(APP_ID)
    app = Gtk.Application(application_id=APP_ID)

    def on_activate(application: Gtk.Application):
        win = application.get_active_window()
        if win is None:
            win = KglGtkWindow(runner, application=application)
        win.present()

    app.connect("activate", on_activate)
    app.connect("shutdown", lambda *_: runner.stop_background_queries())
    return app.run([sys.argv[0], *remaining])


if __name__ == "__main__":
    raise SystemExit(main())
