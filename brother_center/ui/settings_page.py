"""Settings tab: printer, network IP, scanner, language selector, folder, and diagnostics."""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any, Callable

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gio, GLib, Gtk

from brother_center.discovery import DiscoveredPrinter, DiscoveredScanner
from brother_center.i18n import available_languages, detect_system_language, tr
from brother_center.scanner import ocr_backend_available


REFRESH_KEYS = [
    ("settings.refresh_30", 30),
    ("settings.refresh_60", 60),
    ("settings.refresh_300", 300),
    ("settings.refresh_0", 0),
]


class SettingsPage(Gtk.ScrolledWindow):
    """Persistent configuration and system diagnostics."""

    def __init__(
        self,
        config: dict[str, Any],
        on_save: Callable[[dict[str, Any]], None],
        on_rediscover: Callable[[], None],
    ) -> None:
        super().__init__()
        self.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self._config = dict(config)
        self._on_save = on_save
        self._on_rediscover = on_rediscover
        self._printers: list[DiscoveredPrinter] = []
        self._scanners: list[DiscoveredScanner] = []

        clamp = Adw.Clamp(maximum_size=780, tightening_threshold=560)
        clamp.set_margin_top(20)
        clamp.set_margin_bottom(28)
        clamp.set_margin_start(16)
        clamp.set_margin_end(16)

        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=20)
        clamp.set_child(root)
        self.set_child(clamp)

        # --- Printer & scanner connection ---
        dev_group = Adw.PreferencesGroup(
            title=tr("settings.conn_title"),
            description=tr("settings.conn_desc"),
        )

        self._combo_printer = Adw.ComboRow(title=tr("settings.cups_printer"))
        self._combo_printer.set_model(Gtk.StringList.new([tr("settings.auto")]))
        dev_group.add(self._combo_printer)

        self._entry_ip = Adw.EntryRow(title=tr("settings.fixed_ip"))
        self._entry_ip.set_text(str(self._config.get("printer_ip", "")))
        dev_group.add(self._entry_ip)

        self._combo_scanner = Adw.ComboRow(title=tr("settings.default_scanner"))
        self._combo_scanner.set_model(Gtk.StringList.new([tr("settings.auto")]))
        dev_group.add(self._combo_scanner)

        root.append(dev_group)

        # --- General preferences ---
        pref_group = Adw.PreferencesGroup(title=tr("settings.prefs_title"))

        # Language selector (System default + all discovered locale files)
        langs = available_languages()
        sys_code = detect_system_language()
        sys_name = dict(langs).get(sys_code, sys_code.upper())
        self._lang_codes: list[str] = ["auto"] + [code for code, _ in langs]
        lang_labels = [tr("settings.language_auto", lang=sys_name)] + [name for _, name in langs]

        self._combo_lang = Adw.ComboRow(title=tr("settings.language"))
        self._combo_lang.set_model(Gtk.StringList.new(lang_labels))
        cur_lang = str(self._config.get("language", "auto")).lower()
        self._combo_lang.set_selected(self._lang_codes.index(cur_lang) if cur_lang in self._lang_codes else 0)
        pref_group.add(self._combo_lang)

        self._combo_refresh = Adw.ComboRow(title=tr("settings.auto_refresh"))
        self._combo_refresh.set_model(Gtk.StringList.new([tr(k) for k, _ in REFRESH_KEYS]))
        cur_refresh = int(self._config.get("auto_refresh_seconds", 60))
        sel_idx = 1
        for i, (_, sec) in enumerate(REFRESH_KEYS):
            if sec == cur_refresh:
                sel_idx = i
                break
        self._combo_refresh.set_selected(sel_idx)
        pref_group.add(self._combo_refresh)

        self._switch_notif = Adw.SwitchRow(
            title=tr("settings.notifications"),
            subtitle=tr("settings.notifications_sub"),
        )
        self._switch_notif.set_active(bool(self._config.get("enable_notifications", True)))
        pref_group.add(self._switch_notif)

        self._save_dir_row = Adw.ActionRow(
            title=tr("settings.save_dir"),
            subtitle=str(self._config.get("default_save_dir", str(Path.home() / "Documents"))),
        )
        btn_dir = Gtk.Button(label=tr("settings.btn_choose"))
        btn_dir.set_valign(Gtk.Align.CENTER)
        btn_dir.connect("clicked", self._on_pick_folder)
        self._save_dir_row.add_suffix(btn_dir)
        pref_group.add(self._save_dir_row)

        root.append(pref_group)

        # Save / Re-detect buttons
        btn_bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        btn_bar.set_halign(Gtk.Align.END)

        btn_redetect = Gtk.Button(label=tr("settings.btn_redetect"))
        btn_redetect.connect("clicked", lambda _b: self._on_rediscover())

        btn_save = Gtk.Button(label=tr("settings.btn_save"))
        btn_save.add_css_class("suggested-action")
        btn_save.connect("clicked", self._handle_save)

        btn_bar.append(btn_redetect)
        btn_bar.append(btn_save)
        root.append(btn_bar)

        # --- System diagnostics ---
        diag_group = Adw.PreferencesGroup(
            title=tr("settings.diag_title"),
            description=tr("settings.diag_desc"),
        )
        checks = [
            (tr("settings.diag_cups"), shutil.which("lpstat") is not None),
            (tr("settings.diag_ipptool"), shutil.which("ipptool") is not None),
            (tr("settings.diag_sane"), shutil.which("scanimage") is not None),
            (tr("settings.diag_airscan"), shutil.which("airscan-discover") is not None),
            (tr("settings.diag_brscan"), any(shutil.which(t) for t in ("brsaneconfig5", "brsaneconfig4", "brsaneconfig3"))),
            (tr("settings.diag_ocr"), ocr_backend_available() is not None),
        ]
        for label, ok in checks:
            row = Adw.ActionRow(
                title=label,
                subtitle=tr("settings.diag_available") if ok else tr("settings.diag_missing"),
            )
            ico = Gtk.Image.new_from_icon_name("emblem-ok-symbolic" if ok else "dialog-warning-symbolic")
            ico.add_css_class("success" if ok else "warning")
            row.add_suffix(ico)
            diag_group.add(row)

        root.append(diag_group)

    def update_devices(
        self,
        printers: list[DiscoveredPrinter],
        scanners: list[DiscoveredScanner],
        detected_ip: str = "",
    ) -> None:
        self._printers = printers
        self._scanners = scanners

        p_labels = [tr("settings.auto")] + [f"{p.name} — {p.info}" for p in printers]
        self._combo_printer.set_model(Gtk.StringList.new(p_labels))
        pref_p = str(self._config.get("printer_name", ""))
        p_idx = 0
        for idx, p in enumerate(printers, start=1):
            if p.name == pref_p:
                p_idx = idx
                break
        self._combo_printer.set_selected(p_idx)

        s_labels = [tr("settings.auto")] + [s.label for s in scanners]
        self._combo_scanner.set_model(Gtk.StringList.new(s_labels))
        pref_s = str(self._config.get("scanner_device", ""))
        s_idx = 0
        for idx, s in enumerate(scanners, start=1):
            if s.device == pref_s:
                s_idx = idx
                break
        self._combo_scanner.set_selected(s_idx)

        if detected_ip and not self._entry_ip.get_text().strip():
            self._entry_ip.set_title(tr("settings.fixed_ip_detected", ip=detected_ip))

    def _on_pick_folder(self, _btn: Gtk.Button) -> None:
        dialog = Gtk.FileDialog(title=tr("settings.folder_dialog_title"))
        cur = Path(self._save_dir_row.get_subtitle() or str(Path.home()))
        if cur.is_dir():
            dialog.set_initial_folder(Gio.File.new_for_path(str(cur)))
        root = self.get_root()
        dialog.select_folder(root if isinstance(root, Gtk.Window) else None, None, self._on_folder_picked)

    def _on_folder_picked(self, dialog: Gtk.FileDialog, result: Gio.AsyncResult) -> None:
        try:
            folder = dialog.select_folder_finish(result)
        except GLib.Error:
            return
        if folder and folder.get_path():
            self._save_dir_row.set_subtitle(folder.get_path())

    def _handle_save(self, _btn: Gtk.Button) -> None:
        p_sel = self._combo_printer.get_selected()
        printer_name = self._printers[p_sel - 1].name if 0 < p_sel <= len(self._printers) else ""

        s_sel = self._combo_scanner.get_selected()
        scanner_dev = self._scanners[s_sel - 1].device if 0 < s_sel <= len(self._scanners) else ""

        lang_sel = self._combo_lang.get_selected()
        lang_code = self._lang_codes[lang_sel] if 0 <= lang_sel < len(self._lang_codes) else "auto"

        self._config["language"] = lang_code
        self._config["printer_name"] = printer_name
        self._config["printer_ip"] = self._entry_ip.get_text().strip()
        self._config["scanner_device"] = scanner_dev
        self._config["auto_refresh_seconds"] = REFRESH_KEYS[self._combo_refresh.get_selected()][1]
        self._config["enable_notifications"] = bool(self._switch_notif.get_active())
        self._config["default_save_dir"] = self._save_dir_row.get_subtitle() or str(Path.home() / "Documents")

        self._on_save(dict(self._config))
