"""Main Libadwaita window combining Dashboard, Print, Scan, and Settings tabs."""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Any, Callable, Optional

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, GLib, Gtk, Pango

from brother_center import APP_ID, APP_NAME, __version__
from brother_center.config import load_config, save_config
from brother_center.discovery import (
    DiscoveredPrinter,
    DiscoveredScanner,
    discover_printer_ip,
    list_cups_printers,
    list_scanners,
    pick_default_printer,
)
from brother_center.i18n import get_language, init_language, tr
from brother_center.ipp_client import PrinterStatus, get_printer_status, translate_reason
from brother_center.printer import get_printer_capabilities, list_jobs
from brother_center.snmp_client import query_snmp_maintenance
from brother_center.ui.dashboard_page import DashboardPage
from brother_center.ui.print_page import PrintPage
from brother_center.ui.scan_page import ScanPage
from brother_center.ui.settings_page import SettingsPage


class MainWindow(Adw.ApplicationWindow):
    """Brother Center all-in-one main window."""

    def __init__(self, app: Adw.Application) -> None:
        super().__init__(application=app, title=APP_NAME)
        self.set_default_size(1120, 720)
        self.set_size_request(780, 560)

        self._config: dict[str, Any] = load_config()
        self._active_printer: Optional[DiscoveredPrinter] = None
        self._active_ip: Optional[str] = None
        self._printers: list[DiscoveredPrinter] = []
        self._scanners: list[DiscoveredScanner] = []
        self._timer_id: int = 0
        self._notified_alerts: set[str] = set()

        self._toast_overlay = Adw.ToastOverlay()
        toolbar_view = Adw.ToolbarView()
        self._toast_overlay.set_child(toolbar_view)
        self.set_content(self._toast_overlay)

        header = Adw.HeaderBar()

        # Compact live printer status indicator in the header bar (visible across all tabs)
        self._header_status_btn = Gtk.Button()
        self._header_status_btn.add_css_class("flat")
        self._header_status_btn.add_css_class("header-status-btn")
        self._header_status_btn.connect("clicked", lambda _b: self.select_tab("dashboard"))
        hs_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self._header_dot = Gtk.Box()
        self._header_dot.set_size_request(8, 8)
        self._header_dot.set_valign(Gtk.Align.CENTER)
        self._header_dot.add_css_class("status-dot")
        self._header_dot.add_css_class("dot-neutral")
        self._header_printer_lbl = Gtk.Label(label=tr("dashboard.connecting"))
        self._header_printer_lbl.add_css_class("caption")
        self._header_printer_lbl.set_max_width_chars(22)
        self._header_printer_lbl.set_ellipsize(Pango.EllipsizeMode.END)
        hs_box.append(self._header_dot)
        hs_box.append(self._header_printer_lbl)
        self._header_status_btn.set_child(hs_box)
        header.pack_start(self._header_status_btn)

        self._stack = Adw.ViewStack()
        switcher = Adw.ViewSwitcher(stack=self._stack, policy=Adw.ViewSwitcherPolicy.WIDE)
        header.set_title_widget(switcher)

        about_btn = Gtk.Button(icon_name="help-about-symbolic", tooltip_text=tr("window.about_tooltip"))
        about_btn.connect("clicked", self._on_about)
        header.pack_end(about_btn)

        self._header_refresh_btn = Gtk.Button(
            icon_name="view-refresh-symbolic",
            tooltip_text=tr("window.refresh_tooltip"),
        )
        self._header_refresh_btn.connect("clicked", lambda _b: self.refresh_status_async())
        header.pack_end(self._header_refresh_btn)

        toolbar_view.add_top_bar(header)

        # Non-blocking top error banner (never overlaps fixed bottom Scan/Print/Export bars)
        self._error_banner = Adw.Banner(title="", button_label=tr("window.banner_dismiss"))
        self._error_banner.set_revealed(False)
        self._error_banner.connect("button-clicked", lambda _b: self._error_banner.set_revealed(False))
        toolbar_view.add_top_bar(self._error_banner)

        toolbar_view.set_content(self._stack)

        self._dashboard = DashboardPage(
            on_refresh=self.refresh_status_async,
            on_toast=self.show_toast,
            on_error=self.show_error,
            on_navigate=self.select_tab,
            get_printer_name=self.get_printer_name,
            get_printer_ip=self.get_printer_ip,
        )
        self._print_page = PrintPage(
            get_printer_name=self.get_printer_name,
            on_toast=self.show_toast,
            on_error=self.show_error,
            on_printed=self.refresh_status_async,
        )
        self._scan_page = ScanPage(
            get_printer_name=self.get_printer_name,
            get_printer_ip=self.get_printer_ip,
            get_default_save_dir=lambda: str(self._config.get("default_save_dir", "")),
            on_rediscover_scanners=self.discover_scanners_async,
            on_scanners_refreshed=self._apply_scanners,
            on_toast=self.show_toast,
            on_error=self.show_error,
            profiles=list(self._config.get("scan_profiles", []) or []),
            on_profiles_changed=self._on_profiles_changed,
        )
        self._scan_page.apply_defaults(
            dpi=int(self._config.get("default_scan_dpi", 300)),
            mode=str(self._config.get("default_scan_mode", "color")),
            page_format=str(self._config.get("default_scan_format", "A4")),
        )
        self._settings_page = SettingsPage(
            config=self._config,
            on_save=self._on_save_config,
            on_rediscover=self.rediscover_all_async,
            on_theme_changed=self._on_theme_changed,
            on_toast=self.show_toast,
        )

        p1 = self._stack.add_titled(self._dashboard, "dashboard", tr("tab.dashboard"))
        p1.set_icon_name("printer-symbolic")

        p2 = self._stack.add_titled(self._print_page, "print", tr("tab.print"))
        p2.set_icon_name("document-print-symbolic")

        p3 = self._stack.add_titled(self._scan_page, "scan", tr("tab.scan"))
        p3.set_icon_name("scanner-symbolic")

        p4 = self._stack.add_titled(self._settings_page, "settings", tr("tab.settings"))
        p4.set_icon_name("emblem-system-symbolic")

        self.connect("close-request", self._on_close)
        self._install_shortcuts()

        self.rediscover_all_async()
        self._reset_auto_refresh()

    def _install_shortcuts(self) -> None:
        """Install global keyboard shortcuts for fast navigation and scan/print actions."""
        ctrl = Gtk.ShortcutController.new()
        ctrl.set_scope(Gtk.ShortcutScope.MANAGED)

        def add_sc(accel: str, handler: Callable[[], bool]) -> None:
            trig = Gtk.ShortcutTrigger.parse_string(accel)
            if trig is None:
                return
            action = Gtk.CallbackAction.new(lambda _w, _args: handler())
            ctrl.add_shortcut(Gtk.Shortcut.new(trig, action))

        def _tab(name: str) -> bool:
            self.select_tab(name)
            return True

        def _refresh() -> bool:
            self.refresh_status_async()
            return True

        def _ctrl_enter() -> bool:
            if self._stack.get_visible_child_name() == "scan":
                self._scan_page.trigger_scan()
                return True
            return False

        def _ctrl_p() -> bool:
            cur = self._stack.get_visible_child_name()
            if cur == "print":
                self._print_page.trigger_print()
                return True
            if cur == "scan":
                self._scan_page.trigger_photocopy()
                return True
            return False

        def _ctrl_s() -> bool:
            cur = self._stack.get_visible_child_name()
            if cur == "scan":
                self._scan_page.trigger_save_pdf()
                return True
            if cur == "settings":
                self._settings_page.trigger_save()
                return True
            return False

        def _ctrl_c() -> bool:
            if self._stack.get_visible_child_name() != "scan":
                return False
            # Do not override normal text copying inside entry fields or selectable labels
            focus = self.get_focus()
            if isinstance(focus, (Gtk.Editable, Gtk.Text)):
                return False
            if isinstance(focus, Gtk.Label) and focus.get_selectable():
                return False
            self._scan_page.copy_current_page_to_clipboard()
            return True

        def _zoom(mode: str) -> bool:
            if self._stack.get_visible_child_name() != "scan":
                return False
            if mode == "in":
                self._scan_page.zoom_in()
            elif mode == "out":
                self._scan_page.zoom_out()
            else:
                self._scan_page.zoom_fit()
            return True

        add_sc("<Control>1", lambda: _tab("dashboard"))
        add_sc("<Control>2", lambda: _tab("print"))
        add_sc("<Control>3", lambda: _tab("scan"))
        add_sc("<Control>4", lambda: _tab("settings"))
        add_sc("<Control>r", _refresh)
        add_sc("F5", _refresh)
        add_sc("<Control>Return", _ctrl_enter)
        add_sc("<Control>p", _ctrl_p)
        add_sc("<Control>s", _ctrl_s)
        add_sc("<Control>c", _ctrl_c)
        add_sc("<Control>plus", lambda: _zoom("in"))
        add_sc("<Control>equal", lambda: _zoom("in"))
        add_sc("<Control>minus", lambda: _zoom("out"))
        add_sc("<Control>0", lambda: _zoom("fit"))

        self.add_controller(ctrl)

    def select_tab(self, name: str) -> None:
        self._stack.set_visible_child_name(name)

    def open_files_for_printing(self, paths: list[Path]) -> None:
        self._print_page.add_files(paths)
        self.select_tab("print")

    def get_printer_name(self) -> str:
        if self._active_printer:
            return self._active_printer.name
        return str(self._config.get("printer_name", ""))

    def get_printer_ip(self) -> Optional[str]:
        return self._active_ip

    def show_toast(
        self,
        message: str,
        action_label: Optional[str] = None,
        on_action: Optional[Callable[[], None]] = None,
    ) -> None:
        self._error_banner.set_revealed(False)
        toast = Adw.Toast(title=message, timeout=5 if action_label else 3)
        if action_label and on_action is not None:
            toast.set_button_label(action_label)
            toast.connect("button-clicked", lambda _t: on_action())
        self._toast_overlay.add_toast(toast)

    def show_error(self, message: str) -> None:
        """Display an error in the top dismissible banner without covering bottom action bars."""
        clean = " ".join(str(message).splitlines()).strip()
        self._error_banner.set_title(clean)
        self._error_banner.set_revealed(True)

    def _update_header_status(self, status: PrinterStatus) -> None:
        for cls in ("dot-ok", "dot-sleep", "dot-warning", "dot-error", "dot-neutral"):
            self._header_dot.remove_css_class(cls)

        low_lbl = status.state_label.lower()
        if not status.online or status.state == "stopped":
            self._header_dot.add_css_class("dot-error")
        elif status.state == "processing":
            self._header_dot.add_css_class("dot-warning")
        elif any(k in low_lbl for k in ("veille", "sleep", "reposo", "ruhezustand", "standby")):
            self._header_dot.add_css_class("dot-sleep")
        else:
            self._header_dot.add_css_class("dot-ok")

        short_name = status.printer_name or status.model or tr("window.header_no_printer")
        self._header_printer_lbl.set_text(short_name)
        tip = f"{status.model or short_name} — {status.state_label}"
        if status.ip:
            tip += f" ({status.ip})"
        self._header_status_btn.set_tooltip_text(tip)

    def _set_loading(self, loading: bool) -> None:
        self._dashboard.set_loading(loading)
        self._header_refresh_btn.set_sensitive(not loading)

    def rediscover_all_async(self) -> None:
        self._set_loading(True)
        pref_printer = str(self._config.get("printer_name", ""))
        pref_ip = str(self._config.get("printer_ip", ""))
        include_completed = self._dashboard.wants_completed_jobs()

        def worker() -> None:
            printers = list_cups_printers()
            selected = pick_default_printer(pref_printer)
            uri = selected.device_uri if selected else ""
            ip = discover_printer_ip(preferred_ip=pref_ip, device_uri=uri)
            GLib.idle_add(self.discover_scanners_async, ip)
            printer_name = selected.name if selected else pref_printer
            status = get_printer_status(printer_name, ip=ip)
            caps = get_printer_capabilities(printer_name)
            snmp = query_snmp_maintenance(ip)
            jobs = list_jobs(selected.name if selected else "", include_completed=include_completed)

            def apply_printer() -> None:
                self._printers = printers
                self._active_printer = selected
                self._active_ip = ip
                self._set_loading(False)
                self._update_header_status(status)
                self._dashboard.set_capabilities(caps)
                self._print_page.set_capabilities(caps)
                self._print_page.refresh_printer_label()
                self._scan_page.set_capabilities(caps)
                self._dashboard.update_status(status, jobs, snmp=snmp)
                self._maybe_notify_alerts(status)
                self._settings_page.update_devices(self._printers, self._scanners, detected_ip=ip or "")

            GLib.idle_add(apply_printer)

        threading.Thread(target=worker, daemon=True).start()

    def discover_scanners_async(self, printer_ip: Optional[str] = None) -> None:
        pref_scanner = str(self._config.get("scanner_device", ""))
        ip_hint = (printer_ip or self._active_ip or str(self._config.get("printer_ip", ""))).strip() or None

        def worker() -> None:
            quick = list_scanners(use_full_probe=False, printer_ip=ip_hint)
            if quick:
                GLib.idle_add(self._apply_scanners, quick, pref_scanner)

            full = list_scanners(use_full_probe=True, printer_ip=ip_hint)
            if full or not quick:
                GLib.idle_add(self._apply_scanners, full, pref_scanner)

        threading.Thread(target=worker, daemon=True).start()

    def _apply_scanners(self, scanners: list[DiscoveredScanner], pref_scanner: str) -> None:
        self._scanners = scanners
        self._scan_page.set_scanners(scanners, preferred_device=pref_scanner)
        self._settings_page.update_devices(self._printers, self._scanners, detected_ip=self._active_ip or "")

    def refresh_status_async(self) -> None:
        self._set_loading(True)
        printer_name = self.get_printer_name()
        ip = self._active_ip
        include_completed = self._dashboard.wants_completed_jobs()

        def worker() -> None:
            status = get_printer_status(printer_name, ip=ip)
            snmp = query_snmp_maintenance(ip)
            jobs = list_jobs(printer_name, include_completed=include_completed)

            def apply() -> None:
                self._set_loading(False)
                self._update_header_status(status)
                self._dashboard.update_status(status, jobs, snmp=snmp)
                self._maybe_notify_alerts(status)

            GLib.idle_add(apply)

        threading.Thread(target=worker, daemon=True).start()

    def _maybe_notify_alerts(self, status: PrinterStatus) -> None:
        if not bool(self._config.get("enable_notifications", True)):
            return
        app = self.get_application()
        if app is None or not hasattr(app, "notify"):
            return
        printer_label = status.model or status.printer_name or APP_NAME

        for toner in status.toners:
            if toner.is_low:
                key = f"low-{toner.code}"
                if key not in self._notified_alerts:
                    self._notified_alerts.add(key)
                    app.notify(
                        key,
                        tr("notif.low_supply_title"),
                        tr("notif.low_supply_body", printer=printer_label, supply=toner.label, level=toner.level),
                    )

        critical_prefixes = ("media-jam", "media-empty", "toner-empty", "cover-open", "door-open", "marker-supply-empty")
        for reason in status.state_reasons:
            if any(reason.startswith(p) for p in critical_prefixes):
                key = f"reason-{reason}"
                if key not in self._notified_alerts:
                    self._notified_alerts.add(key)
                    app.notify(
                        key,
                        tr("notif.alert_title"),
                        tr("notif.alert_body", printer=printer_label, reason=translate_reason(reason)),
                    )

    def _on_profiles_changed(self, profiles: list[dict[str, Any]]) -> None:
        self._config["scan_profiles"] = profiles
        try:
            save_config(self._config)
        except Exception:
            pass

    def _on_theme_changed(self, scheme: str) -> None:
        from brother_center.app import apply_color_scheme

        apply_color_scheme(scheme)
        self._config["color_scheme"] = scheme
        try:
            save_config(self._config)
        except Exception:
            pass

    def _on_save_config(self, new_cfg: dict[str, Any]) -> None:
        from brother_center.app import apply_color_scheme

        prev_lang = get_language()
        self._config = new_cfg
        apply_color_scheme(str(new_cfg.get("color_scheme", "system")))
        try:
            save_config(new_cfg)
        except Exception as exc:
            self.show_error(tr("toast.save_error", error=exc))
            return

        new_lang = init_language(str(new_cfg.get("language", "auto")))
        if new_lang != prev_lang:
            app = self.get_application()
            if app is not None and hasattr(app, "reload_window"):
                app.reload_window(active_tab="settings", toast_message=tr("toast.settings_saved"))
                return

        self.show_toast(tr("toast.settings_saved"))
        self._reset_auto_refresh()
        self.rediscover_all_async()

    def _reset_auto_refresh(self) -> None:
        if self._timer_id:
            GLib.source_remove(self._timer_id)
            self._timer_id = 0
        secs = int(self._config.get("auto_refresh_seconds", 60))
        if secs > 0:
            self._timer_id = GLib.timeout_add_seconds(secs, self._on_timer_tick)

    def _on_timer_tick(self) -> bool:
        self.refresh_status_async()
        return True

    def _on_about(self, _btn: Gtk.Button) -> None:
        if hasattr(Adw, "AboutDialog"):
            about = Adw.AboutDialog(
                application_name=APP_NAME,
                application_icon=APP_ID,
                version=__version__,
                comments=tr("window.about_comments"),
                developer_name="airoine",
                website="https://github.com/airoine/brother-center",
                issue_url="https://github.com/airoine/brother-center/issues",
                license_type=Gtk.License.GPL_3_0,
            )
            about.present(self)
        else:
            about = Adw.AboutWindow(
                transient_for=self,
                application_name=APP_NAME,
                application_icon=APP_ID,
                version=__version__,
                comments=tr("window.about_comments"),
                developer_name="airoine",
                website="https://github.com/airoine/brother-center",
                issue_url="https://github.com/airoine/brother-center/issues",
                license_type=Gtk.License.GPL_3_0,
            )
            about.present()

    def _on_close(self, _win: Gtk.Window) -> bool:
        if self._timer_id:
            GLib.source_remove(self._timer_id)
            self._timer_id = 0
        self._scan_page.cleanup()
        return False
