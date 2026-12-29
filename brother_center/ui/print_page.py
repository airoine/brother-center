"""Print tab: 2-column workspace (dropzone & queue left, compact settings right) with fixed bottom action bar."""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Callable, Optional

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("GdkPixbuf", "2.0")
from gi.repository import Adw, Gdk, GdkPixbuf, Gio, GLib, Gtk, Pango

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

MEDIA_SHORT = ["A4", "A5", "A6", "Letter", "DL", "C5"]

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
    ("print.sides_short_one", "one-sided", "print.sides_one"),
    ("print.sides_short_long", "two-sided-long-edge", "print.sides_long"),
    ("print.sides_short_short", "two-sided-short-edge", "print.sides_short"),
]

COLOR_KEYS = [
    ("print.color_short_color", "color", "print.color_color"),
    ("print.color_short_mono", "monochrome", "print.color_mono"),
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

IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif"}


class _SegmentedButtons(Gtk.Box):
    """Linked toggle buttons for fast 1-click option switching inside an Adw.ActionRow."""

    def __init__(
        self,
        items: list[tuple[str, str]],
        on_changed: Optional[Callable[[int], None]] = None,
    ) -> None:
        super().__init__(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        self.add_css_class("linked")
        self.add_css_class("segmented-group")
        self.set_valign(Gtk.Align.CENTER)

        self._buttons: list[Gtk.ToggleButton] = []
        self._on_changed = on_changed
        self._updating = False

        first: Optional[Gtk.ToggleButton] = None
        for idx, (label, tooltip) in enumerate(items):
            btn = Gtk.ToggleButton(label=label)
            if tooltip:
                btn.set_tooltip_text(tooltip)
            if first is None:
                first = btn
                btn.set_active(True)
            else:
                btn.set_group(first)
            btn.connect("toggled", self._handle_toggled, idx)
            self._buttons.append(btn)
            self.append(btn)

    def _handle_toggled(self, btn: Gtk.ToggleButton, idx: int) -> None:
        if self._updating or not btn.get_active():
            return
        if self._on_changed:
            self._on_changed(idx)

    def get_selected(self) -> int:
        for idx, btn in enumerate(self._buttons):
            if btn.get_active():
                return idx
        return 0

    def set_selected(self, idx: int) -> None:
        if not (0 <= idx < len(self._buttons)):
            return
        self._updating = True
        try:
            self._buttons[idx].set_active(True)
        finally:
            self._updating = False


class PrintPage(Gtk.Box):
    """2-column file printing workspace with fixed bottom Print footer."""

    def __init__(
        self,
        get_printer_name: Callable[[], str],
        on_toast: Callable[[str], None],
        on_printed: Callable[[], None],
        on_error: Optional[Callable[[str], None]] = None,
    ) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        self._get_printer_name = get_printer_name
        self._on_toast = on_toast
        self._on_error = on_error or on_toast
        self._on_printed = on_printed
        self._files: list[Path] = []
        self._file_rows: list[Gtk.Widget] = []
        self._tray_values: list[str] = ["auto"]

        # --- Main 2-column body ---
        body = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        body.set_vexpand(True)
        body.set_hexpand(True)

        # === LEFT COLUMN: Dropzone & file queue ===
        left = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        left.set_hexpand(True)
        left.set_vexpand(True)
        left.set_margin_top(14)
        left.set_margin_bottom(14)
        left.set_margin_start(16)
        left.set_margin_end(16)

        files_header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        lbl = Gtk.Label(label=tr("print.docs_title"), xalign=0)
        lbl.add_css_class("title-4")

        self._count_lbl = Gtk.Label(label="")
        self._count_lbl.add_css_class("dim-label")
        self._count_lbl.add_css_class("caption")
        self._count_lbl.set_hexpand(True)
        self._count_lbl.set_xalign(0)
        self._count_lbl.set_margin_start(4)

        self._btn_clear = Gtk.Button(label=tr("print.btn_clear"))
        self._btn_clear.set_sensitive(False)
        self._btn_clear.connect("clicked", self._on_clear_files)

        btn_add = Gtk.Button()
        add_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        add_box.append(Gtk.Image.new_from_icon_name("list-add-symbolic"))
        add_box.append(Gtk.Label(label=tr("print.btn_add_files")))
        btn_add.set_child(add_box)
        btn_add.connect("clicked", self._on_pick_files)

        files_header.append(lbl)
        files_header.append(self._count_lbl)
        files_header.append(self._btn_clear)
        files_header.append(btn_add)
        left.append(files_header)

        # Stack: empty dropzone vs scrollable file list
        self._files_stack = Gtk.Stack()
        self._files_stack.set_vexpand(True)
        self._files_stack.set_hexpand(True)

        dropzone = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        dropzone.set_valign(Gtk.Align.CENTER)
        dropzone.set_halign(Gtk.Align.FILL)
        dropzone.set_vexpand(True)
        dropzone.add_css_class("dropzone-card")

        dz_inner = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        dz_inner.set_valign(Gtk.Align.CENTER)
        dz_inner.set_halign(Gtk.Align.CENTER)
        dz_inner.set_vexpand(True)

        dz_ico = Gtk.Image.new_from_icon_name("document-open-symbolic")
        dz_ico.set_pixel_size(48)
        dz_ico.add_css_class("dim-label")

        dz_title = Gtk.Label(label=tr("print.drop_title"))
        dz_title.add_css_class("title-3")
        dz_title.set_wrap(True)
        dz_title.set_justify(Gtk.Justification.CENTER)

        dz_sub = Gtk.Label(label=tr("print.drop_subtitle"))
        dz_sub.add_css_class("dim-label")
        dz_sub.set_wrap(True)
        dz_sub.set_justify(Gtk.Justification.CENTER)

        dz_btn = Gtk.Button(label=tr("print.btn_add_files"))
        dz_btn.add_css_class("pill")
        dz_btn.set_halign(Gtk.Align.CENTER)
        dz_btn.set_margin_top(6)
        dz_btn.connect("clicked", self._on_pick_files)

        dz_inner.append(dz_ico)
        dz_inner.append(dz_title)
        dz_inner.append(dz_sub)
        dz_inner.append(dz_btn)
        dropzone.append(dz_inner)
        self._files_stack.add_named(dropzone, "empty")

        list_scroll = Gtk.ScrolledWindow()
        list_scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        list_scroll.set_vexpand(True)
        self._files_group = Adw.PreferencesGroup()
        list_scroll.set_child(self._files_group)
        self._files_stack.add_named(list_scroll, "list")

        left.append(self._files_stack)

        # Drag-and-drop works on the entire left pane whether empty or populated
        drop = Gtk.DropTarget.new(Gdk.FileList, Gdk.DragAction.COPY)
        drop.connect("drop", self._on_drop_files)
        left.add_controller(drop)

        body.append(left)
        body.append(Gtk.Separator(orientation=Gtk.Orientation.VERTICAL))

        # === RIGHT COLUMN: Essential settings + collapsible Advanced options ===
        right_scroll = Gtk.ScrolledWindow()
        right_scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        right_scroll.set_size_request(410, -1)
        right_scroll.set_hexpand(False)
        right_scroll.set_vexpand(True)

        right = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
        right.set_margin_top(14)
        right.set_margin_bottom(14)
        right.set_margin_start(16)
        right.set_margin_end(16)
        right_scroll.set_child(right)

        # Essential settings (all visible without scrolling)
        ess_group = Adw.PreferencesGroup(title=tr("print.essentials_title"))

        self._spin_copies = Adw.SpinRow.new_with_range(1, 99, 1)
        self._spin_copies.set_title(tr("print.copies"))
        self._spin_copies.set_value(1)
        self._spin_copies.connect("notify::value", lambda *_: self._update_summary())
        ess_group.add(self._spin_copies)

        self._entry_pages = Adw.EntryRow(title=tr("print.page_ranges"))
        ess_group.add(self._entry_pages)

        self._row_color = Adw.ActionRow(title=tr("print.color_mode"))
        self._seg_color = _SegmentedButtons(
            [(tr(short_k), tr(tip_k)) for short_k, _val, tip_k in COLOR_KEYS],
            on_changed=lambda _i: self._update_summary(),
        )
        self._row_color.add_suffix(self._seg_color)
        ess_group.add(self._row_color)

        self._row_sides = Adw.ActionRow(title=tr("print.sides"))
        self._seg_sides = _SegmentedButtons(
            [(tr(short_k), tr(tip_k)) for short_k, _val, tip_k in SIDES_KEYS],
            on_changed=lambda _i: self._update_summary(),
        )
        self._row_sides.add_suffix(self._seg_sides)
        ess_group.add(self._row_sides)

        self._combo_media = self._make_combo(tr("print.media"), MEDIA_KEYS)
        self._combo_media.connect("notify::selected", lambda *_: self._update_summary())
        ess_group.add(self._combo_media)

        right.append(ess_group)

        # Advanced options (collapsed by default with live summary subtitle)
        adv_group = Adw.PreferencesGroup()
        self._adv_expander = Adw.ExpanderRow()
        self._adv_expander.set_use_markup(False)
        self._adv_expander.set_title(tr("print.advanced_title"))
        self._adv_expander.set_expanded(False)

        self._combo_media_type = self._make_combo(tr("print.media_type"), MEDIA_TYPE_KEYS)
        self._combo_media_type.connect("notify::selected", lambda *_: self._update_summary())
        self._adv_expander.add_row(self._combo_media_type)

        self._combo_tray = Adw.ComboRow(title=tr("print.media_source"))
        self._combo_tray.set_model(Gtk.StringList.new([tr("print.tray_auto")]))
        self._combo_tray.set_visible(False)
        self._combo_tray.connect("notify::selected", lambda *_: self._update_summary())
        self._adv_expander.add_row(self._combo_tray)

        self._combo_nup = self._make_combo(tr("print.number_up"), NUP_KEYS)
        self._combo_nup.connect("notify::selected", lambda *_: self._update_summary())
        self._adv_expander.add_row(self._combo_nup)

        self._combo_scaling = self._make_combo(tr("print.scaling"), SCALING_KEYS)
        self._combo_scaling.connect("notify::selected", lambda *_: self._update_summary())
        self._adv_expander.add_row(self._combo_scaling)

        self._combo_orientation = self._make_combo(tr("print.orientation"), ORIENTATION_KEYS)
        self._combo_orientation.connect("notify::selected", lambda *_: self._update_summary())
        self._adv_expander.add_row(self._combo_orientation)

        adv_group.add(self._adv_expander)
        right.append(adv_group)

        body.append(right_scroll)
        self.append(body)

        # --- Fixed bottom action bar (always visible, never scrolled off-screen) ---
        self.append(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL))

        footer = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        footer.add_css_class("action-footer")

        self._footer_summary_lbl = Gtk.Label(label="", xalign=0)
        self._footer_summary_lbl.add_css_class("dim-label")
        self._footer_summary_lbl.set_hexpand(True)
        self._footer_summary_lbl.set_ellipsize(Pango.EllipsizeMode.END)

        self._spinner = Gtk.Spinner()
        self._spinner.set_visible(False)

        self._btn_print = Gtk.Button()
        self._btn_print.add_css_class("suggested-action")
        self._btn_print.add_css_class("pill")
        self._btn_print.set_sensitive(False)
        btn_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        btn_box.set_margin_start(14)
        btn_box.set_margin_end(14)
        btn_box.set_margin_top(4)
        btn_box.set_margin_bottom(4)
        btn_box.append(Gtk.Image.new_from_icon_name("document-print-symbolic"))
        btn_box.append(Gtk.Label(label=tr("print.btn_print")))
        self._btn_print.set_child(btn_box)
        self._btn_print.connect("clicked", self._on_launch_print)

        footer.append(self._footer_summary_lbl)
        footer.append(self._spinner)
        footer.append(self._btn_print)
        self.append(footer)

        self._rebuild_file_list()
        self._update_summary()

    def set_capabilities(self, caps: PrinterCapabilities) -> None:
        """Adapt print controls to the printer's real capabilities."""
        if not caps.color_supported:
            self._seg_color.set_selected(1)
            self._seg_color.set_sensitive(False)
            self._row_color.set_subtitle(tr("print.mono_subtitle"))
        else:
            self._seg_color.set_sensitive(True)
            self._row_color.set_subtitle("")

        if not caps.duplex_supported:
            self._seg_sides.set_selected(0)
            self._seg_sides.set_sensitive(False)
            self._row_sides.set_subtitle(tr("print.no_duplex_subtitle"))
        else:
            self._seg_sides.set_sensitive(True)
            self._row_sides.set_subtitle("")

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

        self._update_summary()

    def refresh_printer_label(self) -> None:
        self._update_summary()

    @staticmethod
    def _make_combo(title: str, choices: list[tuple[str, object]]) -> Adw.ComboRow:
        row = Adw.ComboRow(title=title)
        model = Gtk.StringList.new([tr(k) for k, _ in choices])
        row.set_model(model)
        row.set_selected(0)
        return row

    def _update_summary(self) -> None:
        # Advanced expander subtitle
        mtype_label = tr(MEDIA_TYPE_KEYS[self._combo_media_type.get_selected()][0])
        nup_label = tr(NUP_KEYS[self._combo_nup.get_selected()][0])
        orient_label = tr(ORIENTATION_KEYS[self._combo_orientation.get_selected()][0])
        self._adv_expander.set_subtitle(f"{mtype_label} • {nup_label} • {orient_label}")

        # Fixed footer summary
        parts: list[str] = []
        pname = self._get_printer_name()
        if pname:
            parts.append(tr("print.footer_printer", printer=pname))
        if self._files:
            parts.append(tr("print.files_count", count=len(self._files)))
        copies = int(self._spin_copies.get_value())
        parts.append(tr("print.summary_copies", count=copies))
        parts.append(tr(COLOR_KEYS[self._seg_color.get_selected()][0]))
        parts.append(tr(SIDES_KEYS[self._seg_sides.get_selected()][0]))
        m_idx = self._combo_media.get_selected()
        if 0 <= m_idx < len(MEDIA_SHORT):
            parts.append(MEDIA_SHORT[m_idx])
        self._footer_summary_lbl.set_text(" • ".join(parts))

    def add_files(self, paths: list[Path]) -> None:
        added = 0
        for p in paths:
            if p.is_file() and p not in self._files:
                self._files.append(p)
                added += 1
        if added:
            self._rebuild_file_list()

    def _make_file_prefix(self, path: Path) -> Gtk.Widget:
        if path.suffix.lower() in IMAGE_EXTS:
            try:
                pb = GdkPixbuf.Pixbuf.new_from_file_at_scale(str(path), 36, 36, True)
                pic = Gtk.Picture.new_for_pixbuf(pb)
                pic.set_size_request(36, 36)
                pic.set_can_shrink(True)
                pic.set_content_fit(Gtk.ContentFit.CONTAIN)
                return pic
            except Exception:
                pass
        icon_name = "application-pdf-symbolic" if path.suffix.lower() == ".pdf" else "x-office-document-symbolic"
        img = Gtk.Image.new_from_icon_name(icon_name)
        img.set_pixel_size(24)
        return img

    def _rebuild_file_list(self) -> None:
        for row in self._file_rows:
            self._files_group.remove(row)
        self._file_rows.clear()

        has_files = bool(self._files)
        if not has_files:
            self._files_stack.set_visible_child_name("empty")
            self._count_lbl.set_text("")
        else:
            self._files_stack.set_visible_child_name("list")
            self._count_lbl.set_text(tr("print.files_count", count=len(self._files)))
            for p in self._files:
                size_kb = max(1, p.stat().st_size // 1024)
                row = Adw.ActionRow()
                row.set_use_markup(False)
                row.set_title(p.name)
                row.set_subtitle(f"{p.parent} • {size_kb} {tr('unit.kb')}")
                row.add_prefix(self._make_file_prefix(p))
                rm_btn = Gtk.Button(icon_name="user-trash-symbolic", tooltip_text=tr("print.remove_file_tooltip"))
                rm_btn.set_valign(Gtk.Align.CENTER)
                rm_btn.add_css_class("flat")
                rm_btn.connect("clicked", self._on_remove_file, p)
                row.add_suffix(rm_btn)
                self._files_group.add(row)
                self._file_rows.append(row)

        self._btn_clear.set_sensitive(has_files)
        self._btn_print.set_sensitive(has_files)
        self._update_summary()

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
            color_mode=COLOR_KEYS[self._seg_color.get_selected()][1],
            sides=SIDES_KEYS[self._seg_sides.get_selected()][1],
            media=MEDIA_KEYS[self._combo_media.get_selected()][1],
            media_type=MEDIA_TYPE_KEYS[self._combo_media_type.get_selected()][1],
            media_source=tray_val,
            number_up=int(NUP_KEYS[self._combo_nup.get_selected()][1]),
            scaling=SCALING_KEYS[self._combo_scaling.get_selected()][1],
            orientation=ORIENTATION_KEYS[self._combo_orientation.get_selected()][1],
        )

    def trigger_print(self) -> None:
        if self._files and self._btn_print.get_sensitive():
            self._on_launch_print(self._btn_print)

    def _on_launch_print(self, _btn: Gtk.Button) -> None:
        printer_name = self._get_printer_name()
        if not printer_name:
            self._on_error(tr("print.toast_no_printer"))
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
                    self._on_error(tr("print.toast_error", error=" ; ".join(errors)))

            GLib.idle_add(done)

        threading.Thread(target=worker, daemon=True).start()
