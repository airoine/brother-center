"""Print tab: file picker / drag-and-drop and dynamic Brother printing options."""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Callable

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gio, GLib, Gtk

from brother_center.i18n import tr
from brother_center.printer import PrintOptions, PrinterCapabilities, print_file


MEDIA_KEYS = [
    ("print.media_a4", "iso_a4_210x297mm"),
    ("print.media_a5", "iso_a5_148x210mm"),
    ("print.media_a6", "iso_a6_105x148mm"),
    ("print.media_letter", "na_letter_8.5x11in"),
    ("print.media_dl", "iso_dl_110x220mm"),
    ("print.media_c5", "iso_c5_162x229mm"),
]

MEDIA_TYPE_KEYS = [
    ("print.type_plain", "Stationery"),
    ("print.type_light", "StationeryLightweight"),
    ("print.type_heavy", "StationeryHeavyweight"),
    ("print.type_recycled", "Com.brotherRecycled"),
    ("print.type_glossy", "PhotographicGlossy"),
    ("print.type_labels", "Labels"),
    ("print.type_envelope", "Envelope"),
]

SIDES_KEYS = [
    ("print.sides_one", "one-sided"),
    ("print.sides_long", "two-sided-long-edge"),
    ("print.sides_short", "two-sided-short-edge"),
]

COLOR_KEYS = [
    ("print.color_color", "color"),
    ("print.color_mono", "monochrome"),
]

SCALING_KEYS = [
    ("print.scale_auto", "auto"),
    ("print.scale_fit", "fit"),
    ("print.scale_fill", "fill"),
    ("print.scale_none", "none"),
]

ORIENTATION_KEYS = [
    ("print.orient_portrait", "portrait"),
    ("print.orient_landscape", "landscape"),
]

NUP_KEYS = [
    ("print.nup_1", 1),
    ("print.nup_2", 2),
    ("print.nup_4", 4),
]

TRAY_LABELS = {
    "auto": "print.tray_auto",
    "main": "print.tray_main",
    "manual": "print.tray_manual",
}


class PrintPage(Gtk.ScrolledWindow):
    """Complete file printing interface."""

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
        self._tray_values: list[str] = ["auto"]

        clamp = Adw.Clamp(maximum_size=820, tightening_threshold=600)
        clamp.set_margin_top(20)
        clamp.set_margin_bottom(28)
        clamp.set_margin_start(16)
        clamp.set_margin_end(16)

        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=20)
        clamp.set_child(root)
        self.set_child(clamp)

        # --- File list + drag-and-drop ---
        files_header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        lbl = Gtk.Label(label=tr("print.docs_title"), xalign=0)
        lbl.add_css_class("title-4")
        lbl.set_hexpand(True)

        btn_add = Gtk.Button(label=tr("print.btn_add_files"))
        btn_add.add_css_class("suggested-action")
        btn_add.connect("clicked", self._on_pick_files)

        self._btn_clear = Gtk.Button(label=tr("print.btn_clear"))
        self._btn_clear.set_sensitive(False)
        self._btn_clear.connect("clicked", self._on_clear_files)

        files_header.append(lbl)
        files_header.append(self._btn_clear)
        files_header.append(btn_add)
        root.append(files_header)

        self._files_group = Adw.PreferencesGroup(description=tr("print.docs_desc"))
        root.append(self._files_group)

        drop = Gtk.DropTarget.new(Gdk.FileList, Gdk.DragAction.COPY)
        drop.connect("drop", self._on_drop_files)
        root.add_controller(drop)

        # --- Print options ---
        opts_group = Adw.PreferencesGroup(title=tr("print.options_title"))

        self._spin_copies = Adw.SpinRow.new_with_range(1, 99, 1)
        self._spin_copies.set_title(tr("print.copies"))
        self._spin_copies.set_value(1)
        opts_group.add(self._spin_copies)

        self._entry_pages = Adw.EntryRow(title=tr("print.page_ranges"))
        opts_group.add(self._entry_pages)

        self._combo_color = self._make_combo(tr("print.color_mode"), COLOR_KEYS)
        opts_group.add(self._combo_color)

        self._combo_sides = self._make_combo(tr("print.sides"), SIDES_KEYS)
        opts_group.add(self._combo_sides)

        self._combo_media = self._make_combo(tr("print.media"), MEDIA_KEYS)
        opts_group.add(self._combo_media)

        self._combo_media_type = self._make_combo(tr("print.media_type"), MEDIA_TYPE_KEYS)
        opts_group.add(self._combo_media_type)

        # Paper tray selector — shown dynamically only if the printer reports >1 tray
        self._combo_tray = Adw.ComboRow(title=tr("print.media_source"))
        self._combo_tray.set_model(Gtk.StringList.new([tr("print.tray_auto")]))
        self._combo_tray.set_visible(False)
        opts_group.add(self._combo_tray)

        self._combo_nup = self._make_combo(tr("print.number_up"), NUP_KEYS)
        opts_group.add(self._combo_nup)

        self._combo_scaling = self._make_combo(tr("print.scaling"), SCALING_KEYS)
        opts_group.add(self._combo_scaling)

        self._combo_orientation = self._make_combo(tr("print.orientation"), ORIENTATION_KEYS)
        opts_group.add(self._combo_orientation)

        root.append(opts_group)

        # --- Main Print button ---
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
        btn_box.append(Gtk.Label(label=tr("print.btn_print")))
        self._btn_print.set_child(btn_box)
        self._btn_print.connect("clicked", self._on_launch_print)

        footer.append(self._spinner)
        footer.append(self._btn_print)
        root.append(footer)

        self._rebuild_file_list()

    def set_capabilities(self, caps: PrinterCapabilities) -> None:
        """Adapt print controls to the printer's real capabilities."""
        if not caps.color_supported:
            self._combo_color.set_selected(1)
            self._combo_color.set_sensitive(False)
            self._combo_color.set_subtitle(tr("print.mono_subtitle"))
        else:
            self._combo_color.set_sensitive(True)
            self._combo_color.set_subtitle("")

        if not caps.duplex_supported:
            self._combo_sides.set_selected(0)
            self._combo_sides.set_sensitive(False)
            self._combo_sides.set_subtitle(tr("print.no_duplex_subtitle"))
        else:
            self._combo_sides.set_sensitive(True)
            self._combo_sides.set_subtitle("")

        # Dynamic paper tray selector (hidden if printer only has 1 tray or reports none)
        sources = [s for s in caps.media_sources_supported if s]
        non_auto = [s for s in sources if s.lower() != "auto"]
        if len(non_auto) >= 2:
            ordered = ["auto"] + non_auto
            self._tray_values = ordered
            labels = [tr(TRAY_LABELS[s.lower()]) if s.lower() in TRAY_LABELS else s.replace("-", " ").title() for s in ordered]
            self._combo_tray.set_model(Gtk.StringList.new(labels))
            self._combo_tray.set_selected(0)
            self._combo_tray.set_visible(True)
        else:
            self._tray_values = ["auto"]
            self._combo_tray.set_visible(False)

    @staticmethod
    def _make_combo(title: str, choices: list[tuple[str, str]]) -> Adw.ComboRow:
        row = Adw.ComboRow(title=title)
        model = Gtk.StringList.new([tr(k) for k, _ in choices])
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
                title=tr("print.no_file_title"),
                subtitle=tr("print.no_file_subtitle"),
            )
            empty.add_prefix(Gtk.Image.new_from_icon_name("document-open-symbolic"))
            self._files_group.add(empty)
            self._file_rows.append(empty)
        else:
            for p in self._files:
                size_kb = max(1, p.stat().st_size // 1024)
                row = Adw.ActionRow(title=p.name, subtitle=f"{p.parent} • {size_kb} {tr('unit.kb')}")
                row.add_prefix(Gtk.Image.new_from_icon_name("x-office-document-symbolic"))
                rm_btn = Gtk.Button(icon_name="user-trash-symbolic", tooltip_text=tr("print.remove_file_tooltip"))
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
        dialog = Gtk.FileDialog(title=tr("print.dialog_title"))
        filters = Gio.ListStore.new(Gtk.FileFilter)

        f_supported = Gtk.FileFilter()
        f_supported.set_name(tr("print.filter_supported"))
        for pat in ("*.pdf", "*.PDF", "*.png", "*.PNG", "*.jpg", "*.jpeg", "*.JPG", "*.JPEG", "*.txt"):
            f_supported.add_pattern(pat)
        filters.append(f_supported)

        f_all = Gtk.FileFilter()
        f_all.set_name(tr("print.filter_all"))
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
        tray_idx = self._combo_tray.get_selected()
        tray_val = self._tray_values[tray_idx] if 0 <= tray_idx < len(self._tray_values) else "auto"
        return PrintOptions(
            copies=int(self._spin_copies.get_value()),
            page_ranges=self._entry_pages.get_text().strip(),
            color_mode=COLOR_KEYS[self._combo_color.get_selected()][1],
            sides=SIDES_KEYS[self._combo_sides.get_selected()][1],
            media=MEDIA_KEYS[self._combo_media.get_selected()][1],
            media_type=MEDIA_TYPE_KEYS[self._combo_media_type.get_selected()][1],
            media_source=tray_val,
            number_up=int(NUP_KEYS[self._combo_nup.get_selected()][1]),
            scaling=SCALING_KEYS[self._combo_scaling.get_selected()][1],
            orientation=ORIENTATION_KEYS[self._combo_orientation.get_selected()][1],
        )

    def _on_launch_print(self, _btn: Gtk.Button) -> None:
        printer_name = self._get_printer_name()
        if not printer_name:
            self._on_toast(tr("print.toast_no_printer"))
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
                    errors.append(f"{p.name}: {exc}")

            def done() -> None:
                self._spinner.stop()
                self._spinner.set_visible(False)
                self._btn_print.set_sensitive(bool(self._files))
                if sent_ids and not errors:
                    self._on_toast(
                        tr(
                            "print.toast_sent",
                            count=len(sent_ids),
                            printer=printer_name,
                            jobs=", ".join(f"#{i}" for i in sent_ids),
                        )
                    )
                    self._on_printed()
                elif errors:
                    self._on_toast(tr("print.toast_error", error=" ; ".join(errors)))

            GLib.idle_add(done)

        threading.Thread(target=worker, daemon=True).start()
