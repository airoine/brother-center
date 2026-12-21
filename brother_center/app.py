"""GTK 4 / Libadwaita application entry point and CSS styles."""

from __future__ import annotations

import sys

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
    padding: 18px 20px;
}

.toners-panel {
    padding: 16px 20px;
}

.toner-card {
    padding: 4px 0;
}

.toner-dot {
    border-radius: 999px;
    border: 1px solid alpha(currentColor, 0.25);
}

.toner-dot.toner-bk { background-color: #242424; }
.toner-dot.toner-c  { background-color: #00AEEF; }
.toner-dot.toner-m  { background-color: #EC008C; }
.toner-dot.toner-y  { background-color: #F2C200; }

progressbar.toner-bar trough {
    min-height: 14px;
    border-radius: 7px;
}

progressbar.toner-bar progress {
    min-height: 14px;
    border-radius: 7px;
}

progressbar.toner-bk progress { background-color: #303030; }
progressbar.toner-c  progress { background-color: #00AEEF; }
progressbar.toner-m  progress { background-color: #EC008C; }
progressbar.toner-y  progress { background-color: #F0BE00; }

.status-pill {
    padding: 4px 12px;
    border-radius: 999px;
    font-weight: 700;
    font-size: 0.9em;
}

.pill-ok {
    background-color: alpha(#2EC27E, 0.18);
    color: #1A8F58;
}

.pill-sleep {
    background-color: alpha(#3584E4, 0.16);
    color: #1C71D8;
}

.pill-warning {
    background-color: alpha(#F57900, 0.18);
    color: #C64600;
}

.pill-error {
    background-color: alpha(#E01B24, 0.18);
    color: #C01C28;
}

.pill-neutral {
    background-color: alpha(currentColor, 0.10);
}

.preview-frame {
    background-color: alpha(currentColor, 0.04);
    border-radius: 10px;
    padding: 12px;
}
"""


class BrotherCenterApp(Adw.Application):
    def __init__(self) -> None:
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.DEFAULT_FLAGS)

    def do_startup(self) -> None:
        Adw.Application.do_startup(self)
        cfg = load_config()
        init_language(str(cfg.get("language", "auto")))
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

    def do_activate(self) -> None:
        win = self.props.active_window
        if not win:
            win = MainWindow(self)
        win.present()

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
