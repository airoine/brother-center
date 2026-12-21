"""Scan tab: profiles, Flatbed/ADF multi-page scanning, crop, reorder, OCR PDF export, and photocopy."""

from __future__ import annotations

import datetime
import tempfile
import threading
from pathlib import Path
from typing import Any, Callable, Optional

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("GdkPixbuf", "2.0")
from gi.repository import Adw, Gdk, GdkPixbuf, Gio, GLib, Gtk

from brother_center.discovery import DiscoveredScanner
from brother_center.i18n import get_language, tr
from brother_center.printer import PrintOptions, PrinterCapabilities, print_file
from brother_center.scanner import (
    ScanCancelledError,
    ScannedPage,
    ScanOptions,
    ScannerController,
    compose_id_card_pdf,
    crop_page_image,
    export_pages_images,
    export_pages_pdf,
    ocr_backend_available,
    rotate_page_image,
)


SOURCE_KEYS = [
    ("scan.source_flatbed", "flatbed"),
    ("scan.source_adf", "adf"),
]

MODE_KEYS = [
    ("scan.mode_color", "color"),
    ("scan.mode_gray", "gray"),
    ("scan.mode_bw", "bw"),
]

DPI_KEYS = [
    ("scan.dpi_100", 100),
    ("scan.dpi_200", 200),
    ("scan.dpi_300", 300),
    ("scan.dpi_600", 600),
]

FORMAT_VALUES = ["A4", "A5", "Letter", "Complet"]


class CropDialog(Adw.Window):
    """Interactive drag-to-crop window for a scanned page."""

    def __init__(self, parent: Gtk.Window, page: ScannedPage, on_apply: Callable[[float, float, float, float], None]) -> None:
        super().__init__(transient_for=parent, modal=True, title=tr("scan.crop_title"))
        self.set_default_size(680, 620)
        self._on_apply = on_apply
        self._pixbuf = GdkPixbuf.Pixbuf.new_from_file(str(page.path))
        self._img_rect = (0.0, 0.0, 1.0, 1.0)
        self._sel: Optional[tuple[float, float, float, float]] = None
        self._drag_start = (0.0, 0.0)

        tv = Adw.ToolbarView()
        header = Adw.HeaderBar()
        btn_cancel = Gtk.Button(label=tr("scan.crop_cancel"))
        btn_cancel.connect("clicked", lambda _b: self.close())
        header.pack_start(btn_cancel)

        self._btn_apply = Gtk.Button(label=tr("scan.crop_apply"))
        self._btn_apply.add_css_class("suggested-action")
        self._btn_apply.set_sensitive(False)
        self._btn_apply.connect("clicked", self._handle_apply)
        header.pack_end(self._btn_apply)
        tv.add_top_bar(header)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        box.set_margin_top(10)
        box.set_margin_bottom(12)
        box.set_margin_start(12)
        box.set_margin_end(12)

        hint = Gtk.Label(label=tr("scan.crop_hint"))
        hint.add_css_class("dim-label")
        box.append(hint)

        self._area = Gtk.DrawingArea()
        self._area.set_hexpand(True)
        self._area.set_vexpand(True)
        self._area.set_draw_func(self._on_draw)

        drag = Gtk.GestureDrag.new()
        drag.connect("drag-begin", self._on_drag_begin)
        drag.connect("drag-update", self._on_drag_update)
        self._area.add_controller(drag)

        box.append(self._area)
        tv.set_content(box)
        self.set_content(tv)

    def _on_draw(self, _area: Gtk.DrawingArea, cr, width: int, height: int) -> None:
        pw, ph = self._pixbuf.get_width(), self._pixbuf.get_height()
        scale = min(width / pw, height / ph)
        dw, dh = pw * scale, ph * scale
        ox, oy = (width - dw) / 2.0, (height - dh) / 2.0
        self._img_rect = (ox, oy, dw, dh)

        scaled = self._pixbuf.scale_simple(max(1, int(dw)), max(1, int(dh)), GdkPixbuf.InterpType.BILINEAR)
        if scaled is not None:
            Gdk.cairo_set_source_pixbuf(cr, scaled, ox, oy)
            cr.paint()

        if self._sel:
            x0, y0, x1, y1 = self._sel
            rx = ox + min(x0, x1) * dw
            ry = oy + min(y0, y1) * dh
            rw = abs(x1 - x0) * dw
            rh = abs(y1 - y0) * dh
            cr.set_source_rgba(0.21, 0.52, 0.89, 0.22)
            cr.rectangle(rx, ry, rw, rh)
            cr.fill()
            cr.set_source_rgba(0.21, 0.52, 0.89, 0.95)
            cr.set_line_width(2.0)
            cr.rectangle(rx, ry, rw, rh)
            cr.stroke()

    def _to_norm(self, x: float, y: float) -> tuple[float, float]:
        ox, oy, dw, dh = self._img_rect
        nx = max(0.0, min(1.0, (x - ox) / max(1.0, dw)))
        ny = max(0.0, min(1.0, (y - oy) / max(1.0, dh)))
        return nx, ny

    def _on_drag_begin(self, _gesture: Gtk.GestureDrag, start_x: float, start_y: float) -> None:
        self._drag_start = (start_x, start_y)
        nx, ny = self._to_norm(start_x, start_y)
        self._sel = (nx, ny, nx, ny)
        self._btn_apply.set_sensitive(False)
        self._area.queue_draw()

    def _on_drag_update(self, _gesture: Gtk.GestureDrag, offset_x: float, offset_y: float) -> None:
        sx, sy = self._drag_start
        x0, y0 = self._to_norm(sx, sy)
        x1, y1 = self._to_norm(sx + offset_x, sy + offset_y)
        self._sel = (x0, y0, x1, y1)
        self._btn_apply.set_sensitive(abs(x1 - x0) >= 0.05 and abs(y1 - y0) >= 0.05)
        self._area.queue_draw()

    def _handle_apply(self, _btn: Gtk.Button) -> None:
        if self._sel:
            x0, y0, x1, y1 = self._sel
            self._on_apply(x0, y0, x1, y1)
        self.close()


class PhotocopyDialog(Adw.Window):
    """Photocopy options dialog (copies, color, duplex, and 2-on-1 ID Card layout)."""

    def __init__(
        self,
        parent: Gtk.Window,
        page_count: int,
        caps: PrinterCapabilities,
        default_mono: bool,
        on_confirm: Callable[[int, str, str, bool], None],
    ) -> None:
        super().__init__(transient_for=parent, modal=True, title=tr("scan.copy_dialog_title"))
        self.set_default_size(440, -1)
        self._on_confirm = on_confirm

        tv = Adw.ToolbarView()
        header = Adw.HeaderBar()
        btn_cancel = Gtk.Button(label=tr("scan.copy_cancel"))
        btn_cancel.connect("clicked", lambda _b: self.close())
        header.pack_start(btn_cancel)

        btn_go = Gtk.Button(label=tr("scan.copy_start"))
        btn_go.add_css_class("suggested-action")
        btn_go.connect("clicked", self._handle_go)
        header.pack_end(btn_go)
        tv.add_top_bar(header)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        box.set_margin_top(14)
        box.set_margin_bottom(18)
        box.set_margin_start(14)
        box.set_margin_end(14)

        group = Adw.PreferencesGroup()

        self._spin_copies = Adw.SpinRow.new_with_range(1, 20, 1)
        self._spin_copies.set_title(tr("scan.copy_copies"))
        self._spin_copies.set_value(1)
        group.add(self._spin_copies)

        self._combo_color = Adw.ComboRow(title=tr("print.color_mode"))
        self._combo_color.set_model(Gtk.StringList.new([tr("print.color_color"), tr("print.color_mono")]))
        if not caps.color_supported:
            self._combo_color.set_selected(1)
            self._combo_color.set_sensitive(False)
        else:
            self._combo_color.set_selected(1 if default_mono else 0)
        group.add(self._combo_color)

        self._switch_duplex = Adw.SwitchRow(title=tr("scan.copy_duplex"))
        self._switch_duplex.set_visible(caps.duplex_supported and page_count >= 2)
        group.add(self._switch_duplex)

        self._switch_id_card = Adw.SwitchRow(
            title=tr("scan.copy_id_card"),
            subtitle=tr("scan.copy_id_card_sub"),
        )
        self._switch_id_card.set_visible(page_count >= 2)
        group.add(self._switch_id_card)

        box.append(group)
        tv.set_content(box)
        self.set_content(tv)

    def _handle_go(self, _btn: Gtk.Button) -> None:
        copies = int(self._spin_copies.get_value())
        color = "monochrome" if self._combo_color.get_selected() == 1 else "color"
        id_card = bool(self._switch_id_card.get_visible() and self._switch_id_card.get_active())
        sides = "two-sided-long-edge" if (not id_card and self._switch_duplex.get_visible() and self._switch_duplex.get_active()) else "one-sided"
        self.close()
        self._on_confirm(copies, color, sides, id_card)


class ScanPage(Gtk.Box):
    """Full scanning workspace with quick profiles, settings sidebar, and multi-page preview."""

    def __init__(
        self,
        get_printer_name: Callable[[], str],
        get_default_save_dir: Callable[[], str],
        on_rediscover_scanners: Callable[[], None],
        on_toast: Callable[[str], None],
        profiles: Optional[list[dict[str, Any]]] = None,
        on_profiles_changed: Optional[Callable[[list[dict[str, Any]]], None]] = None,
    ) -> None:
        super().__init__(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        self._get_printer_name = get_printer_name
        self._get_default_save_dir = get_default_save_dir
        self._on_rediscover_scanners = on_rediscover_scanners
        self._on_toast = on_toast
        self._on_profiles_changed = on_profiles_changed
        self._profiles: list[dict[str, Any]] = [dict(p) for p in (profiles or [])]
        self._capabilities = PrinterCapabilities()
        self._applying_profile = False

        self._controller = ScannerController()
        self._scanners: list[DiscoveredScanner] = []
        self._pages: list[ScannedPage] = []
        self._current_index: int = -1
        self._scanning = False

        # --- Left sidebar: scanner + profiles + settings ---
        sidebar_scroll = Gtk.ScrolledWindow()
        sidebar_scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        sidebar_scroll.set_size_request(348, -1)
        sidebar_scroll.add_css_class("scan-sidebar")

        sidebar = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
        sidebar.set_margin_top(16)
        sidebar.set_margin_bottom(16)
        sidebar.set_margin_start(14)
        sidebar.set_margin_end(14)
        sidebar_scroll.set_child(sidebar)

        dev_group = Adw.PreferencesGroup(title=tr("scan.section_scanner"))
        self._combo_scanner = Adw.ComboRow(title=tr("scan.device"))
        self._combo_scanner.set_model(Gtk.StringList.new([tr("scan.searching")]))
        dev_group.add(self._combo_scanner)

        btn_rescan_dev = Gtk.Button(label=tr("scan.btn_rescan"))
        btn_rescan_dev.set_margin_top(6)
        btn_rescan_dev.connect("clicked", lambda _b: self._on_rediscover_scanners())
        dev_group.add(btn_rescan_dev)
        sidebar.append(dev_group)

        # Quick scan profiles
        prof_group = Adw.PreferencesGroup()
        self._combo_profile = Adw.ComboRow(title=tr("scan.profiles_label"))
        self._combo_profile.connect("notify::selected", self._on_profile_selected)
        prof_group.add(self._combo_profile)

        prof_btns = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        prof_btns.set_margin_top(6)
        btn_save_prof = Gtk.Button(label=tr("scan.btn_save_profile"))
        btn_save_prof.set_hexpand(True)
        btn_save_prof.connect("clicked", self._on_save_profile_clicked)
        self._btn_del_prof = Gtk.Button(icon_name="user-trash-symbolic", tooltip_text=tr("scan.btn_del_profile"))
        self._btn_del_prof.set_sensitive(False)
        self._btn_del_prof.connect("clicked", self._on_delete_profile_clicked)
        prof_btns.append(btn_save_prof)
        prof_btns.append(self._btn_del_prof)
        prof_group.add(prof_btns)
        sidebar.append(prof_group)

        cfg_group = Adw.PreferencesGroup(title=tr("scan.section_settings"))

        self._combo_source = Adw.ComboRow(title=tr("scan.source"))
        self._combo_source.set_model(Gtk.StringList.new([tr(k) for k, _ in SOURCE_KEYS]))
        cfg_group.add(self._combo_source)

        self._combo_mode = Adw.ComboRow(title=tr("scan.mode"))
        self._combo_mode.set_model(Gtk.StringList.new([tr(k) for k, _ in MODE_KEYS]))
        cfg_group.add(self._combo_mode)

        self._combo_dpi = Adw.ComboRow(title=tr("scan.dpi"))
        self._combo_dpi.set_model(Gtk.StringList.new([tr(k) for k, _ in DPI_KEYS]))
        self._combo_dpi.set_selected(2)
        cfg_group.add(self._combo_dpi)

        format_labels = ["A4", "A5", "Letter", tr("scan.format_full")]
        self._combo_format = Adw.ComboRow(title=tr("scan.format"))
        self._combo_format.set_model(Gtk.StringList.new(format_labels))
        cfg_group.add(self._combo_format)

        self._spin_brightness = Adw.SpinRow.new_with_range(-50, 50, 5)
        self._spin_brightness.set_title(tr("scan.brightness"))
        self._spin_brightness.set_value(0)
        cfg_group.add(self._spin_brightness)

        self._spin_contrast = Adw.SpinRow.new_with_range(-50, 50, 5)
        self._spin_contrast.set_title(tr("scan.contrast"))
        self._spin_contrast.set_value(0)
        cfg_group.add(self._spin_contrast)

        # Optional OCR toggle — displayed ONLY if ocrmypdf or tesseract is installed
        ocr_tool = ocr_backend_available()
        self._switch_ocr = Adw.SwitchRow(
            title=tr("scan.ocr_switch"),
            subtitle=tr("scan.ocr_subtitle", tool=ocr_tool or ""),
        )
        self._switch_ocr.set_visible(ocr_tool is not None)
        cfg_group.add(self._switch_ocr)

        sidebar.append(cfg_group)

        self._btn_scan = Gtk.Button()
        self._btn_scan.add_css_class("suggested-action")
        self._btn_scan.add_css_class("pill")
        scan_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        scan_box.set_halign(Gtk.Align.CENTER)
        scan_box.set_margin_top(6)
        scan_box.set_margin_bottom(6)
        scan_box.append(Gtk.Image.new_from_icon_name("scanner-symbolic"))
        scan_box.append(Gtk.Label(label=tr("scan.btn_scan")))
        self._btn_scan.set_child(scan_box)
        self._btn_scan.connect("clicked", self._on_start_scan)
        sidebar.append(self._btn_scan)

        self._btn_cancel = Gtk.Button(label=tr("scan.btn_cancel"))
        self._btn_cancel.add_css_class("destructive-action")
        self._btn_cancel.set_visible(False)
        self._btn_cancel.connect("clicked", self._on_cancel_scan)
        sidebar.append(self._btn_cancel)

        self._scan_status_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self._scan_status_box.set_visible(False)
        self._scan_spinner = Gtk.Spinner()
        self._scan_status_lbl = Gtk.Label(label=tr("scan.status_flatbed"), xalign=0)
        self._scan_status_lbl.set_wrap(True)
        self._scan_status_lbl.add_css_class("dim-label")
        self._scan_status_box.append(self._scan_spinner)
        self._scan_status_box.append(self._scan_status_lbl)
        sidebar.append(self._scan_status_box)

        sep = Gtk.Separator(orientation=Gtk.Orientation.VERTICAL)

        # --- Right column: preview + multi-page toolbar + export ---
        right = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        right.set_hexpand(True)
        right.set_vexpand(True)
        right.set_margin_top(12)
        right.set_margin_bottom(12)
        right.set_margin_start(14)
        right.set_margin_end(14)

        toolbar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)

        self._btn_prev = Gtk.Button(icon_name="go-previous-symbolic", tooltip_text=tr("scan.prev_page"))
        self._btn_prev.connect("clicked", lambda _b: self._select_page(self._current_index - 1))

        self._page_lbl = Gtk.Label(label=tr("scan.no_page"))
        self._page_lbl.add_css_class("heading")
        self._page_lbl.set_margin_start(6)
        self._page_lbl.set_margin_end(6)

        self._btn_next = Gtk.Button(icon_name="go-next-symbolic", tooltip_text=tr("scan.next_page"))
        self._btn_next.connect("clicked", lambda _b: self._select_page(self._current_index + 1))

        self._btn_move_l = Gtk.Button(icon_name="go-first-symbolic", tooltip_text=tr("scan.move_left"))
        self._btn_move_l.connect("clicked", lambda _b: self._move_current_page(-1))

        self._btn_move_r = Gtk.Button(icon_name="go-last-symbolic", tooltip_text=tr("scan.move_right"))
        self._btn_move_r.connect("clicked", lambda _b: self._move_current_page(1))

        spacer = Gtk.Box()
        spacer.set_hexpand(True)

        self._btn_crop = Gtk.Button(label=tr("scan.crop_btn"))
        self._btn_crop.connect("clicked", self._on_open_crop)

        self._btn_rot_l = Gtk.Button(icon_name="object-rotate-left-symbolic", tooltip_text=tr("scan.rotate_left"))
        self._btn_rot_l.connect("clicked", lambda _b: self._rotate_current(-90))

        self._btn_rot_r = Gtk.Button(icon_name="object-rotate-right-symbolic", tooltip_text=tr("scan.rotate_right"))
        self._btn_rot_r.connect("clicked", lambda _b: self._rotate_current(90))

        self._btn_del_page = Gtk.Button(icon_name="user-trash-symbolic", tooltip_text=tr("scan.delete_page"))
        self._btn_del_page.add_css_class("destructive-action")
        self._btn_del_page.connect("clicked", self._on_delete_page)

        self._btn_clear_all = Gtk.Button(label=tr("scan.clear_all"))
        self._btn_clear_all.connect("clicked", self._on_clear_all)

        for w in (
            self._btn_prev,
            self._page_lbl,
            self._btn_next,
            self._btn_move_l,
            self._btn_move_r,
            spacer,
            self._btn_crop,
            self._btn_rot_l,
            self._btn_rot_r,
            self._btn_del_page,
            self._btn_clear_all,
        ):
            toolbar.append(w)
        right.append(toolbar)

        self._preview_stack = Gtk.Stack()
        self._preview_stack.set_vexpand(True)
        self._preview_stack.set_hexpand(True)

        empty_status = Adw.StatusPage(
            icon_name="scanner-symbolic",
            title=tr("scan.empty_title"),
            description=tr("scan.empty_desc"),
        )
        self._preview_stack.add_named(empty_status, "empty")

        preview_frame = Gtk.Frame()
        preview_frame.add_css_class("preview-frame")
        self._picture = Gtk.Picture()
        self._picture.set_can_shrink(True)
        self._picture.set_content_fit(Gtk.ContentFit.CONTAIN)
        preview_frame.set_child(self._picture)
        self._preview_stack.add_named(preview_frame, "preview")

        right.append(self._preview_stack)

        export_bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        export_bar.set_halign(Gtk.Align.END)

        self._btn_copy = Gtk.Button()
        copy_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        copy_box.append(Gtk.Image.new_from_icon_name("document-print-symbolic"))
        copy_box.append(Gtk.Label(label=tr("scan.btn_photocopy")))
        self._btn_copy.set_child(copy_box)
        self._btn_copy.connect("clicked", self._on_photocopy)

        self._btn_save_png = Gtk.Button(label=tr("scan.btn_export_png"))
        self._btn_save_png.connect("clicked", lambda _b: self._open_save_dialog("PNG"))

        self._btn_save_jpg = Gtk.Button(label=tr("scan.btn_export_jpg"))
        self._btn_save_jpg.connect("clicked", lambda _b: self._open_save_dialog("JPEG"))

        self._btn_save_pdf = Gtk.Button()
        self._btn_save_pdf.add_css_class("suggested-action")
        pdf_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        pdf_box.append(Gtk.Image.new_from_icon_name("document-save-symbolic"))
        pdf_box.append(Gtk.Label(label=tr("scan.btn_save_pdf")))
        self._btn_save_pdf.set_child(pdf_box)
        self._btn_save_pdf.connect("clicked", lambda _b: self._open_save_dialog("PDF"))

        for btn in (self._btn_copy, self._btn_save_png, self._btn_save_jpg, self._btn_save_pdf):
            export_bar.append(btn)
        right.append(export_bar)

        self.append(sidebar_scroll)
        self.append(sep)
        self.append(right)

        self._refresh_profile_model(0)
        self._update_page_ui()

    def set_capabilities(self, caps: PrinterCapabilities) -> None:
        self._capabilities = caps

    def set_scanners(self, scanners: list[DiscoveredScanner], preferred_device: str = "") -> None:
        self._scanners = scanners
        if not scanners:
            self._combo_scanner.set_model(Gtk.StringList.new([tr("scan.no_scanner")]))
            self._combo_scanner.set_selected(0)
            self._btn_scan.set_sensitive(False)
            return

        self._combo_scanner.set_model(Gtk.StringList.new([s.label for s in scanners]))
        selected = 0
        if preferred_device:
            for idx, s in enumerate(scanners):
                if s.device == preferred_device:
                    selected = idx
                    break
        self._combo_scanner.set_selected(selected)
        self._btn_scan.set_sensitive(not self._scanning)

    def apply_defaults(self, dpi: int, mode: str, page_format: str) -> None:
        for i, (_, val) in enumerate(DPI_KEYS):
            if val == dpi:
                self._combo_dpi.set_selected(i)
                break
        for i, (_, val) in enumerate(MODE_KEYS):
            if val == mode:
                self._combo_mode.set_selected(i)
                break
        if page_format in FORMAT_VALUES:
            self._combo_format.set_selected(FORMAT_VALUES.index(page_format))

    def cleanup(self) -> None:
        self._controller.cancel()
        self._controller.cleanup()

    # --- Quick scan profiles ---
    def _refresh_profile_model(self, select_idx: int = 0) -> None:
        self._applying_profile = True
        labels = [tr("scan.profile_custom")] + [str(p.get("name", "Profile")) for p in self._profiles]
        self._combo_profile.set_model(Gtk.StringList.new(labels))
        self._combo_profile.set_selected(max(0, min(len(labels) - 1, select_idx)))
        self._btn_del_prof.set_sensitive(select_idx > 0)
        self._applying_profile = False

    def _on_profile_selected(self, _combo: Adw.ComboRow, _pspec) -> None:
        if self._applying_profile:
            return
        idx = self._combo_profile.get_selected()
        self._btn_del_prof.set_sensitive(idx > 0)
        if idx <= 0 or idx > len(self._profiles):
            return
        prof = self._profiles[idx - 1]
        src = str(prof.get("source", "flatbed"))
        for i, (_, val) in enumerate(SOURCE_KEYS):
            if val == src:
                self._combo_source.set_selected(i)
                break
        self.apply_defaults(
            dpi=int(prof.get("dpi", 300)),
            mode=str(prof.get("mode", "color")),
            page_format=str(prof.get("page_format", "A4")),
        )

    def _on_save_profile_clicked(self, _btn: Gtk.Button) -> None:
        root = self.get_root()
        win = Adw.Window(
            transient_for=root if isinstance(root, Gtk.Window) else None,
            modal=True,
            title=tr("scan.profile_prompt_title"),
        )
        win.set_default_size(380, -1)
        tv = Adw.ToolbarView()
        hb = Adw.HeaderBar()
        btn_c = Gtk.Button(label=tr("scan.crop_cancel"))
        btn_c.connect("clicked", lambda _b: win.close())
        hb.pack_start(btn_c)
        btn_ok = Gtk.Button(label=tr("settings.btn_save"))
        btn_ok.add_css_class("suggested-action")
        hb.pack_end(btn_ok)
        tv.add_top_bar(hb)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        box.set_margin_top(14)
        box.set_margin_bottom(18)
        box.set_margin_start(14)
        box.set_margin_end(14)
        box.append(Gtk.Label(label=tr("scan.profile_prompt_body"), xalign=0))

        entry = Gtk.Entry()
        dpi = DPI_KEYS[self._combo_dpi.get_selected()][1]
        fmt = FORMAT_VALUES[self._combo_format.get_selected()]
        entry.set_text(f"{fmt} {dpi} DPI")
        box.append(entry)

        def commit(_w=None) -> None:
            name = entry.get_text().strip()
            if not name:
                return
            self._profiles.append(
                {
                    "name": name,
                    "source": SOURCE_KEYS[self._combo_source.get_selected()][1],
                    "mode": MODE_KEYS[self._combo_mode.get_selected()][1],
                    "dpi": dpi,
                    "page_format": fmt,
                }
            )
            self._refresh_profile_model(len(self._profiles))
            if self._on_profiles_changed:
                self._on_profiles_changed(list(self._profiles))
            self._on_toast(tr("scan.profile_saved", name=name))
            win.close()

        btn_ok.connect("clicked", commit)
        entry.connect("activate", commit)
        tv.set_content(box)
        win.set_content(tv)
        win.present()

    def _on_delete_profile_clicked(self, _btn: Gtk.Button) -> None:
        idx = self._combo_profile.get_selected()
        if 0 < idx <= len(self._profiles):
            self._profiles.pop(idx - 1)
            self._refresh_profile_model(0)
            if self._on_profiles_changed:
                self._on_profiles_changed(list(self._profiles))
            self._on_toast(tr("scan.profile_deleted"))

    def _current_scanner(self) -> Optional[DiscoveredScanner]:
        if not self._scanners:
            return None
        idx = self._combo_scanner.get_selected()
        if 0 <= idx < len(self._scanners):
            return self._scanners[idx]
        return self._scanners[0]

    def _on_start_scan(self, _btn: Gtk.Button) -> None:
        scanner = self._current_scanner()
        if scanner is None:
            self._on_toast(tr("scan.toast_no_scanner"))
            return

        opts = ScanOptions(
            device=scanner.device,
            backend=scanner.backend,
            source=SOURCE_KEYS[self._combo_source.get_selected()][1],
            mode=MODE_KEYS[self._combo_mode.get_selected()][1],
            dpi=DPI_KEYS[self._combo_dpi.get_selected()][1],
            page_format=FORMAT_VALUES[self._combo_format.get_selected()],
            brightness=int(self._spin_brightness.get_value()),
            contrast=int(self._spin_contrast.get_value()),
        )

        self._scanning = True
        self._btn_scan.set_sensitive(False)
        self._btn_cancel.set_visible(True)
        self._scan_status_box.set_visible(True)
        self._scan_spinner.start()
        self._scan_status_lbl.set_text(tr("scan.status_connecting"))

        def on_status(msg: str) -> None:
            GLib.idle_add(self._scan_status_lbl.set_text, msg)

        def worker() -> None:
            try:
                new_pages = self._controller.scan(opts, on_status=on_status)

                def on_ok() -> None:
                    self._finish_scan_ui()
                    self._pages.extend(new_pages)
                    self._select_page(len(self._pages) - 1)
                    self._on_toast(tr("scan.toast_done", count=len(new_pages)))

                GLib.idle_add(on_ok)
            except ScanCancelledError:
                def on_cancelled() -> None:
                    self._finish_scan_ui()
                    self._on_toast(tr("scan.toast_cancelled"))

                GLib.idle_add(on_cancelled)
            except Exception as exc:
                err_msg = str(exc)

                def on_err() -> None:
                    self._finish_scan_ui()
                    self._on_toast(tr("scan.toast_error", error=err_msg))

                GLib.idle_add(on_err)

        threading.Thread(target=worker, daemon=True).start()

    def _finish_scan_ui(self) -> None:
        self._scanning = False
        self._scan_spinner.stop()
        self._scan_status_box.set_visible(False)
        self._btn_cancel.set_visible(False)
        self._btn_scan.set_sensitive(bool(self._scanners))

    def _on_cancel_scan(self, _btn: Gtk.Button) -> None:
        self._scan_status_lbl.set_text(tr("scan.status_cancelling"))
        self._controller.cancel()

    def _select_page(self, index: int) -> None:
        if not self._pages:
            self._current_index = -1
        else:
            self._current_index = max(0, min(len(self._pages) - 1, index))
        self._update_page_ui()

    def _move_current_page(self, delta: int) -> None:
        new_idx = self._current_index + delta
        if not (0 <= self._current_index < len(self._pages)) or not (0 <= new_idx < len(self._pages)):
            return
        self._pages[self._current_index], self._pages[new_idx] = self._pages[new_idx], self._pages[self._current_index]
        self._select_page(new_idx)

    def _update_page_ui(self) -> None:
        total = len(self._pages)
        has_pages = total > 0 and 0 <= self._current_index < total

        self._btn_prev.set_sensitive(has_pages and self._current_index > 0)
        self._btn_next.set_sensitive(has_pages and self._current_index < total - 1)
        self._btn_move_l.set_sensitive(has_pages and self._current_index > 0)
        self._btn_move_r.set_sensitive(has_pages and self._current_index < total - 1)
        self._btn_crop.set_sensitive(has_pages)
        self._btn_rot_l.set_sensitive(has_pages)
        self._btn_rot_r.set_sensitive(has_pages)
        self._btn_del_page.set_sensitive(has_pages)
        self._btn_clear_all.set_sensitive(has_pages)
        self._btn_save_pdf.set_sensitive(has_pages)
        self._btn_save_png.set_sensitive(has_pages)
        self._btn_save_jpg.set_sensitive(has_pages)
        self._btn_copy.set_sensitive(has_pages)

        if not has_pages:
            self._page_lbl.set_text(tr("scan.no_page"))
            self._preview_stack.set_visible_child_name("empty")
            self._picture.set_paintable(None)
            return

        self._page_lbl.set_text(tr("scan.page_counter", current=self._current_index + 1, total=total))
        page = self._pages[self._current_index]
        try:
            tex = Gdk.Texture.new_from_filename(str(page.path))
            self._picture.set_paintable(tex)
            self._preview_stack.set_visible_child_name("preview")
        except Exception as exc:
            self._on_toast(tr("scan.toast_preview_error", error=exc))

    def _on_open_crop(self, _btn: Gtk.Button) -> None:
        if not (0 <= self._current_index < len(self._pages)):
            return
        page = self._pages[self._current_index]
        root = self.get_root()
        if not isinstance(root, Gtk.Window):
            return

        def do_crop(x0: float, y0: float, x1: float, y1: float) -> None:
            try:
                crop_page_image(page, x0, y0, x1, y1)
                self._update_page_ui()
                self._on_toast(tr("scan.crop_done"))
            except Exception as exc:
                self._on_toast(tr("scan.crop_error", error=exc))

        dlg = CropDialog(root, page, on_apply=do_crop)
        dlg.present()

    def _rotate_current(self, delta: int) -> None:
        if not (0 <= self._current_index < len(self._pages)):
            return
        page = self._pages[self._current_index]
        try:
            rotate_page_image(page, delta)
            self._update_page_ui()
        except Exception as exc:
            self._on_toast(tr("scan.toast_rotate_error", error=exc))

    def _on_delete_page(self, _btn: Gtk.Button) -> None:
        if not (0 <= self._current_index < len(self._pages)):
            return
        self._pages.pop(self._current_index)
        if self._current_index >= len(self._pages):
            self._current_index = len(self._pages) - 1
        self._update_page_ui()

    def _on_clear_all(self, _btn: Gtk.Button) -> None:
        self._pages.clear()
        self._current_index = -1
        self._update_page_ui()

    def _open_save_dialog(self, fmt: str) -> None:
        if not self._pages:
            return
        now = datetime.datetime.now().strftime("%Y-%m-%d_%H-%M")
        ext = {"PDF": ".pdf", "PNG": ".png", "JPEG": ".jpg"}[fmt]
        dialog = Gtk.FileDialog(title=tr("scan.save_dialog_title", fmt=fmt))
        dialog.set_initial_name(f"scan_{now}{ext}")

        save_dir = Path(self._get_default_save_dir())
        if save_dir.is_dir():
            dialog.set_initial_folder(Gio.File.new_for_path(str(save_dir)))

        root = self.get_root()
        dialog.save(root if isinstance(root, Gtk.Window) else None, None, self._on_save_chosen, fmt)

    def _on_save_chosen(self, dialog: Gtk.FileDialog, result: Gio.AsyncResult, fmt: str) -> None:
        try:
            gfile = dialog.save_finish(result)
        except GLib.Error:
            return
        raw_path = gfile.get_path()
        if not raw_path:
            return
        dest = Path(raw_path)
        pages_copy = list(self._pages)
        use_ocr = bool(self._switch_ocr.get_visible() and self._switch_ocr.get_active())
        lang = get_language()

        def worker() -> None:
            try:
                if fmt == "PDF":
                    out = dest if dest.suffix.lower() == ".pdf" else dest.with_suffix(".pdf")
                    export_pages_pdf(pages_copy, out, enable_ocr=use_ocr, ui_lang=lang)
                    msg = tr("scan.toast_pdf_saved", name=out.name)
                else:
                    saved = export_pages_images(pages_copy, dest, fmt=fmt)
                    msg = tr("scan.toast_images_saved", count=len(saved), name=saved[0].name)
                GLib.idle_add(self._on_toast, msg)
            except Exception as exc:
                GLib.idle_add(self._on_toast, tr("scan.toast_save_error", error=exc))

        threading.Thread(target=worker, daemon=True).start()

    def _on_photocopy(self, _btn: Gtk.Button) -> None:
        printer_name = self._get_printer_name()
        if not printer_name:
            self._on_toast(tr("scan.toast_no_copy_printer"))
            return
        if not self._pages:
            return

        root = self.get_root()
        default_mono = MODE_KEYS[self._combo_mode.get_selected()][1] in ("gray", "bw")

        def run_copy(copies: int, color_mode: str, sides: str, id_card: bool) -> None:
            pages_copy = list(self._pages)

            def worker() -> None:
                try:
                    tmp_pdf = Path(tempfile.gettempdir()) / "brother_center_photocopy.pdf"
                    if id_card and len(pages_copy) >= 2:
                        compose_id_card_pdf(pages_copy[0], pages_copy[1], tmp_pdf)
                    else:
                        export_pages_pdf(pages_copy, tmp_pdf)
                    job_id = print_file(
                        printer_name,
                        str(tmp_pdf),
                        PrintOptions(copies=copies, color_mode=color_mode, sides=sides),
                        title=tr("photocopy.job_title"),
                    )
                    GLib.idle_add(self._on_toast, tr("scan.toast_copy_sent", printer=printer_name, job_id=job_id))
                except Exception as exc:
                    GLib.idle_add(self._on_toast, tr("scan.toast_copy_error", error=exc))

            threading.Thread(target=worker, daemon=True).start()

        if isinstance(root, Gtk.Window):
            dlg = PhotocopyDialog(root, len(self._pages), self._capabilities, default_mono, on_confirm=run_copy)
            dlg.present()
        else:
            run_copy(1, "monochrome" if default_mono else "color", "one-sided", False)
