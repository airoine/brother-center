"""Onglet Paramètres : imprimante, IP réseau, scanner, dossier par défaut et diagnostics."""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any, Callable

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gio, GLib, Gtk

from brother_center.discovery import DiscoveredPrinter, DiscoveredScanner


REFRESH_CHOICES = [
    ("Toutes les 30 secondes", 30),
    ("Toutes les minutes", 60),
    ("Toutes les 5 minutes", 300),
    ("Manuel uniquement", 0),
]


class SettingsPage(Gtk.ScrolledWindow):
    """Configuration persistante et diagnostic système."""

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

        # --- Périphériques ---
        dev_group = Adw.PreferencesGroup(
            title="Connexion à votre imprimante Brother",
            description="Laissez sur « Automatique » pour détecter l'imprimante sur le réseau local, ou forcez une adresse IP fixe.",
        )

        self._combo_printer = Adw.ComboRow(title="Imprimante CUPS")
        self._combo_printer.set_model(Gtk.StringList.new(["Automatique"]))
        dev_group.add(self._combo_printer)

        self._entry_ip = Adw.EntryRow(title="Adresse IP fixe (vide = auto-détection)")
        self._entry_ip.set_text(str(self._config.get("printer_ip", "")))
        dev_group.add(self._entry_ip)

        self._combo_scanner = Adw.ComboRow(title="Scanner par défaut")
        self._combo_scanner.set_model(Gtk.StringList.new(["Automatique"]))
        dev_group.add(self._combo_scanner)

        root.append(dev_group)

        # --- Préférences générales ---
        pref_group = Adw.PreferencesGroup(title="Préférences")

        self._combo_refresh = Adw.ComboRow(title="Actualisation automatique des toners")
        self._combo_refresh.set_model(Gtk.StringList.new([r[0] for r in REFRESH_CHOICES]))
        cur_refresh = int(self._config.get("auto_refresh_seconds", 60))
        sel_idx = 1
        for i, (_, sec) in enumerate(REFRESH_CHOICES):
            if sec == cur_refresh:
                sel_idx = i
                break
        self._combo_refresh.set_selected(sel_idx)
        pref_group.add(self._combo_refresh)

        self._save_dir_row = Adw.ActionRow(
            title="Dossier d'enregistrement des scans",
            subtitle=str(self._config.get("default_save_dir", str(Path.home() / "Documents"))),
        )
        btn_dir = Gtk.Button(label="Choisir")
        btn_dir.set_valign(Gtk.Align.CENTER)
        btn_dir.connect("clicked", self._on_pick_folder)
        self._save_dir_row.add_suffix(btn_dir)
        pref_group.add(self._save_dir_row)

        root.append(pref_group)

        # Boutons Enregistrer / Redétecter
        btn_bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        btn_bar.set_halign(Gtk.Align.END)

        btn_redetect = Gtk.Button(label="Relancer la détection réseau")
        btn_redetect.connect("clicked", lambda _b: self._on_rediscover())

        btn_save = Gtk.Button(label="Enregistrer les paramètres")
        btn_save.add_css_class("suggested-action")
        btn_save.connect("clicked", self._handle_save)

        btn_bar.append(btn_redetect)
        btn_bar.append(btn_save)
        root.append(btn_bar)

        # --- Diagnostics système ---
        diag_group = Adw.PreferencesGroup(
            title="Diagnostics Ubuntu",
            description="Outils système utilisés par Brother Center.",
        )
        checks = [
            ("CUPS (impression)", shutil.which("lpstat") is not None),
            ("IPP Tool (niveaux de toner temps réel)", shutil.which("ipptool") is not None),
            ("SANE (numérisation scanimage)", shutil.which("scanimage") is not None),
            ("AirScan / eSCL (sans pilote)", shutil.which("airscan-discover") is not None),
            ("Pilote Brother (brscan4 / brscan5)", any(shutil.which(t) for t in ("brsaneconfig5", "brsaneconfig4", "brsaneconfig3"))),
        ]
        for label, ok in checks:
            row = Adw.ActionRow(
                title=label,
                subtitle="Disponible" if ok else "Non installé",
            )
            icon_name = "emblem-ok-symbolic" if ok else "dialog-warning-symbolic"
            ico = Gtk.Image.new_from_icon_name(icon_name)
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

        p_labels = ["Automatique"] + [f"{p.name} — {p.info}" for p in printers]
        self._combo_printer.set_model(Gtk.StringList.new(p_labels))
        pref_p = str(self._config.get("printer_name", ""))
        p_idx = 0
        for idx, p in enumerate(printers, start=1):
            if p.name == pref_p:
                p_idx = idx
                break
        self._combo_printer.set_selected(p_idx)

        s_labels = ["Automatique"] + [s.label for s in scanners]
        self._combo_scanner.set_model(Gtk.StringList.new(s_labels))
        pref_s = str(self._config.get("scanner_device", ""))
        s_idx = 0
        for idx, s in enumerate(scanners, start=1):
            if s.device == pref_s:
                s_idx = idx
                break
        self._combo_scanner.set_selected(s_idx)

        if detected_ip and not self._entry_ip.get_text().strip():
            self._entry_ip.set_title(f"Adresse IP fixe (détectée : {detected_ip})")

    def _on_pick_folder(self, _btn: Gtk.Button) -> None:
        dialog = Gtk.FileDialog(title="Choisir le dossier par défaut pour les scans")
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
        printer_name = self._printers[p_sel - 1].name if p_sel > 0 and p_sel <= len(self._printers) else ""

        s_sel = self._combo_scanner.get_selected()
        scanner_dev = self._scanners[s_sel - 1].device if s_sel > 0 and s_sel <= len(self._scanners) else ""

        self._config["printer_name"] = printer_name
        self._config["printer_ip"] = self._entry_ip.get_text().strip()
        self._config["scanner_device"] = scanner_dev
        self._config["auto_refresh_seconds"] = REFRESH_CHOICES[self._combo_refresh.get_selected()][1]
        self._config["default_save_dir"] = self._save_dir_row.get_subtitle() or str(Path.home() / "Documents")

        self._on_save(dict(self._config))
