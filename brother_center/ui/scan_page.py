"""Scan tab: compact 2-column workspace with fixed Scan/Export bars, segmented controls, zoom, and thumbnails."""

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
from gi.repository import Adw, Gdk, GdkPixbuf, Gio, GLib, Gtk, Pango

from brother_center.discovery import (
    DiscoveredScanner,
    extract_scanner_model,
    list_scanners,
    pick_fallback_scanner,
)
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
    format_file_size,
    interleave_duplex_pages,
    ocr_backend_available,
    rotate_page_image,
    toggle_clean_document,
)
from brother_center.ui.print_page import _SegmentedButtons


SOURCE_KEYS = [
    ("scan.source_short_flatbed", "flatbed", "scan.source_flatbed"),
    ("scan.source_short_adf", "adf", "scan.source_adf"),
    ("scan.source_short_duplex", "adf_duplex", "scan.source_duplex"),
]

MODE_KEYS = [
    ("scan.mode_short_color", "color", "scan.mode_color"),
    ("scan.mode_short_gray", "gray", "scan.mode_gray"),
    ("scan.mode_short_bw", "bw", "scan.mode_bw"),
]

DPI_KEYS = [
    ("100", 100, "scan.dpi_100"),
    ("200", 200, "scan.dpi_200"),
    ("300", 300, "scan.dpi_300"),
    ("600", 600, "scan.dpi_600"),
]

FORMAT_VALUES = ["A4", "A5", "Letter", "Complet"]

ZOOM_STEPS = [0.5, 0.75, 1.0, 1.25, 1.5, 2.0, 2.5]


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
        sides = (
            "two-sided-long-edge"
            if (not id_card and self._switch_duplex.get_visible() and self._switch_duplex.get_active())
            else "one-sided"
        )
        self.close()
        self._on_confirm(copies, color, sides, id_card)


class ManualDuplexDialog(Adw.Window):
    """Guided step 2/2 modal dialog for manual two-sided scanning on simplex ADF scanners."""

    def __init__(
        self,
        parent: Optional[Gtk.Window],
        front_count: int,
        on_scan_backs: Callable[[bool], None],
        on_keep_fronts: Callable[[], None],
    ) -> None:
        super().__init__(transient_for=parent, modal=True, title=tr("scan.duplex_title"))
        self.set_default_size(470, -1)
        self._on_scan_backs = on_scan_backs
        self._on_keep_fronts = on_keep_fronts
        self._handled = False

        tv = Adw.ToolbarView()
        header = Adw.HeaderBar()
        tv.add_top_bar(header)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
        box.set_margin_top(14)
        box.set_margin_bottom(16)
        box.set_margin_start(16)
        box.set_margin_end(16)

        hero = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        ico = Gtk.Image.new_from_icon_name("object-flip-horizontal-symbolic")
        ico.set_pixel_size(36)
        ico.add_css_class("accent")
        hero.append(ico)

        text_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        title_lbl = Gtk.Label(label=tr("scan.duplex_fronts_done", count=front_count), xalign=0)
        title_lbl.add_css_class("title-3")
        desc_lbl = Gtk.Label(label=tr("scan.duplex_instructions"), xalign=0)
        desc_lbl.set_wrap(True)
        desc_lbl.add_css_class("dim-label")
        text_box.append(title_lbl)
        text_box.append(desc_lbl)
        hero.append(text_box)
        box.append(hero)

        group = Adw.PreferencesGroup()
        self._switch_reverse = Adw.SwitchRow()
        self._switch_reverse.set_use_markup(False)
        self._switch_reverse.set_title(tr("scan.duplex_reverse"))
        self._switch_reverse.set_subtitle(tr("scan.duplex_reverse_sub"))
        self._switch_reverse.set_active(True)
        group.add(self._switch_reverse)
        box.append(group)

        footer = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        footer.add_css_class("action-footer")
        btn_keep = Gtk.Button(label=tr("scan.duplex_keep_fronts"))
        btn_keep.connect("clicked", self._handle_keep)
        spacer = Gtk.Box()
        spacer.set_hexpand(True)
        btn_go = Gtk.Button(label=tr("scan.duplex_scan_backs"))
        btn_go.add_css_class("suggested-action")
        btn_go.add_css_class("pill")
        btn_go.connect("clicked", self._handle_scan_backs)
        footer.append(btn_keep)
        footer.append(spacer)
        footer.append(btn_go)

        root_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        root_box.append(box)
        root_box.append(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL))
        root_box.append(footer)

        tv.set_content(root_box)
        self.set_content(tv)
        self.connect("close-request", self._on_close_request)

    def _handle_keep(self, _btn: Gtk.Button) -> None:
        self._handled = True
        self.close()
        self._on_keep_fronts()

    def _handle_scan_backs(self, _btn: Gtk.Button) -> None:
        self._handled = True
        reverse_backs = bool(self._switch_reverse.get_active())
        self.close()
        self._on_scan_backs(reverse_backs)

    def _on_close_request(self, _win: Gtk.Window) -> bool:
        if not self._handled:
            self._handled = True
            self._on_keep_fronts()
        return False


class PdfExportDialog(Adw.Window):
    """PDF export options dialog: Balanced, Compact (< 2 MB), or Original quality + optional OCR."""

    PRESETS = [
        ("balanced", "scan.pdf_preset_balanced", "scan.pdf_preset_balanced_sub"),
        ("compact", "scan.pdf_preset_compact", "scan.pdf_preset_compact_sub"),
        ("original", "scan.pdf_preset_original", "scan.pdf_preset_original_sub"),
    ]

    def __init__(
        self,
        parent: Optional[Gtk.Window],
        default_preset: str,
        default_ocr: bool,
        ocr_tool: Optional[str],
        on_confirm: Callable[[str, bool], None],
    ) -> None:
        super().__init__(transient_for=parent, modal=True, title=tr("scan.pdf_dialog_title"))
        self.set_default_size(460, -1)
        self._on_confirm = on_confirm
        self._radios: list[tuple[str, Gtk.CheckButton]] = []

        tv = Adw.ToolbarView()
        header = Adw.HeaderBar()
        tv.add_top_bar(header)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        box.set_margin_top(12)
        box.set_margin_bottom(16)
        box.set_margin_start(16)
        box.set_margin_end(16)

        group = Adw.PreferencesGroup(title=tr("scan.pdf_quality_group"))
        first_radio: Optional[Gtk.CheckButton] = None
        for code, title_k, sub_k in self.PRESETS:
            row = Adw.ActionRow()
            row.set_use_markup(False)
            row.set_title(tr(title_k))
            row.set_subtitle(tr(sub_k))
            radio = Gtk.CheckButton()
            radio.set_valign(Gtk.Align.CENTER)
            if first_radio is None:
                first_radio = radio
            else:
                radio.set_group(first_radio)
            if code == default_preset:
                radio.set_active(True)
            row.add_prefix(radio)
            row.set_activatable_widget(radio)
            group.add(row)
            self._radios.append((code, radio))

        if not any(r.get_active() for _, r in self._radios) and self._radios:
            self._radios[0][1].set_active(True)

        box.append(group)

        self._switch_ocr = Adw.SwitchRow()
        self._switch_ocr.set_use_markup(False)
        self._switch_ocr.set_title(tr("scan.ocr_switch"))
        self._switch_ocr.set_subtitle(tr("scan.ocr_subtitle", tool=ocr_tool or ""))
        self._switch_ocr.set_active(default_ocr)
        if ocr_tool:
            ocr_group = Adw.PreferencesGroup()
            ocr_group.add(self._switch_ocr)
            box.append(ocr_group)
        self._has_ocr = bool(ocr_tool)

        footer = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        footer.add_css_class("action-footer")
        btn_cancel = Gtk.Button(label=tr("scan.crop_cancel"))
        btn_cancel.connect("clicked", lambda _b: self.close())
        spacer = Gtk.Box()
        spacer.set_hexpand(True)
        btn_go = Gtk.Button(label=tr("scan.pdf_choose_file"))
        btn_go.add_css_class("suggested-action")
        btn_go.add_css_class("pill")
        btn_go.connect("clicked", self._handle_go)
        footer.append(btn_cancel)
        footer.append(spacer)
        footer.append(btn_go)

        root_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        root_box.append(box)
        root_box.append(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL))
        root_box.append(footer)

        tv.set_content(root_box)
        self.set_content(tv)

    def _handle_go(self, _btn: Gtk.Button) -> None:
        preset = next((code for code, r in self._radios if r.get_active()), "balanced")
        use_ocr = bool(self._has_ocr and self._switch_ocr.get_active())
        self.close()
        self._on_confirm(preset, use_ocr)


class ScanPage(Gtk.Box):
    """2-column scanning workspace with pinned Scan/Export footers, zoom, and multi-page thumbnail strip."""

    def __init__(
        self,
        get_printer_name: Callable[[], str],
        get_default_save_dir: Callable[[], str],
        on_rediscover_scanners: Callable[[], None],
        on_toast: Callable[..., None],
        get_printer_ip: Optional[Callable[[], Optional[str]]] = None,
        on_scanners_refreshed: Optional[Callable[[list[DiscoveredScanner], str], None]] = None,
        on_error: Optional[Callable[[str], None]] = None,
        profiles: Optional[list[dict[str, Any]]] = None,
        on_profiles_changed: Optional[Callable[[list[dict[str, Any]]], None]] = None,
    ) -> None:
        super().__init__(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        self._get_printer_name = get_printer_name
        self._get_printer_ip = get_printer_ip
        self._get_default_save_dir = get_default_save_dir
        self._on_rediscover_scanners = on_rediscover_scanners
        self._on_scanners_refreshed = on_scanners_refreshed
        self._on_toast = on_toast
        self._on_error = on_error or on_toast
        self._on_profiles_changed = on_profiles_changed
        self._profiles: list[dict[str, Any]] = [dict(p) for p in (profiles or [])]
        self._capabilities = PrinterCapabilities()
        self._applying_profile = False
        self._syncing_clean_btn = False
        self._last_pdf_preset: str = "balanced"
        self._pending_pdf_opts: tuple[str, bool] = ("balanced", False)

        self._controller = ScannerController()
        self._scanners: list[DiscoveredScanner] = []
        self._pages: list[ScannedPage] = []
        self._current_index: int = -1
        self._scanning = False
        self._zoom: float = 0.0  # 0.0 = fit to window

        # === LEFT COLUMN: compact scrollable controls + FIXED bottom Scan footer ===
        left_panel = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        left_panel.set_size_request(356, -1)
        left_panel.set_hexpand(False)
        left_panel.set_vexpand(True)

        sidebar_scroll = Gtk.ScrolledWindow()
        sidebar_scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        sidebar_scroll.set_vexpand(True)

        sidebar = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        sidebar.set_margin_top(12)
        sidebar.set_margin_bottom(12)
        sidebar.set_margin_start(14)
        sidebar.set_margin_end(14)
        sidebar_scroll.set_child(sidebar)

        # Scanner device + inline refresh icon button
        dev_group = Adw.PreferencesGroup(title=tr("scan.section_scanner"))
        btn_rescan_dev = Gtk.Button(
            icon_name="view-refresh-symbolic",
            tooltip_text=tr("scan.btn_rescan_tooltip"),
        )
        btn_rescan_dev.add_css_class("flat")
        btn_rescan_dev.connect("clicked", lambda _b: self._on_rediscover_scanners())
        dev_group.set_header_suffix(btn_rescan_dev)

        self._combo_scanner = Adw.ComboRow(title=tr("scan.device"), use_subtitle=True)
        self._combo_scanner.set_model(Gtk.StringList.new([tr("scan.searching")]))
        self._combo_scanner.connect("notify::selected", self._on_scanner_selection_changed)
        dev_group.add(self._combo_scanner)

        # Quick profile right inside the same top card (no duplicate heading, full subtitle width)
        self._combo_profile = Adw.ComboRow(title=tr("scan.profiles_label"), use_subtitle=True)
        self._combo_profile.connect("notify::selected", self._on_profile_selected)

        btn_save_prof = Gtk.Button(
            icon_name="document-save-symbolic",
            tooltip_text=tr("scan.btn_save_profile_tooltip"),
        )
        btn_save_prof.set_valign(Gtk.Align.CENTER)
        btn_save_prof.add_css_class("flat")
        btn_save_prof.connect("clicked", self._on_save_profile_clicked)

        self._btn_del_prof = Gtk.Button(
            icon_name="user-trash-symbolic",
            tooltip_text=tr("scan.btn_del_profile"),
        )
        self._btn_del_prof.set_valign(Gtk.Align.CENTER)
        self._btn_del_prof.add_css_class("flat")
        self._btn_del_prof.set_sensitive(False)
        self._btn_del_prof.connect("clicked", self._on_delete_profile_clicked)

        self._combo_profile.add_suffix(btn_save_prof)
        self._combo_profile.add_suffix(self._btn_del_prof)
        dev_group.add(self._combo_profile)
        sidebar.append(dev_group)

        # Core scan settings (all 1-click segmented toggles, zero truncation!)
        cfg_group = Adw.PreferencesGroup(title=tr("scan.section_settings"))

        row_source = Adw.ActionRow(title=tr("scan.source"))
        self._seg_source = _SegmentedButtons(
            [(tr(short_k), tr(tip_k)) for short_k, _val, tip_k in SOURCE_KEYS]
        )
        row_source.add_suffix(self._seg_source)
        cfg_group.add(row_source)

        row_mode = Adw.ActionRow(title=tr("scan.mode"))
        self._seg_mode = _SegmentedButtons(
            [(tr(short_k), tr(tip_k)) for short_k, _val, tip_k in MODE_KEYS]
        )
        row_mode.add_suffix(self._seg_mode)
        cfg_group.add(row_mode)

        row_dpi = Adw.ActionRow(title=tr("scan.dpi"))
        self._seg_dpi = _SegmentedButtons(
            [(lbl, tr(tip_k)) for lbl, _val, tip_k in DPI_KEYS]
        )
        self._seg_dpi.set_selected(2)  # 300 DPI default
        row_dpi.add_suffix(self._seg_dpi)
        cfg_group.add(row_dpi)

        format_labels = ["A4", "A5", "Letter", tr("scan.format_full")]
        self._combo_format = Adw.ComboRow(title=tr("scan.format"))
        self._combo_format.set_model(Gtk.StringList.new(format_labels))
        cfg_group.add(self._combo_format)

        sidebar.append(cfg_group)

        # Collapsible Adjustments & OCR (keeps main controls clean and scroll-free)
        adj_group = Adw.PreferencesGroup()
        self._adj_expander = Adw.ExpanderRow()
        self._adj_expander.set_use_markup(False)
        self._adj_expander.set_title(tr("scan.adjustments_title"))
        self._adj_expander.set_subtitle(tr("scan.adjustments_default"))
        self._adj_expander.set_expanded(False)

        self._spin_brightness = Adw.SpinRow.new_with_range(-50, 50, 5)
        self._spin_brightness.set_title(tr("scan.brightness"))
        self._spin_brightness.set_value(0)
        self._spin_brightness.connect("notify::value", lambda *_: self._update_adjustments_subtitle())
        self._adj_expander.add_row(self._spin_brightness)

        self._spin_contrast = Adw.SpinRow.new_with_range(-50, 50, 5)
        self._spin_contrast.set_title(tr("scan.contrast"))
        self._spin_contrast.set_value(0)
        self._spin_contrast.connect("notify::value", lambda *_: self._update_adjustments_subtitle())
        self._adj_expander.add_row(self._spin_contrast)

        ocr_tool = ocr_backend_available()
        self._switch_ocr = Adw.SwitchRow(
            title=tr("scan.ocr_switch"),
            subtitle=tr("scan.ocr_subtitle", tool=ocr_tool or ""),
        )
        self._switch_ocr.set_visible(ocr_tool is not None)
        self._switch_ocr.connect("notify::active", lambda *_: self._update_adjustments_subtitle())
        self._adj_expander.add_row(self._switch_ocr)

        adj_group.add(self._adj_expander)
        sidebar.append(adj_group)

        left_panel.append(sidebar_scroll)

        # Fixed bottom Scan/Cancel footer (always visible, never scrolled off-screen!)
        left_panel.append(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL))

        scan_footer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        scan_footer.add_css_class("sidebar-footer")

        self._scan_status_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self._scan_status_box.set_visible(False)
        self._scan_spinner = Gtk.Spinner()
        self._scan_status_lbl = Gtk.Label(label=tr("scan.status_flatbed"), xalign=0)
        self._scan_status_lbl.set_wrap(True)
        self._scan_status_lbl.add_css_class("dim-label")
        self._scan_status_lbl.add_css_class("caption")
        self._scan_status_box.append(self._scan_spinner)
        self._scan_status_box.append(self._scan_status_lbl)
        scan_footer.append(self._scan_status_box)

        self._btn_scan = Gtk.Button()
        self._btn_scan.add_css_class("suggested-action")
        self._btn_scan.add_css_class("pill")
        scan_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        scan_box.set_halign(Gtk.Align.CENTER)
        scan_box.set_margin_top(4)
        scan_box.set_margin_bottom(4)
        scan_box.append(Gtk.Image.new_from_icon_name("scanner-symbolic"))
        scan_box.append(Gtk.Label(label=tr("scan.btn_scan")))
        self._btn_scan.set_child(scan_box)
        self._btn_scan.connect("clicked", self._on_start_scan)
        scan_footer.append(self._btn_scan)

        self._btn_cancel = Gtk.Button(label=tr("scan.btn_cancel"))
        self._btn_cancel.add_css_class("destructive-action")
        self._btn_cancel.add_css_class("pill")
        self._btn_cancel.set_visible(False)
        self._btn_cancel.connect("clicked", self._on_cancel_scan)
        scan_footer.append(self._btn_cancel)

        left_panel.append(scan_footer)

        sep = Gtk.Separator(orientation=Gtk.Orientation.VERTICAL)

        # === RIGHT COLUMN: Toolbar + Preview & Thumbnails + FIXED Export footer ===
        right_panel = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        right_panel.set_hexpand(True)
        right_panel.set_vexpand(True)

        right_content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        right_content.set_vexpand(True)
        right_content.set_hexpand(True)
        right_content.set_margin_top(10)
        right_content.set_margin_bottom(10)
        right_content.set_margin_start(14)
        right_content.set_margin_end(14)

        # Preview top toolbar: Page nav | Zoom | Page tools
        toolbar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)

        nav_group = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        nav_group.add_css_class("linked")
        self._btn_prev = Gtk.Button(icon_name="go-previous-symbolic", tooltip_text=tr("scan.prev_page"))
        self._btn_prev.connect("clicked", lambda _b: self._select_page(self._current_index - 1))
        self._btn_next = Gtk.Button(icon_name="go-next-symbolic", tooltip_text=tr("scan.next_page"))
        self._btn_next.connect("clicked", lambda _b: self._select_page(self._current_index + 1))
        nav_group.append(self._btn_prev)
        nav_group.append(self._btn_next)

        self._page_lbl = Gtk.Label(label=tr("scan.no_page"))
        self._page_lbl.add_css_class("heading")
        self._page_lbl.set_margin_start(6)
        self._page_lbl.set_margin_end(6)

        # Zoom controls
        zoom_group = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        zoom_group.add_css_class("linked")
        self._btn_zoom_out = Gtk.Button(icon_name="zoom-out-symbolic", tooltip_text=tr("scan.zoom_out"))
        self._btn_zoom_out.connect("clicked", lambda _b: self._step_zoom(-1))
        self._btn_zoom_fit = Gtk.Button(label=tr("scan.zoom_fit"), tooltip_text=tr("scan.zoom_fit_tooltip"))
        self._btn_zoom_fit.connect("clicked", lambda _b: self._set_zoom(0.0))
        self._btn_zoom_in = Gtk.Button(icon_name="zoom-in-symbolic", tooltip_text=tr("scan.zoom_in"))
        self._btn_zoom_in.connect("clicked", lambda _b: self._step_zoom(1))
        zoom_group.append(self._btn_zoom_out)
        zoom_group.append(self._btn_zoom_fit)
        zoom_group.append(self._btn_zoom_in)

        spacer = Gtk.Box()
        spacer.set_hexpand(True)

        self._btn_clean = Gtk.ToggleButton(label=tr("scan.clean_btn"))
        self._btn_clean.set_tooltip_text(tr("scan.clean_tooltip"))
        self._btn_clean.connect("toggled", self._on_toggle_clean_doc)

        self._btn_crop = Gtk.Button(label=tr("scan.crop_btn"))
        self._btn_crop.connect("clicked", self._on_open_crop)

        rot_group = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        rot_group.add_css_class("linked")
        self._btn_rot_l = Gtk.Button(icon_name="object-rotate-left-symbolic", tooltip_text=tr("scan.rotate_left"))
        self._btn_rot_l.connect("clicked", lambda _b: self._rotate_current(-90))
        self._btn_rot_r = Gtk.Button(icon_name="object-rotate-right-symbolic", tooltip_text=tr("scan.rotate_right"))
        self._btn_rot_r.connect("clicked", lambda _b: self._rotate_current(90))
        rot_group.append(self._btn_rot_l)
        rot_group.append(self._btn_rot_r)

        self._btn_copy_clip = Gtk.Button(icon_name="edit-copy-symbolic", tooltip_text=tr("scan.copy_clip_tooltip"))
        self._btn_copy_clip.connect("clicked", lambda _b: self.copy_current_page_to_clipboard())

        self._btn_del_page = Gtk.Button(icon_name="user-trash-symbolic", tooltip_text=tr("scan.delete_page"))
        self._btn_del_page.add_css_class("destructive-action")
        self._btn_del_page.connect("clicked", self._on_delete_page)

        self._btn_clear_all = Gtk.Button(
            icon_name="edit-clear-all-symbolic",
            tooltip_text=tr("scan.clear_all"),
        )
        self._btn_clear_all.connect("clicked", self._on_clear_all)

        for w in (
            nav_group,
            self._page_lbl,
            zoom_group,
            spacer,
            self._btn_clean,
            self._btn_crop,
            rot_group,
            self._btn_copy_clip,
            self._btn_del_page,
            self._btn_clear_all,
        ):
            toolbar.append(w)
        right_content.append(toolbar)

        # Preview area stack
        self._preview_stack = Gtk.Stack()
        self._preview_stack.set_vexpand(True)
        self._preview_stack.set_hexpand(True)

        self._empty_status = Adw.StatusPage(
            icon_name="scanner-symbolic",
            title=tr("scan.empty_title"),
            description=tr("scan.empty_desc"),
        )
        self._empty_scanner_lbl = Gtk.Label(label="")
        self._empty_scanner_lbl.add_css_class("compact-pill-summary")
        self._empty_scanner_lbl.add_css_class("dim-label")
        self._empty_scanner_lbl.set_halign(Gtk.Align.CENTER)
        self._empty_scanner_lbl.set_visible(False)
        self._empty_status.set_child(self._empty_scanner_lbl)
        self._preview_stack.add_named(self._empty_status, "empty")

        preview_container = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        preview_container.set_vexpand(True)
        preview_container.set_hexpand(True)

        preview_frame = Gtk.Frame()
        preview_frame.add_css_class("preview-frame")
        preview_frame.set_vexpand(True)
        preview_frame.set_hexpand(True)

        self._preview_mode_stack = Gtk.Stack()
        self._preview_mode_stack.set_vexpand(True)
        self._preview_mode_stack.set_hexpand(True)

        # Fit-to-window picture
        self._picture_fit = Gtk.Picture()
        self._picture_fit.set_can_shrink(True)
        self._picture_fit.set_content_fit(Gtk.ContentFit.CONTAIN)
        self._picture_fit.set_margin_top(8)
        self._picture_fit.set_margin_bottom(8)
        self._picture_fit.set_margin_start(8)
        self._picture_fit.set_margin_end(8)
        self._preview_mode_stack.add_named(self._picture_fit, "fit")

        # Zoomable scrolled picture
        zoom_scroll = Gtk.ScrolledWindow()
        zoom_scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        zoom_scroll.set_vexpand(True)
        zoom_scroll.set_hexpand(True)
        self._picture_zoom = Gtk.Picture()
        self._picture_zoom.set_can_shrink(False)
        self._picture_zoom.set_halign(Gtk.Align.CENTER)
        self._picture_zoom.set_valign(Gtk.Align.CENTER)
        zoom_scroll.set_child(self._picture_zoom)
        self._preview_mode_stack.add_named(zoom_scroll, "zoom")

        preview_frame.set_child(self._preview_mode_stack)
        preview_container.append(preview_frame)

        # Multi-page thumbnail strip + reorder controls
        self._thumb_bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self._thumb_bar.add_css_class("thumb-strip")
        self._thumb_bar.set_visible(False)

        thumb_scroll = Gtk.ScrolledWindow()
        thumb_scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.NEVER)
        thumb_scroll.set_hexpand(True)
        thumb_scroll.set_min_content_height(92)
        thumb_scroll.set_propagate_natural_height(True)

        self._thumb_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self._thumb_box.set_valign(Gtk.Align.CENTER)
        thumb_scroll.set_child(self._thumb_box)
        self._thumb_bar.append(thumb_scroll)

        self._reorder_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        self._reorder_box.add_css_class("linked")
        self._reorder_box.set_valign(Gtk.Align.CENTER)
        self._btn_move_l = Gtk.Button(icon_name="go-previous-symbolic", tooltip_text=tr("scan.move_left"))
        self._btn_move_l.connect("clicked", lambda _b: self._move_current_page(-1))
        self._btn_move_r = Gtk.Button(icon_name="go-next-symbolic", tooltip_text=tr("scan.move_right"))
        self._btn_move_r.connect("clicked", lambda _b: self._move_current_page(1))
        self._reorder_box.append(self._btn_move_l)
        self._reorder_box.append(self._btn_move_r)
        self._thumb_bar.append(self._reorder_box)

        preview_container.append(self._thumb_bar)
        self._preview_stack.add_named(preview_container, "preview")

        right_content.append(self._preview_stack)
        right_panel.append(right_content)

        # Fixed bottom Export footer (aligned with left Scan footer)
        right_panel.append(Gtk.Separator(orientation=Gtk.Orientation.HORIZONTAL))

        export_footer = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        export_footer.add_css_class("action-footer")

        self._export_info_lbl = Gtk.Label(label="", xalign=0)
        self._export_info_lbl.add_css_class("dim-label")
        self._export_info_lbl.set_hexpand(True)
        self._export_info_lbl.set_ellipsize(Pango.EllipsizeMode.END)
        export_footer.append(self._export_info_lbl)

        self._btn_copy = Gtk.Button()
        copy_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        copy_box.append(Gtk.Image.new_from_icon_name("document-print-symbolic"))
        copy_box.append(Gtk.Label(label=tr("scan.btn_photocopy")))
        self._btn_copy.set_child(copy_box)
        self._btn_copy.connect("clicked", self._on_photocopy)

        img_export_group = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        img_export_group.add_css_class("linked")
        self._btn_save_png = Gtk.Button(label=tr("scan.btn_export_png_short"), tooltip_text=tr("scan.btn_export_png"))
        self._btn_save_png.connect("clicked", lambda _b: self._open_save_dialog("PNG"))
        self._btn_save_jpg = Gtk.Button(label=tr("scan.btn_export_jpg_short"), tooltip_text=tr("scan.btn_export_jpg"))
        self._btn_save_jpg.connect("clicked", lambda _b: self._open_save_dialog("JPEG"))
        img_export_group.append(self._btn_save_png)
        img_export_group.append(self._btn_save_jpg)

        self._btn_save_pdf = Gtk.Button()
        self._btn_save_pdf.add_css_class("suggested-action")
        self._btn_save_pdf.add_css_class("pill")
        pdf_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        pdf_box.set_margin_start(8)
        pdf_box.set_margin_end(8)
        pdf_box.append(Gtk.Image.new_from_icon_name("document-save-symbolic"))
        pdf_box.append(Gtk.Label(label=tr("scan.btn_save_pdf")))
        self._btn_save_pdf.set_child(pdf_box)
        self._btn_save_pdf.connect("clicked", lambda _b: self.trigger_save_pdf())

        export_footer.append(self._btn_copy)
        export_footer.append(img_export_group)
        export_footer.append(self._btn_save_pdf)
        right_panel.append(export_footer)

        self.append(left_panel)
        self.append(sep)
        self.append(right_panel)

        self._refresh_profile_model(0)
        self._update_adjustments_subtitle()
        self._update_page_ui()

    def set_capabilities(self, caps: PrinterCapabilities) -> None:
        self._capabilities = caps

    def set_scanners(self, scanners: list[DiscoveredScanner], preferred_device: str = "") -> None:
        self._scanners = scanners
        if not scanners:
            self._combo_scanner.set_model(Gtk.StringList.new([tr("scan.no_scanner")]))
            self._combo_scanner.set_selected(0)
            self._combo_scanner.set_tooltip_text("")
            self._empty_scanner_lbl.set_visible(False)
            self._btn_scan.set_sensitive(False)
            return

        self._combo_scanner.set_model(Gtk.StringList.new([s.label for s in scanners]))
        selected = 0
        if preferred_device:
            matched = False
            for idx, s in enumerate(scanners):
                if s.device == preferred_device:
                    selected = idx
                    matched = True
                    break
            if not matched:
                pref_model = extract_scanner_model(preferred_device)
                if pref_model:
                    for idx, s in enumerate(scanners):
                        s_model = extract_scanner_model(s.device, s.label)
                        if s_model and (s_model == pref_model or pref_model in s_model or s_model in pref_model):
                            selected = idx
                            break
        self._combo_scanner.set_selected(selected)
        self._btn_scan.set_sensitive(not self._scanning)
        self._sync_scanner_hint()

    def _on_scanner_selection_changed(self, _combo: Adw.ComboRow, _pspec) -> None:
        self._sync_scanner_hint()

    def _sync_scanner_hint(self) -> None:
        scanner = self._current_scanner()
        if scanner is None:
            self._combo_scanner.set_tooltip_text("")
            self._empty_scanner_lbl.set_visible(False)
            return
        self._combo_scanner.set_tooltip_text(f"{scanner.label}\n{scanner.device}")
        self._empty_scanner_lbl.set_text(tr("scan.empty_scanner_hint", scanner=scanner.label))
        self._empty_scanner_lbl.set_visible(True)

    def apply_defaults(self, dpi: int, mode: str, page_format: str) -> None:
        for i, (_lbl, val, _tip) in enumerate(DPI_KEYS):
            if val == dpi:
                self._seg_dpi.set_selected(i)
                break
        for i, (_short, val, _tip) in enumerate(MODE_KEYS):
            if val == mode:
                self._seg_mode.set_selected(i)
                break
        if page_format in FORMAT_VALUES:
            self._combo_format.set_selected(FORMAT_VALUES.index(page_format))

    def _update_adjustments_subtitle(self) -> None:
        parts: list[str] = []
        b = int(self._spin_brightness.get_value())
        c = int(self._spin_contrast.get_value())
        if b != 0:
            parts.append(f"{tr('scan.brightness')} {b:+d}")
        if c != 0:
            parts.append(f"{tr('scan.contrast')} {c:+d}")
        if self._switch_ocr.get_visible() and self._switch_ocr.get_active():
            parts.append("OCR")
        self._adj_expander.set_subtitle(" • ".join(parts) if parts else tr("scan.adjustments_default"))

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
        for i, (_short, val, _tip) in enumerate(SOURCE_KEYS):
            if val == src:
                self._seg_source.set_selected(i)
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
        dpi = DPI_KEYS[self._seg_dpi.get_selected()][1]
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
                    "source": SOURCE_KEYS[self._seg_source.get_selected()][1],
                    "mode": MODE_KEYS[self._seg_mode.get_selected()][1],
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

    def _on_start_scan(self, _btn: Optional[Gtk.Button] = None) -> None:
        if self._scanning:
            return
        scanner = self._current_scanner()
        if scanner is None:
            self._on_error(tr("scan.toast_no_scanner"))
            return

        selected_source = SOURCE_KEYS[self._seg_source.get_selected()][1]
        is_manual_duplex = selected_source == "adf_duplex"
        scan_source = "adf" if is_manual_duplex else selected_source

        opts = ScanOptions(
            device=scanner.device,
            backend=scanner.backend,
            source=scan_source,
            mode=MODE_KEYS[self._seg_mode.get_selected()][1],
            dpi=DPI_KEYS[self._seg_dpi.get_selected()][1],
            page_format=FORMAT_VALUES[self._combo_format.get_selected()],
            brightness=int(self._spin_brightness.get_value()),
            contrast=int(self._spin_contrast.get_value()),
        )

        self._begin_scan_ui(tr("scan.status_duplex_fronts") if is_manual_duplex else tr("scan.status_connecting"))

        def on_status(msg: str) -> None:
            label = tr("scan.status_duplex_fronts") if is_manual_duplex and msg == tr("scan.status_adf") else msg
            GLib.idle_add(self._scan_status_lbl.set_text, label)

        def worker() -> None:
            try:
                new_pages = self._controller.scan(
                    opts,
                    on_status=on_status,
                    resolve_fallback=self._resolve_scanner_fallback,
                )

                def on_ok() -> None:
                    self._finish_scan_ui()
                    if is_manual_duplex:
                        self._prompt_duplex_backs(new_pages, opts)
                    else:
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
                    self._on_error(tr("scan.toast_error", error=err_msg))

                GLib.idle_add(on_err)

        threading.Thread(target=worker, daemon=True).start()

    def _resolve_scanner_fallback(self, failed_device: str) -> Optional[tuple[str, str]]:
        ip_hint = self._get_printer_ip() if self._get_printer_ip else None
        fresh = list_scanners(use_full_probe=True, printer_ip=ip_hint)
        replacement = pick_fallback_scanner(failed_device, fresh)
        if replacement is None:
            return None
        if self._on_scanners_refreshed:
            GLib.idle_add(self._on_scanners_refreshed, fresh, replacement.device)
        else:
            GLib.idle_add(self.set_scanners, fresh, replacement.device)
        return replacement.device, replacement.backend

    def _begin_scan_ui(self, status_text: str) -> None:
        self._scanning = True
        self._btn_scan.set_visible(False)
        self._btn_cancel.set_visible(True)
        self._scan_status_box.set_visible(True)
        self._scan_spinner.start()
        self._scan_status_lbl.set_text(status_text)

    def _prompt_duplex_backs(self, fronts: list[ScannedPage], opts: ScanOptions) -> None:
        root = self.get_root()
        parent = root if isinstance(root, Gtk.Window) else None

        def keep_fronts() -> None:
            start_idx = len(self._pages)
            self._pages.extend(fronts)
            self._select_page(start_idx)
            self._on_toast(tr("scan.toast_duplex_fronts_kept", count=len(fronts)))

        def scan_backs(reverse_backs: bool) -> None:
            # Refresh opts.device in case fallback updated the active scanner during Pass 1
            active_scanner = self._current_scanner()
            back_opts = ScanOptions(
                device=active_scanner.device if active_scanner else opts.device,
                backend=active_scanner.backend if active_scanner else opts.backend,
                source="adf",
                mode=opts.mode,
                dpi=opts.dpi,
                page_format=opts.page_format,
                brightness=opts.brightness,
                contrast=opts.contrast,
            )
            self._begin_scan_ui(tr("scan.status_duplex_backs"))

            def on_status(msg: str) -> None:
                label = tr("scan.status_duplex_backs") if msg == tr("scan.status_adf") else msg
                GLib.idle_add(self._scan_status_lbl.set_text, label)

            def worker() -> None:
                try:
                    backs = self._controller.scan(
                        back_opts,
                        on_status=on_status,
                        resolve_fallback=self._resolve_scanner_fallback,
                    )
                    assembled = interleave_duplex_pages(fronts, backs, reverse_backs=reverse_backs)

                    def on_ok() -> None:
                        self._finish_scan_ui()
                        start_idx = len(self._pages)
                        self._pages.extend(assembled)
                        self._select_page(start_idx)
                        self._on_toast(tr("scan.toast_duplex_done", count=len(assembled)))

                    GLib.idle_add(on_ok)
                except ScanCancelledError:
                    def on_cancelled() -> None:
                        self._finish_scan_ui()
                        keep_fronts()

                    GLib.idle_add(on_cancelled)
                except Exception as exc:
                    err_msg = str(exc)

                    def on_err() -> None:
                        self._finish_scan_ui()
                        # Preserve Pass 1 front pages so user work is never lost
                        start_idx = len(self._pages)
                        self._pages.extend(fronts)
                        self._select_page(start_idx)
                        self._on_error(tr("scan.toast_error", error=err_msg))

                    GLib.idle_add(on_err)

            threading.Thread(target=worker, daemon=True).start()

        dlg = ManualDuplexDialog(parent, len(fronts), on_scan_backs=scan_backs, on_keep_fronts=keep_fronts)
        dlg.present()

    def trigger_scan(self) -> None:
        if not self._scanning and self._scanners:
            self._on_start_scan()

    def trigger_save_pdf(self) -> None:
        if not self._pages:
            return
        root = self.get_root()
        parent = root if isinstance(root, Gtk.Window) else None
        ocr_tool = ocr_backend_available()
        default_ocr = bool(self._switch_ocr.get_visible() and self._switch_ocr.get_active())

        def on_confirm(preset: str, use_ocr: bool) -> None:
            self._last_pdf_preset = preset
            self._pending_pdf_opts = (preset, use_ocr)
            if self._switch_ocr.get_visible():
                self._switch_ocr.set_active(use_ocr)
            self._open_save_dialog("PDF")

        dlg = PdfExportDialog(
            parent=parent,
            default_preset=self._last_pdf_preset,
            default_ocr=default_ocr,
            ocr_tool=ocr_tool,
            on_confirm=on_confirm,
        )
        dlg.present()

    def trigger_photocopy(self) -> None:
        if self._pages:
            self._on_photocopy(self._btn_copy)

    def zoom_in(self) -> None:
        if self._pages:
            self._step_zoom(1)

    def zoom_out(self) -> None:
        if self._pages:
            self._step_zoom(-1)

    def zoom_fit(self) -> None:
        if self._pages:
            self._set_zoom(0.0)

    def copy_current_page_to_clipboard(self) -> None:
        if not (0 <= self._current_index < len(self._pages)):
            return
        page = self._pages[self._current_index]
        display = Gdk.Display.get_default()
        if display is None:
            return
        try:
            tex = Gdk.Texture.new_from_filename(str(page.path))
            display.get_clipboard().set_texture(tex)
            self._on_toast(tr("scan.toast_copied_clipboard"))
        except Exception as exc:
            self._on_error(str(exc))

    def _on_toggle_clean_doc(self, btn: Gtk.ToggleButton) -> None:
        if self._syncing_clean_btn:
            return
        if not (0 <= self._current_index < len(self._pages)):
            return
        page = self._pages[self._current_index]
        try:
            applied = toggle_clean_document(page)
            self._update_page_ui()
            self._on_toast(tr("scan.clean_applied") if applied else tr("scan.clean_reverted"))
        except Exception as exc:
            self._syncing_clean_btn = True
            btn.set_active(page.enhanced)
            self._syncing_clean_btn = False
            self._on_error(tr("scan.clean_error", error=exc))

    def _finish_scan_ui(self) -> None:
        self._scanning = False
        self._scan_spinner.stop()
        self._scan_status_box.set_visible(False)
        self._btn_cancel.set_visible(False)
        self._btn_scan.set_visible(True)
        self._btn_scan.set_sensitive(bool(self._scanners))

    def _on_cancel_scan(self, _btn: Gtk.Button) -> None:
        self._scan_status_lbl.set_text(tr("scan.status_cancelling"))
        self._controller.cancel()

    # --- Zoom & Page navigation ---
    def _set_zoom(self, zoom: float) -> None:
        self._zoom = zoom
        self._render_active_preview()

    def _step_zoom(self, direction: int) -> None:
        if self._zoom == 0.0:
            self._zoom = 1.25 if direction > 0 else 0.75
        else:
            closest_idx = min(range(len(ZOOM_STEPS)), key=lambda i: abs(ZOOM_STEPS[i] - self._zoom))
            next_idx = max(0, min(len(ZOOM_STEPS) - 1, closest_idx + direction))
            self._zoom = ZOOM_STEPS[next_idx]
        self._render_active_preview()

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

    def _rebuild_thumbnails(self) -> None:
        while child := self._thumb_box.get_first_child():
            self._thumb_box.remove(child)

        if not self._pages:
            self._thumb_bar.set_visible(False)
            return

        self._thumb_bar.set_visible(True)
        self._reorder_box.set_visible(len(self._pages) >= 2)

        for idx, page in enumerate(self._pages):
            btn = Gtk.Button()
            btn.add_css_class("thumb-btn")
            if idx == self._current_index:
                btn.add_css_class("thumb-active")

            vbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            try:
                pb = GdkPixbuf.Pixbuf.new_from_file_at_scale(str(page.path), 54, 68, True)
                pic = Gtk.Picture.new_for_pixbuf(pb)
                pic.set_size_request(54, 68)
                pic.set_can_shrink(True)
                pic.set_content_fit(Gtk.ContentFit.CONTAIN)
                vbox.append(pic)
            except Exception:
                ico = Gtk.Image.new_from_icon_name("image-x-generic-symbolic")
                ico.set_pixel_size(36)
                vbox.append(ico)

            num_lbl = Gtk.Label(label=str(idx + 1))
            num_lbl.add_css_class("caption")
            num_lbl.add_css_class("numeric")
            vbox.append(num_lbl)

            btn.set_child(vbox)
            btn.connect("clicked", lambda _b, i=idx: self._select_page(i))
            self._thumb_box.append(btn)

    def _render_active_preview(self) -> None:
        has_pages = bool(self._pages) and 0 <= self._current_index < len(self._pages)
        if not has_pages:
            self._btn_zoom_fit.set_label(tr("scan.zoom_fit"))
            return

        page = self._pages[self._current_index]
        try:
            if self._zoom == 0.0:
                tex = Gdk.Texture.new_from_filename(str(page.path))
                self._picture_fit.set_paintable(tex)
                self._preview_mode_stack.set_visible_child_name("fit")
                self._btn_zoom_fit.set_label(tr("scan.zoom_fit"))
            else:
                pb = GdkPixbuf.Pixbuf.new_from_file(str(page.path))
                # Base visual width ~560px at 100% so 300 DPI scans don't blow up to 2500px
                pw, ph = pb.get_width(), pb.get_height()
                base_scale = min(1.0, 560.0 / max(1, pw))
                target_w = max(80, int(pw * base_scale * self._zoom))
                target_h = max(80, int(ph * base_scale * self._zoom))
                scaled = pb.scale_simple(target_w, target_h, GdkPixbuf.InterpType.BILINEAR)
                if scaled is not None:
                    self._picture_zoom.set_pixbuf(scaled)
                    self._picture_zoom.set_size_request(target_w, target_h)
                self._preview_mode_stack.set_visible_child_name("zoom")
                self._btn_zoom_fit.set_label(f"{int(self._zoom * 100)} %")
            self._preview_stack.set_visible_child_name("preview")
        except Exception as exc:
            self._on_error(tr("scan.toast_preview_error", error=exc))

    def _update_page_ui(self) -> None:
        total = len(self._pages)
        has_pages = total > 0 and 0 <= self._current_index < total

        self._btn_prev.set_sensitive(has_pages and self._current_index > 0)
        self._btn_next.set_sensitive(has_pages and self._current_index < total - 1)
        self._btn_move_l.set_sensitive(has_pages and self._current_index > 0)
        self._btn_move_r.set_sensitive(has_pages and self._current_index < total - 1)
        self._btn_zoom_out.set_sensitive(has_pages)
        self._btn_zoom_fit.set_sensitive(has_pages)
        self._btn_zoom_in.set_sensitive(has_pages)
        self._btn_clean.set_sensitive(has_pages)
        self._btn_crop.set_sensitive(has_pages)
        self._btn_rot_l.set_sensitive(has_pages)
        self._btn_rot_r.set_sensitive(has_pages)
        self._btn_copy_clip.set_sensitive(has_pages)
        self._btn_del_page.set_sensitive(has_pages)
        self._btn_clear_all.set_sensitive(has_pages)
        self._btn_save_pdf.set_sensitive(has_pages)
        self._btn_save_png.set_sensitive(has_pages)
        self._btn_save_jpg.set_sensitive(has_pages)
        self._btn_copy.set_sensitive(has_pages)

        self._syncing_clean_btn = True
        self._btn_clean.set_active(bool(has_pages and self._pages[self._current_index].enhanced))
        self._syncing_clean_btn = False

        if not has_pages:
            self._page_lbl.set_text(tr("scan.no_page"))
            self._export_info_lbl.set_text("")
            self._preview_stack.set_visible_child_name("empty")
            self._picture_fit.set_paintable(None)
            self._rebuild_thumbnails()
            return

        self._page_lbl.set_text(tr("scan.page_counter", current=self._current_index + 1, total=total))
        active_dpi = self._pages[self._current_index].dpi or 300
        self._export_info_lbl.set_text(tr("scan.footer_pages", count=total, dpi=active_dpi))
        self._render_active_preview()
        self._rebuild_thumbnails()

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
                self._on_error(tr("scan.crop_error", error=exc))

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
            self._on_error(tr("scan.toast_rotate_error", error=exc))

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
        self._zoom = 0.0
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
        pdf_preset, use_ocr = self._pending_pdf_opts
        lang = get_language()

        def worker() -> None:
            try:
                if fmt == "PDF":
                    out = dest if dest.suffix.lower() == ".pdf" else dest.with_suffix(".pdf")
                    export_pages_pdf(
                        pages_copy,
                        out,
                        enable_ocr=use_ocr,
                        ui_lang=lang,
                        pdf_preset=pdf_preset,
                    )
                    size_str = format_file_size(out.stat().st_size)
                    msg = tr("scan.toast_pdf_saved_size", name=out.name, size=size_str)
                    folder_uri = out.parent.as_uri()
                else:
                    saved = export_pages_images(pages_copy, dest, fmt=fmt)
                    msg = tr("scan.toast_images_saved", count=len(saved), name=saved[0].name)
                    folder_uri = saved[0].parent.as_uri()

                def open_folder() -> None:
                    Gio.AppInfo.launch_default_for_uri(folder_uri, None)

                GLib.idle_add(self._on_toast, msg, tr("toast.open_folder"), open_folder)
            except Exception as exc:
                GLib.idle_add(self._on_error, tr("scan.toast_save_error", error=exc))

        threading.Thread(target=worker, daemon=True).start()

    def _on_photocopy(self, _btn: Gtk.Button) -> None:
        printer_name = self._get_printer_name()
        if not printer_name:
            self._on_error(tr("scan.toast_no_copy_printer"))
            return
        if not self._pages:
            return

        root = self.get_root()
        default_mono = MODE_KEYS[self._seg_mode.get_selected()][1] in ("gray", "bw")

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
                    GLib.idle_add(self._on_error, tr("scan.toast_copy_error", error=exc))

            threading.Thread(target=worker, daemon=True).start()

        if isinstance(root, Gtk.Window):
            dlg = PhotocopyDialog(root, len(self._pages), self._capabilities, default_mono, on_confirm=run_copy)
            dlg.present()
        else:
            run_copy(1, "monochrome" if default_mono else "color", "one-sided", False)
