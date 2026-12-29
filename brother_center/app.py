"""GTK 4 / Libadwaita application entry point, CSS styles, CLI file opening, and desktop notifications."""

from __future__ import annotations

import sys
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gio, GLib, Gtk

from brother_center import APP_ID, APP_NAME
from brother_center.config import load_config
from brother_center.i18n import init_language
from brother_center.ui.window import MainWindow


APP_CSS = b"""
.hero-card {
    padding: 14px 18px;
}

.panel-card {
    padding: 14px 16px;
}

.toners-panel {
    padding: 12px 16px;
}

.toner-card {
    padding: 2px 0;
}

.toner-dot {
    border-radius: 999px;
    border: 1.5px solid alpha(currentColor, 0.32);
}

.toner-dot.toner-bk { background-color: #242424; }
.toner-dot.toner-c  { background-color: #00AEEF; }
.toner-dot.toner-m  { background-color: #EC008C; }
.toner-dot.toner-y  { background-color: #F2C200; }

progressbar.toner-bar trough {
    min-height: 10px;
    border-radius: 5px;
}

progressbar.toner-bar progress {
    min-height: 10px;
    border-radius: 5px;
}

progressbar.toner-bk progress { background-color: alpha(@window_fg_color, 0.78); }
progressbar.toner-c  progress { background-color: #00AEEF; }
progressbar.toner-m  progress { background-color: #EC008C; }
progressbar.toner-y  progress { background-color: #F0BE00; }

progressbar.maint-bar trough {
    min-height: 7px;
    border-radius: 4px;
}

progressbar.maint-bar progress {
    min-height: 7px;
    border-radius: 4px;
    background-color: #2EC27E;
}

progressbar.maint-bar.maint-low progress {
    background-color: #F57900;
}

.status-pill {
    padding: 3px 11px;
    border-radius: 999px;
    font-weight: 700;
    font-size: 0.86em;
}

.header-status-btn {
    padding: 3px 10px;
    border-radius: 999px;
    min-height: 26px;
}

.status-dot {
    min-width: 8px;
    min-height: 8px;
    border-radius: 999px;
}

.dot-ok      { background-color: #2EC27E; }
.dot-sleep   { background-color: #3584E4; }
.dot-warning { background-color: #F57900; }
.dot-error   { background-color: #E01B24; }
.dot-neutral { background-color: alpha(currentColor, 0.35); }

.pill-ok {
    background-color: alpha(@success_color, 0.18);
    color: @success_color;
}

.pill-sleep {
    background-color: alpha(#3584E4, 0.20);
    color: #62A0EA;
}

.pill-warning {
    background-color: alpha(@warning_color, 0.20);
    color: @warning_color;
}

.pill-error {
    background-color: alpha(@error_color, 0.20);
    color: @error_color;
}

.pill-neutral {
    background-color: alpha(currentColor, 0.10);
}

.kpi-tile {
    padding: 12px 14px;
}

.kpi-value {
    font-size: 1.45em;
    font-weight: 800;
}

.action-footer {
    padding: 10px 16px;
    background-color: alpha(currentColor, 0.03);
}

.sidebar-footer {
    padding: 10px 14px 12px 14px;
    background-color: alpha(currentColor, 0.03);
}

.dropzone-card {
    border: 2px dashed alpha(currentColor, 0.20);
    border-radius: 12px;
    background-color: alpha(currentColor, 0.025);
    padding: 28px 20px;
}

.dropzone-card:drop(active) {
    border-color: @accent_bg_color;
    background-color: alpha(@accent_bg_color, 0.10);
}

.preview-frame {
    background-color: alpha(currentColor, 0.04);
    border-radius: 10px;
}

.thumb-strip {
    padding: 6px 8px;
    background-color: alpha(currentColor, 0.035);
    border-radius: 10px;
}

button.thumb-btn {
    padding: 4px;
    border-radius: 8px;
    border: 2px solid transparent;
    background-color: alpha(currentColor, 0.03);
}

button.thumb-btn.thumb-active {
    border-color: @accent_bg_color;
    background-color: alpha(@accent_bg_color, 0.14);
}

.segmented-group button {
    padding-left: 10px;
    padding-right: 10px;
    min-height: 30px;
    font-size: 0.9em;
}

.compact-pill-summary {
    padding: 4px 10px;
    border-radius: 8px;
    background-color: alpha(currentColor, 0.06);
    font-size: 0.88em;
}
"""


def apply_color_scheme(scheme: str) -> None:
    """Apply Libadwaita color scheme ('system', 'light', or 'dark') immediately."""
    sm = Adw.StyleManager.get_default()
    mapping = {
        "system": Adw.ColorScheme.DEFAULT,
        "light": Adw.ColorScheme.FORCE_LIGHT,
        "dark": Adw.ColorScheme.FORCE_DARK,
    }
    sm.set_color_scheme(mapping.get((scheme or "system").lower(), Adw.ColorScheme.DEFAULT))


class BrotherCenterApp(Adw.Application):
    def __init__(self) -> None:
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.HANDLES_OPEN)

    def do_startup(self) -> None:
        Adw.Application.do_startup(self)
        cfg = load_config()
        init_language(str(cfg.get("language", "auto")))
        apply_color_scheme(str(cfg.get("color_scheme", "system")))
        GLib.set_prgname(APP_ID)
        GLib.set_application_name(APP_NAME)
        Gtk.Window.set_default_icon_name(APP_ID)
        provider = Gtk.CssProvider()
        provider.load_from_data(APP_CSS)
        display = Gdk.Display.get_default()
        if display is not None:
            Gtk.StyleContext.add_provider_for_display(
                display,
                provider,
                Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION,
            )

    def _ensure_window(self) -> MainWindow:
        win = self.props.active_window
        if not isinstance(win, MainWindow):
            win = MainWindow(self)
        return win

    def do_activate(self) -> None:
        win = self._ensure_window()
        win.present()

    def do_open(self, files: list[Gio.File], _n_files: int, _hint: str) -> None:
        """Handle files passed via CLI or 'Open With Brother Center' in Ubuntu Files."""
        win = self._ensure_window()
        paths = [Path(gf.get_path()) for gf in files if gf.get_path()]
        if paths:
            win.open_files_for_printing(paths)
        win.present()

    def notify(self, notif_id: str, title: str, body: str) -> None:
        """Send a native desktop notification (graceful no-op if unavailable)."""
        try:
            notif = Gio.Notification.new(title)
            notif.set_body(body)
            notif.set_icon(Gio.ThemedIcon.new(APP_ID))
            self.send_notification(notif_id, notif)
        except Exception:
            pass

    def reload_window(self, active_tab: str = "settings", toast_message: str = "") -> None:
        """Recreate the main window immediately after a language switch."""
        old_win = self.props.active_window
        new_win = MainWindow(self)
        new_win.select_tab(active_tab)
        new_win.present()
        if toast_message:
            new_win.show_toast(toast_message)
        if old_win is not None:
            old_win.close()


def main(argv: list[str] | None = None) -> int:
    app = BrotherCenterApp()
    return int(app.run(argv if argv is not None else sys.argv))


if __name__ == "__main__":
    raise SystemExit(main())
