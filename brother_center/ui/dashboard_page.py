"""Dashboard tab: compact 2-column control center with quick actions, supplies, SNMP KPIs, and CUPS queue."""

from __future__ import annotations

import threading
from typing import Callable, Optional

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gio, GLib, Gtk, Pango

from brother_center.i18n import tr
from brother_center.ipp_client import PrinterStatus, TonerInfo, format_uptime, translate_reason
from brother_center.printer import (
    PrintJob,
    PrinterCapabilities,
    cancel_job,
    list_jobs,
    pause_printer,
    print_test_page,
    resume_printer,
)
from brother_center.snmp_client import MaintenanceSupply, SnmpMaintenanceInfo


class TonerBarRow(Gtk.Box):
    """Compact colored progress bar for a single toner / ink cartridge."""

    def __init__(self, toner: TonerInfo) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        self.add_css_class("toner-card")

        header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        dot = Gtk.Box()
        dot.set_size_request(11, 11)
        dot.set_valign(Gtk.Align.CENTER)
        dot.add_css_class("toner-dot")
        dot.add_css_class(self._css_class_for(toner.code))

        name_lbl = Gtk.Label(label=toner.label, xalign=0)
        name_lbl.add_css_class("heading")
        name_lbl.set_hexpand(True)
        name_lbl.set_ellipsize(Pango.EllipsizeMode.END)

        pct_text = f"{toner.level} %" if toner.level >= 0 else tr("dashboard.level_unknown")
        pct_lbl = Gtk.Label(label=pct_text, xalign=1)
        pct_lbl.add_css_class("numeric")
        if toner.is_low:
            pct_lbl.add_css_class("error")
        else:
            pct_lbl.add_css_class("heading")

        header.append(dot)
        header.append(name_lbl)
        if toner.is_low:
            warn = Gtk.Label(label=tr("dashboard.toner_low"))
            warn.add_css_class("status-pill")
            warn.add_css_class("pill-warning")
            header.append(warn)
        header.append(pct_lbl)

        bar = Gtk.ProgressBar()
        bar.set_fraction(max(0.0, min(1.0, toner.level / 100.0)) if toner.level >= 0 else 0.0)
        bar.add_css_class("toner-bar")
        bar.add_css_class(self._css_class_for(toner.code))

        self.append(header)
        self.append(bar)

    @staticmethod
    def _css_class_for(code: str) -> str:
        c = code.upper().strip()
        if c in ("BK", "BLACK", "K"):
            return "toner-bk"
        if c in ("C", "CYAN"):
            return "toner-c"
        if c in ("M", "MAGENTA"):
            return "toner-m"
        if c in ("Y", "YELLOW"):
            return "toner-y"
        return "toner-bk"


class MaintenanceSupplyRow(Gtk.Box):
    """Compact progress/status row for an RFC 3805 maintenance unit (drum, belt, fuser, waste box)."""

    def __init__(self, item: MaintenanceSupply) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=3)
        self.add_css_class("toner-card")

        top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        lbl = Gtk.Label(label=item.description, xalign=0)
        lbl.set_hexpand(True)
        lbl.set_ellipsize(Pango.EllipsizeMode.END)
        lbl.set_tooltip_text(item.description)

        if item.percent >= 0:
            val_text = f"{item.percent} %"
            if item.remaining is not None and item.max_capacity:
                self.set_tooltip_text(
                    tr("dashboard.maint_remaining", pct=item.percent, rem=item.remaining, max=item.max_capacity)
                )
        else:
            val_text = tr("dashboard.maint_ok") if item.status_ok else tr("dashboard.maint_replace")

        val_lbl = Gtk.Label(label=val_text, xalign=1)
        val_lbl.add_css_class("numeric")
        val_lbl.add_css_class("caption")
        if not item.status_ok:
            val_lbl.add_css_class("error")
        else:
            val_lbl.add_css_class("dim-label")

        top.append(lbl)
        top.append(val_lbl)
        self.append(top)

        if item.percent >= 0:
            bar = Gtk.ProgressBar()
            bar.set_fraction(max(0.0, min(1.0, item.percent / 100.0)))
            bar.add_css_class("maint-bar")
            if not item.status_ok or item.percent <= 15:
                bar.add_css_class("maint-low")
            self.append(bar)


class DashboardPage(Gtk.ScrolledWindow):
    """Compact 2-column control center: hero quick actions, supplies, SNMP KPIs, maintenance, and queue."""

    def __init__(
        self,
        on_refresh: Callable[[], None],
        on_toast: Callable[[str], None],
        get_printer_name: Callable[[], str],
        get_printer_ip: Callable[[], Optional[str]],
        on_navigate: Optional[Callable[[str], None]] = None,
        on_error: Optional[Callable[[str], None]] = None,
    ) -> None:
        super().__init__()
        self.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self._on_refresh = on_refresh
        self._on_toast = on_toast
        self._on_error = on_error or on_toast
        self._on_navigate = on_navigate
        self._get_printer_name = get_printer_name
        self._get_printer_ip = get_printer_ip
        self._current_status: Optional[PrinterStatus] = None
        self._capabilities: PrinterCapabilities = PrinterCapabilities()
        self._show_completed = False

        clamp = Adw.Clamp(maximum_size=1180, tightening_threshold=760)
        clamp.set_margin_top(14)
        clamp.set_margin_bottom(18)
        clamp.set_margin_start(16)
        clamp.set_margin_end(16)

        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
        clamp.set_child(root)
        self.set_child(clamp)

        # --- Hero identity & quick action bar ---
        hero = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        hero.add_css_class("card")
        hero.add_css_class("hero-card")

        top_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=14)

        self._icon_stack = Gtk.Stack()
        self._icon_stack.set_size_request(48, 48)
        self._icon_stack.set_valign(Gtk.Align.CENTER)
        fallback_ico = Gtk.Image.new_from_icon_name("printer-symbolic")
        fallback_ico.set_pixel_size(40)
        fallback_ico.add_css_class("accent")
        self._icon_stack.add_named(fallback_ico, "symbolic")

        self._printer_pic = Gtk.Picture()
        self._printer_pic.set_size_request(48, 48)
        self._printer_pic.set_can_shrink(True)
        self._printer_pic.set_content_fit(Gtk.ContentFit.CONTAIN)
        self._icon_stack.add_named(self._printer_pic, "photo")
        self._icon_stack.set_visible_child_name("symbolic")

        title_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        title_box.set_hexpand(True)
        self._model_lbl = Gtk.Label(label=tr("dashboard.searching_printer"), xalign=0)
        self._model_lbl.add_css_class("title-2")
        self._model_lbl.set_ellipsize(Pango.EllipsizeMode.END)
        self._meta_lbl = Gtk.Label(label=tr("dashboard.querying_network"), xalign=0)
        self._meta_lbl.add_css_class("dim-label")
        self._meta_lbl.add_css_class("caption")
        self._meta_lbl.set_ellipsize(Pango.EllipsizeMode.END)
        title_box.append(self._model_lbl)
        title_box.append(self._meta_lbl)

        self._status_pill = Gtk.Label(label=tr("dashboard.connecting"))
        self._status_pill.set_valign(Gtk.Align.CENTER)
        self._status_pill.add_css_class("status-pill")
        self._status_pill.add_css_class("pill-neutral")

        top_row.append(self._icon_stack)
        top_row.append(title_box)
        top_row.append(self._status_pill)
        hero.append(top_row)

        self._alert_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self._alert_box.set_visible(False)
        self._alert_lbl = Gtk.Label(label="", xalign=0)
        self._alert_lbl.set_wrap(True)
        self._alert_lbl.add_css_class("warning")
        self._alert_box.append(Gtk.Image.new_from_icon_name("dialog-warning-symbolic"))
        self._alert_box.append(self._alert_lbl)
        hero.append(self._alert_box)

        # Quick actions row: primary task shortcuts left, printer utilities right
        actions_bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)

        btn_quick_print = self._make_action_btn(
            tr("dashboard.quick_print"),
            "document-print-symbolic",
            lambda _b: self._navigate("print"),
        )
        btn_quick_print.add_css_class("suggested-action")

        btn_quick_scan = self._make_action_btn(
            tr("dashboard.quick_scan"),
            "scanner-symbolic",
            lambda _b: self._navigate("scan"),
        )

        actions_bar.append(btn_quick_print)
        actions_bar.append(btn_quick_scan)

        spacer = Gtk.Box()
        spacer.set_hexpand(True)
        actions_bar.append(spacer)

        self._btn_test = self._make_action_btn(
            tr("dashboard.btn_test_page_color"),
            "preferences-color-symbolic",
            self._handle_test_page,
        )
        self._btn_pause = self._make_action_btn(
            tr("dashboard.btn_pause"),
            "media-playback-pause-symbolic",
            self._handle_toggle_pause,
        )
        self._btn_web = self._make_action_btn(
            tr("dashboard.btn_web_ui"),
            "web-browser-symbolic",
            self._handle_open_web,
        )
        self._btn_cups = Gtk.Button(
            icon_name="preferences-system-symbolic",
            tooltip_text=tr("dashboard.btn_cups"),
        )
        self._btn_cups.connect("clicked", self._handle_open_cups)

        for btn in (self._btn_test, self._btn_pause, self._btn_web, self._btn_cups):
            actions_bar.append(btn)

        hero.append(actions_bar)
        root.append(hero)

        # --- 2-column main control center ---
        columns = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=16)
        columns.set_homogeneous(True)
        root.append(columns)

        # === LEFT COLUMN: Supply levels + SNMP maintenance units ===
        left_col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
        left_col.set_hexpand(True)
        columns.append(left_col)

        # Supplies panel
        toner_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        toner_header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        toner_title = Gtk.Label(label=tr("dashboard.supplies_title"), xalign=0)
        toner_title.add_css_class("title-4")
        toner_title.set_hexpand(True)
        self._toner_source_lbl = Gtk.Label(label="", xalign=1)
        self._toner_source_lbl.add_css_class("dim-label")
        self._toner_source_lbl.add_css_class("caption")
        self._toner_source_lbl.set_ellipsize(Pango.EllipsizeMode.END)
        toner_header.append(toner_title)
        toner_header.append(self._toner_source_lbl)
        toner_box.append(toner_header)

        self._toner_grid = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self._toner_grid.add_css_class("card")
        self._toner_grid.add_css_class("toners-panel")
        self._toner_placeholder = Gtk.Label(label=tr("dashboard.supplies_loading"))
        self._toner_placeholder.add_css_class("dim-label")
        self._toner_placeholder.set_margin_top(10)
        self._toner_placeholder.set_margin_bottom(10)
        self._toner_grid.append(self._toner_placeholder)
        toner_box.append(self._toner_grid)
        left_col.append(toner_box)

        # Optional SNMP maintenance units card (hidden if unavailable)
        self._maint_units_section = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self._maint_units_section.set_visible(False)

        maint_units_title = Gtk.Label(label=tr("dashboard.maint_units_title"), xalign=0)
        maint_units_title.add_css_class("title-4")
        self._maint_units_section.append(maint_units_title)

        self._maint_supplies_grid = Gtk.Grid()
        self._maint_supplies_grid.set_column_spacing(16)
        self._maint_supplies_grid.set_row_spacing(8)
        self._maint_supplies_grid.set_column_homogeneous(True)
        self._maint_supplies_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self._maint_supplies_card.add_css_class("card")
        self._maint_supplies_card.add_css_class("toners-panel")
        self._maint_supplies_card.append(self._maint_supplies_grid)
        self._maint_units_section.append(self._maint_supplies_card)
        left_col.append(self._maint_units_section)

        # === RIGHT COLUMN: Machine KPIs (pages / trays / serial) + Print queue ===
        right_col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
        right_col.set_hexpand(True)
        columns.append(right_col)

        # Optional KPI row (pages printed + paper trays)
        self._kpi_section = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self._kpi_section.set_visible(False)

        self._kpi_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        self._kpi_row.set_homogeneous(True)

        # Pages printed tile
        self._kpi_pages_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        self._kpi_pages_card.add_css_class("card")
        self._kpi_pages_card.add_css_class("kpi-tile")
        pages_cap = Gtk.Label(label=tr("dashboard.kpi_pages"), xalign=0)
        pages_cap.add_css_class("dim-label")
        pages_cap.add_css_class("caption")
        self._kpi_pages_val = Gtk.Label(label="—", xalign=0)
        self._kpi_pages_val.add_css_class("kpi-value")
        self._kpi_pages_val.add_css_class("numeric")
        self._kpi_serial_lbl = Gtk.Label(label="", xalign=0)
        self._kpi_serial_lbl.add_css_class("dim-label")
        self._kpi_serial_lbl.add_css_class("caption")
        self._kpi_serial_lbl.set_selectable(True)
        self._kpi_serial_lbl.set_visible(False)
        self._kpi_pages_card.append(pages_cap)
        self._kpi_pages_card.append(self._kpi_pages_val)
        self._kpi_pages_card.append(self._kpi_serial_lbl)
        self._kpi_row.append(self._kpi_pages_card)

        # Paper trays tile
        self._kpi_trays_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        self._kpi_trays_card.add_css_class("card")
        self._kpi_trays_card.add_css_class("kpi-tile")
        trays_cap = Gtk.Label(label=tr("dashboard.kpi_trays"), xalign=0)
        trays_cap.add_css_class("dim-label")
        trays_cap.add_css_class("caption")
        self._kpi_trays_val = Gtk.Label(label="", xalign=0)
        self._kpi_trays_val.set_wrap(True)
        self._kpi_trays_val.add_css_class("heading")
        self._kpi_trays_card.append(trays_cap)
        self._kpi_trays_card.append(self._kpi_trays_val)
        self._kpi_row.append(self._kpi_trays_card)

        self._kpi_section.append(self._kpi_row)
        right_col.append(self._kpi_section)

        # Print queue section
        queue_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        queue_header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        queue_title = Gtk.Label(label=tr("dashboard.queue_title"), xalign=0)
        queue_title.add_css_class("title-4")
        queue_title.set_hexpand(True)

        self._chk_completed = Gtk.CheckButton(label=tr("dashboard.show_history"))
        self._chk_completed.connect("toggled", self._on_toggle_completed)
        queue_header.append(queue_title)
        queue_header.append(self._chk_completed)
        queue_box.append(queue_header)

        self._jobs_group = Adw.PreferencesGroup()
        self._job_rows: list[Gtk.Widget] = []
        queue_box.append(self._jobs_group)
        right_col.append(queue_box)
        self._render_jobs([])

    def _navigate(self, tab_name: str) -> None:
        if self._on_navigate:
            self._on_navigate(tab_name)

    def _make_action_btn(self, label: str, icon_name: str, callback: Callable[[Gtk.Button], None]) -> Gtk.Button:
        btn = Gtk.Button()
        box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        box.append(Gtk.Image.new_from_icon_name(icon_name))
        box.append(Gtk.Label(label=label))
        btn.set_child(box)
        btn.connect("clicked", callback)
        return btn

    def set_capabilities(self, caps: PrinterCapabilities) -> None:
        self._capabilities = caps
        box = self._btn_test.get_child()
        if isinstance(box, Gtk.Box):
            first = box.get_first_child()
            lbl = first.get_next_sibling() if first else None
            if isinstance(lbl, Gtk.Label):
                lbl.set_text(tr("dashboard.btn_test_page_color") if caps.color_supported else tr("dashboard.btn_test_page"))

    def set_loading(self, loading: bool) -> None:
        self._btn_test.set_sensitive(not loading and bool(self._current_status and self._current_status.printer_name))

    def update_status(
        self,
        status: PrinterStatus,
        jobs: list[PrintJob],
        snmp: Optional[SnmpMaintenanceInfo] = None,
    ) -> None:
        self._current_status = status

        if status.icon_path and status.icon_path.is_file():
            try:
                self._printer_pic.set_paintable(Gdk.Texture.new_from_filename(str(status.icon_path)))
                self._icon_stack.set_visible_child_name("photo")
            except Exception:
                self._icon_stack.set_visible_child_name("symbolic")
        else:
            self._icon_stack.set_visible_child_name("symbolic")

        self._model_lbl.set_text(status.model or status.printer_name or tr("printer.default_model"))
        ip_str = status.ip or tr("dashboard.ip_not_detected")
        cups_str = status.printer_name or tr("dashboard.not_in_cups")
        uptime_str = (
            tr("dashboard.uptime_suffix", uptime=format_uptime(status.uptime_seconds))
            if status.uptime_seconds is not None
            else ""
        )
        self._meta_lbl.set_text(tr("dashboard.meta_line", cups=cups_str, ip=ip_str, uptime=uptime_str))

        for cls in ("pill-ok", "pill-sleep", "pill-warning", "pill-error", "pill-neutral"):
            self._status_pill.remove_css_class(cls)
        self._status_pill.set_text(status.state_label)
        low_lbl = status.state_label.lower()
        if not status.online:
            self._status_pill.add_css_class("pill-error")
        elif status.state == "processing":
            self._status_pill.add_css_class("pill-warning")
        elif any(k in low_lbl for k in ("veille", "sleep", "reposo", "ruhezustand", "standby")):
            self._status_pill.add_css_class("pill-sleep")
        elif status.state == "stopped":
            self._status_pill.add_css_class("pill-error")
        else:
            self._status_pill.add_css_class("pill-ok")

        paused = status.state == "stopped"
        box = self._btn_pause.get_child()
        if isinstance(box, Gtk.Box):
            child = box.get_first_child()
            if isinstance(child, Gtk.Image):
                child.set_from_icon_name("media-playback-start-symbolic" if paused else "media-playback-pause-symbolic")
            lbl = child.get_next_sibling() if child else None
            if isinstance(lbl, Gtk.Label):
                lbl.set_text(tr("dashboard.btn_resume") if paused else tr("dashboard.btn_pause"))

        self._btn_web.set_sensitive(bool(status.web_url or status.supply_url))
        self._btn_test.set_sensitive(bool(status.printer_name))
        self._btn_pause.set_sensitive(bool(status.printer_name))

        alerts = [translate_reason(r) for r in status.state_reasons]
        if status.error:
            alerts.append(status.error)
        if alerts:
            self._alert_lbl.set_text(" • ".join(alerts))
            self._alert_box.set_visible(True)
        else:
            self._alert_box.set_visible(False)

        if status.source == "ipp_direct":
            self._toner_source_lbl.set_text(tr("dashboard.source_ipp_direct"))
        elif status.source == "cups_cache":
            self._toner_source_lbl.set_text(tr("dashboard.source_cups_cache"))
        else:
            self._toner_source_lbl.set_text(tr("dashboard.source_offline"))

        while child := self._toner_grid.get_first_child():
            self._toner_grid.remove(child)

        if status.toners:
            for toner in status.toners:
                self._toner_grid.append(TonerBarRow(toner))
        else:
            empty = Gtk.Label(label=tr("dashboard.supplies_empty"))
            empty.add_css_class("dim-label")
            empty.set_margin_top(10)
            empty.set_margin_bottom(10)
            self._toner_grid.append(empty)

        self._render_maintenance(status, snmp)
        self._render_jobs(jobs)

    def _render_maintenance(self, status: PrinterStatus, snmp: Optional[SnmpMaintenanceInfo]) -> None:
        while child := self._maint_supplies_grid.get_first_child():
            self._maint_supplies_grid.remove(child)

        has_snmp = bool(snmp and snmp.available)
        has_pages = bool(has_snmp and snmp is not None and (snmp.total_pages is not None or snmp.serial_number))
        has_trays = bool(status.input_trays)

        # KPI cards (right column top)
        if has_pages and snmp is not None:
            if snmp.total_pages is not None:
                self._kpi_pages_val.set_text(f"{snmp.total_pages:,}".replace(",", " "))
            else:
                self._kpi_pages_val.set_text("—")
            if snmp.serial_number:
                self._kpi_serial_lbl.set_text(f"{tr('dashboard.serial_number')}: {snmp.serial_number}")
                self._kpi_serial_lbl.set_visible(True)
            else:
                self._kpi_serial_lbl.set_visible(False)
            self._kpi_pages_card.set_visible(True)
        else:
            self._kpi_pages_card.set_visible(False)

        if has_trays:
            tray_lines: list[str] = []
            for t in status.input_trays:
                part = t.name
                if t.max_capacity:
                    part += f" ({t.max_capacity})"
                if t.is_empty:
                    part += f" — {tr('dashboard.tray_empty')}"
                tray_lines.append(part)
            self._kpi_trays_val.set_text("\n".join(tray_lines))
            self._kpi_trays_card.set_visible(True)
        else:
            self._kpi_trays_card.set_visible(False)

        self._kpi_section.set_visible(has_pages or has_trays)

        # Maintenance units (left column below toners, compact 2-column grid)
        if has_snmp and snmp is not None and snmp.supplies:
            for idx, item in enumerate(snmp.supplies):
                col = idx % 2
                row = idx // 2
                self._maint_supplies_grid.attach(MaintenanceSupplyRow(item), col, row, 1, 1)
            self._maint_units_section.set_visible(True)
        else:
            self._maint_units_section.set_visible(False)

    def _render_jobs(self, jobs: list[PrintJob]) -> None:
        for row in self._job_rows:
            self._jobs_group.remove(row)
        self._job_rows.clear()

        if not jobs:
            row = Adw.ActionRow(
                title=tr("dashboard.no_jobs_title"),
                subtitle=tr("dashboard.no_jobs_recent") if self._show_completed else tr("dashboard.no_jobs_empty"),
            )
            row.add_prefix(Gtk.Image.new_from_icon_name("emblem-ok-symbolic"))
            self._jobs_group.add(row)
            self._job_rows.append(row)
            return

        for job in jobs:
            sub = f"#{job.job_id} • {job.state_label}"
            if job.size_kb:
                sub += f" • {job.size_kb} {tr('unit.kb')}"
            if job.created_at:
                sub += f" • {job.created_at}"
            row = Adw.ActionRow()
            row.set_use_markup(False)
            row.set_title(job.title)
            row.set_subtitle(sub)
            row.add_prefix(Gtk.Image.new_from_icon_name("document-print-symbolic"))
            if job.state in (3, 4, 5, 6):
                cancel_btn = Gtk.Button(icon_name="process-stop-symbolic", tooltip_text=tr("dashboard.cancel_job_tooltip"))
                cancel_btn.set_valign(Gtk.Align.CENTER)
                cancel_btn.add_css_class("flat")
                cancel_btn.add_css_class("destructive-action")
                cancel_btn.connect("clicked", self._handle_cancel_job, job.job_id)
                row.add_suffix(cancel_btn)
            self._jobs_group.add(row)
            self._job_rows.append(row)

    def wants_completed_jobs(self) -> bool:
        return self._show_completed

    def _on_toggle_completed(self, chk: Gtk.CheckButton) -> None:
        self._show_completed = chk.get_active()
        self._refresh_jobs_only()

    def _refresh_jobs_only(self) -> None:
        printer_name = self._get_printer_name()
        include = self._show_completed

        def worker() -> None:
            jobs = list_jobs(printer_name, include_completed=include)
            GLib.idle_add(self._render_jobs, jobs)

        threading.Thread(target=worker, daemon=True).start()

    def _handle_refresh_clicked(self, _btn: Gtk.Button) -> None:
        self._on_refresh()

    def _handle_open_web(self, _btn: Gtk.Button) -> None:
        url = None
        if self._current_status:
            url = self._current_status.supply_url or self._current_status.web_url
        if not url and self._get_printer_ip():
            url = f"http://{self._get_printer_ip()}/"
        if url:
            Gio.AppInfo.launch_default_for_uri(url, None)

    def _handle_open_cups(self, _btn: Gtk.Button) -> None:
        printer_name = self._get_printer_name()
        url = f"http://localhost:631/printers/{printer_name}" if printer_name else "http://localhost:631/printers/"
        Gio.AppInfo.launch_default_for_uri(url, None)

    def _handle_test_page(self, _btn: Gtk.Button) -> None:
        printer_name = self._get_printer_name()
        ip = self._get_printer_ip()
        if not printer_name:
            self._on_error(tr("dashboard.toast_no_cups"))
            return

        color_ok = self._capabilities.color_supported

        def worker() -> None:
            try:
                job_id = print_test_page(printer_name, ip=ip, color_supported=color_ok)
                GLib.idle_add(self._on_toast, tr("dashboard.toast_test_sent", job_id=job_id))
                GLib.idle_add(self._on_refresh)
            except Exception as exc:
                GLib.idle_add(self._on_error, tr("dashboard.toast_print_error", error=exc))

        threading.Thread(target=worker, daemon=True).start()

    def _handle_toggle_pause(self, _btn: Gtk.Button) -> None:
        printer_name = self._get_printer_name()
        if not printer_name:
            return
        is_paused = bool(self._current_status and self._current_status.state == "stopped")

        def worker() -> None:
            try:
                if is_paused:
                    resume_printer(printer_name)
                    msg = tr("dashboard.toast_resumed")
                else:
                    pause_printer(printer_name)
                    msg = tr("dashboard.toast_paused")
                GLib.idle_add(self._on_toast, msg)
                GLib.idle_add(self._on_refresh)
            except Exception as exc:
                GLib.idle_add(self._on_error, tr("dashboard.toast_cups_denied", error=exc))

        threading.Thread(target=worker, daemon=True).start()

    def _handle_cancel_job(self, _btn: Gtk.Button, job_id: int) -> None:
        def worker() -> None:
            try:
                cancel_job(job_id)
                GLib.idle_add(self._on_toast, tr("dashboard.toast_job_cancelled", job_id=job_id))
                GLib.idle_add(self._refresh_jobs_only)
            except Exception as exc:
                GLib.idle_add(self._on_error, tr("dashboard.toast_job_cancel_error", job_id=job_id, error=exc))

        threading.Thread(target=worker, daemon=True).start()
