"""Onglet Imprimer : sélection / glisser-déposer de fichiers et options d'impression Brother."""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Callable

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gio, GLib, Gtk

from brother_center.printer import PrintOptions, PrinterCapabilities, print_file


MEDIA_CHOICES = [
    ("A4 (210 × 297 mm)", "iso_a4_210x297mm"),
    ("A5 (148 × 210 mm)", "iso_a5_148x210mm"),
    ("A6 (105 × 148 mm)", "iso_a6_105x148mm"),
    ("Letter (216 × 279 mm)", "na_letter_8.5x11in"),
    ("Enveloppe DL", "iso_dl_110x220mm"),
    ("Enveloppe C5", "iso_c5_162x229mm"),
]

MEDIA_TYPE_CHOICES = [
    ("Papier ordinaire", "Stationery"),
    ("Papier fin", "StationeryLightweight"),
    ("Papier épais", "StationeryHeavyweight"),
    ("Papier recyclé", "Com.brotherRecycled"),
    ("Papier photo brillant", "PhotographicGlossy"),
    ("Étiquettes", "Labels"),
    ("Enveloppe", "Envelope"),
]

SIDES_CHOICES = [
    ("Recto uniquement", "one-sided"),
    ("Recto-verso (bord long — livre)", "two-sided-long-edge"),
    ("Recto-verso (bord court — bloc-notes)", "two-sided-short-edge"),
]

COLOR_CHOICES = [
    ("Couleur", "color"),
    ("Niveaux de gris (Noir & Blanc)", "monochrome"),
]

SCALING_CHOICES = [
    ("Automatique", "auto"),
    ("Ajuster à la page", "fit"),
    ("Remplir la page", "fill"),
    ("Taille réelle (100 %)", "none"),
]

ORIENTATION_CHOICES = [
    ("Portrait", "portrait"),
    ("Paysage", "landscape"),
]


class PrintPage(Gtk.ScrolledWindow):
    """Interface complète d'envoi de fichiers à l'imprimante."""

    def __init__(
        self,
        get_printer_name: Callable[[], str],
        on_toast: Callable[[str], None],
        on_printed: Callable[[], None],
    ) -> None:
        super().__init__()
        self.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self._get_printer_name = get_printer_name
        self._on_toast = on_toast
        self._on_printed = on_printed
        self._files: list[Path] = []
        self._file_rows: list[Gtk.Widget] = []

        clamp = Adw.Clamp(maximum_size=820, tightening_threshold=600)
        clamp.set_margin_top(20)
        clamp.set_margin_bottom(28)
        clamp.set_margin_start(16)
        clamp.set_margin_end(16)

        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=20)
        clamp.set_child(root)
        self.set_child(clamp)

        # --- Zone de fichiers + glisser-déposer ---
        files_header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        lbl = Gtk.Label(label="Documents à imprimer", xalign=0)
        lbl.add_css_class("title-4")
        lbl.set_hexpand(True)

        btn_add = Gtk.Button(label="Ajouter des fichiers")
        btn_add.add_css_class("suggested-action")
        btn_add.connect("clicked", self._on_pick_files)

        self._btn_clear = Gtk.Button(label="Vider")
        self._btn_clear.set_sensitive(False)
        self._btn_clear.connect("clicked", self._on_clear_files)

        files_header.append(lbl)
        files_header.append(self._btn_clear)
        files_header.append(btn_add)
        root.append(files_header)

        self._files_group = Adw.PreferencesGroup(
            description="Formats pris en charge : PDF, PNG, JPEG, texte brut. Vous pouvez aussi glisser-déposer vos fichiers ici."
        )
        root.append(self._files_group)

        # Glisser-déposer sur toute la page
        drop = Gtk.DropTarget.new(Gdk.FileList, Gdk.DragAction.COPY)
        drop.connect("drop", self._on_drop_files)
        root.add_controller(drop)

        # --- Options d'impression ---
        opts_group = Adw.PreferencesGroup(title="Paramètres d'impression")

        self._spin_copies = Adw.SpinRow.new_with_range(1, 99, 1)
        self._spin_copies.set_title("Nombre de copies")
        self._spin_copies.set_value(1)
        opts_group.add(self._spin_copies)

        self._entry_pages = Adw.EntryRow(title="Pages à imprimer (ex : 1-3, 5 — vide = toutes)")
        opts_group.add(self._entry_pages)

        self._combo_color = self._make_combo("Mode couleur", COLOR_CHOICES)
        opts_group.add(self._combo_color)

        self._combo_sides = self._make_combo("Recto-verso", SIDES_CHOICES)
        opts_group.add(self._combo_sides)

        self._combo_media = self._make_combo("Format du papier", MEDIA_CHOICES)
        opts_group.add(self._combo_media)

        self._combo_media_type = self._make_combo("Type de support", MEDIA_TYPE_CHOICES)
        opts_group.add(self._combo_media_type)

        self._combo_scaling = self._make_combo("Mise à l'échelle", SCALING_CHOICES)
        opts_group.add(self._combo_scaling)

        self._combo_orientation = self._make_combo("Orientation", ORIENTATION_CHOICES)
        opts_group.add(self._combo_orientation)

        root.append(opts_group)

        # --- Bouton principal d'impression ---
        footer = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        footer.set_halign(Gtk.Align.END)

        self._spinner = Gtk.Spinner()
        self._spinner.set_visible(False)

        self._btn_print = Gtk.Button()
        self._btn_print.add_css_class("suggested-action")
        self._btn_print.add_css_class("pill")
        self._btn_print.set_sensitive(False)
        btn_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        btn_box.set_margin_start(14)
        btn_box.set_margin_end(14)
        btn_box.set_margin_top(6)
        btn_box.set_margin_bottom(6)
        btn_box.append(Gtk.Image.new_from_icon_name("document-print-symbolic"))
        btn_box.append(Gtk.Label(label="Lancer l'impression"))
        self._btn_print.set_child(btn_box)
        self._btn_print.connect("clicked", self._on_launch_print)

        footer.append(self._spinner)
        footer.append(self._btn_print)
        root.append(footer)

        self._rebuild_file_list()

    def set_capabilities(self, caps: PrinterCapabilities) -> None:
        """Adapte les options d'impression aux capacités réelles de l'imprimante."""
        if not caps.color_supported:
            self._combo_color.set_selected(1)  # Monochrome
            self._combo_color.set_sensitive(False)
            self._combo_color.set_subtitle("Imprimante monochrome")
        else:
            self._combo_color.set_sensitive(True)
            self._combo_color.set_subtitle("")

        if not caps.duplex_supported:
            self._combo_sides.set_selected(0)  # Recto uniquement
            self._combo_sides.set_sensitive(False)
            self._combo_sides.set_subtitle("Recto-verso non pris en charge par ce modèle")
        else:
            self._combo_sides.set_sensitive(True)
            self._combo_sides.set_subtitle("")

    @staticmethod
    def _make_combo(title: str, choices: list[tuple[str, str]]) -> Adw.ComboRow:
        row = Adw.ComboRow(title=title)
        model = Gtk.StringList.new([c[0] for c in choices])
        row.set_model(model)
        row.set_selected(0)
        return row

    def add_files(self, paths: list[Path]) -> None:
        added = 0
        for p in paths:
            if p.is_file() and p not in self._files:
                self._files.append(p)
                added += 1
        if added:
            self._rebuild_file_list()

    def _rebuild_file_list(self) -> None:
        for row in self._file_rows:
            self._files_group.remove(row)
        self._file_rows.clear()

        if not self._files:
            empty = Adw.ActionRow(
                title="Aucun fichier sélectionné",
                subtitle="Cliquez sur « Ajouter des fichiers » ou glissez vos documents dans cette fenêtre.",
            )
            empty.add_prefix(Gtk.Image.new_from_icon_name("document-open-symbolic"))
            self._files_group.add(empty)
            self._file_rows.append(empty)
        else:
            for p in self._files:
                size_kb = max(1, p.stat().st_size // 1024)
                row = Adw.ActionRow(title=p.name, subtitle=f"{p.parent} • {size_kb} Ko")
                row.add_prefix(Gtk.Image.new_from_icon_name("x-office-document-symbolic"))
                rm_btn = Gtk.Button(icon_name="user-trash-symbolic", tooltip_text="Retirer de la liste")
                rm_btn.set_valign(Gtk.Align.CENTER)
                rm_btn.add_css_class("flat")
                rm_btn.connect("clicked", self._on_remove_file, p)
                row.add_suffix(rm_btn)
                self._files_group.add(row)
                self._file_rows.append(row)

        has_files = bool(self._files)
        self._btn_clear.set_sensitive(has_files)
        self._btn_print.set_sensitive(has_files)

    def _on_remove_file(self, _btn: Gtk.Button, path: Path) -> None:
        if path in self._files:
            self._files.remove(path)
            self._rebuild_file_list()

    def _on_clear_files(self, _btn: Gtk.Button) -> None:
        self._files.clear()
        self._rebuild_file_list()

    def _on_drop_files(self, _target: Gtk.DropTarget, value: Gdk.FileList, _x: float, _y: float) -> bool:
        gfiles = value.get_files()
        paths = [Path(gf.get_path()) for gf in gfiles if gf.get_path()]
        self.add_files(paths)
        return True

    def _on_pick_files(self, _btn: Gtk.Button) -> None:
        dialog = Gtk.FileDialog(title="Choisir des fichiers à imprimer")
        filters = Gio.ListStore.new(Gtk.FileFilter)

        f_supported = Gtk.FileFilter()
        f_supported.set_name("Documents et images (PDF, PNG, JPG, TXT)")
        for pat in ("*.pdf", "*.PDF", "*.png", "*.PNG", "*.jpg", "*.jpeg", "*.JPG", "*.JPEG", "*.txt"):
            f_supported.add_pattern(pat)
        filters.append(f_supported)

        f_all = Gtk.FileFilter()
        f_all.set_name("Tous les fichiers")
        f_all.add_pattern("*")
        filters.append(f_all)

        dialog.set_filters(filters)
        root = self.get_root()
        dialog.open_multiple(root if isinstance(root, Gtk.Window) else None, None, self._on_files_picked)

    def _on_files_picked(self, dialog: Gtk.FileDialog, result: Gio.AsyncResult) -> None:
        try:
            gfiles = dialog.open_multiple_finish(result)
        except GLib.Error:
            return
        paths: list[Path] = []
        for idx in range(gfiles.get_n_items()):
            gf = gfiles.get_item(idx)
            if isinstance(gf, Gio.File) and gf.get_path():
                paths.append(Path(gf.get_path()))
        self.add_files(paths)

    def _collect_options(self) -> PrintOptions:
        return PrintOptions(
            copies=int(self._spin_copies.get_value()),
            page_ranges=self._entry_pages.get_text().strip(),
            color_mode=COLOR_CHOICES[self._combo_color.get_selected()][1],
            sides=SIDES_CHOICES[self._combo_sides.get_selected()][1],
            media=MEDIA_CHOICES[self._combo_media.get_selected()][1],
            media_type=MEDIA_TYPE_CHOICES[self._combo_media_type.get_selected()][1],
            scaling=SCALING_CHOICES[self._combo_scaling.get_selected()][1],
            orientation=ORIENTATION_CHOICES[self._combo_orientation.get_selected()][1],
        )

    def _on_launch_print(self, _btn: Gtk.Button) -> None:
        printer_name = self._get_printer_name()
        if not printer_name:
            self._on_toast("Aucune imprimante CUPS n'est configurée.")
            return
        if not self._files:
            return

        files_copy = list(self._files)
        opts = self._collect_options()
        self._btn_print.set_sensitive(False)
        self._spinner.set_visible(True)
        self._spinner.start()

        def worker() -> None:
            sent_ids: list[int] = []
            errors: list[str] = []
            for p in files_copy:
                try:
                    jid = print_file(printer_name, str(p), opts)
                    sent_ids.append(jid)
                except Exception as exc:
                    errors.append(f"{p.name} : {exc}")

            def done() -> None:
                self._spinner.stop()
                self._spinner.set_visible(False)
                self._btn_print.set_sensitive(bool(self._files))
                if sent_ids and not errors:
                    self._on_toast(
                        f"{len(sent_ids)} document(s) envoyé(s) à {printer_name} (travaux : {', '.join(f'#{i}' for i in sent_ids)})."
                    )
                    self._on_printed()
                elif errors:
                    self._on_toast("Erreur d'impression : " + " ; ".join(errors))

            GLib.idle_add(done)

        threading.Thread(target=worker, daemon=True).start()
