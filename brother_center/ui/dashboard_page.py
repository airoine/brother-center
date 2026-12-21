"""Dashboard tab: printer identity/icon, supplies, optional RFC 3805 SNMP maintenance, and CUPS queue."""

from __future__ import annotations

import threading
from typing import Callable, Optional

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gio, GLib, Gtk

from brother_center.i18n import tr
from brother_center.ipp_client import PrinterStatus, TonerInfo, format_uptime, translate_reason
from brother_center.printer import PrintJob, PrinterCapabilities, cancel_job, list_jobs, pause_printer, print_test_page, resume_printer
from brother_center.snmp_client import MaintenanceSupply, SnmpMaintenanceInfo


class TonerBarRow(Gtk.Box):
    """Colored progress bar for a single toner / ink cartridge."""

    def __init__(self, toner: TonerInfo) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.add_css_class("toner-card")

        header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        dot = Gtk.Box()
        dot.set_size_request(14, 14)
        dot.set_valign(Gtk.Align.CENTER)
        dot.add_css_class("toner-dot")
        dot.add_css_class(self._css_class_for(toner.code))

        name_lbl = Gtk.Label(label=toner.label, xalign=0)
        name_lbl.add_css_class("heading")
        name_lbl.set_hexpand(True)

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
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        self.add_css_class("toner-card")

        top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        lbl = Gtk.Label(label=item.description, xalign=0)
        lbl.set_hexpand(True)

        if item.percent >= 0 and item.remaining is not None and item.max_capacity:
            val_text = tr("dashboard.maint_remaining", pct=item.percent, rem=item.remaining, max=item.max_capacity)
        elif item.percent >= 0:
            val_text = f"{item.percent} %"
        else:
            val_text = tr("dashboard.maint_ok") if item.status_ok else tr("dashboard.maint_replace")

        val_lbl = Gtk.Label(label=val_text, xalign=1)
        val_lbl.add_css_class("numeric")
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
            self.append(bar)


class DashboardPage(Gtk.ScrolledWindow):
    """Main dashboard: printer identity, supplies, optional SNMP maintenance, and CUPS queue."""

    def __init__(
        self,
        on_refresh: Callable[[], None],
        on_toast: Callable[[str], None],
        get_printer_name: Callable[[], str],
        get_printer_ip: Callable[[], Optional[str]],
    ) -> None:
        super().__init__()
        self.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        self._on_refresh = on_refresh
        self._on_toast = on_toast
        self._get_printer_name = get_printer_name
        self._get_printer_ip = get_printer_ip
        self._current_status: Optional[PrinterStatus] = None
        self._capabilities: PrinterCapabilities = PrinterCapabilities()
        self._show_completed = False

        clamp = Adw.Clamp(maximum_size=880, tightening_threshold=600)
        clamp.set_margin_top(20)
        clamp.set_margin_bottom(28)
        clamp.set_margin_start(16)
        clamp.set_margin_end(16)

        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=20)
        clamp.set_child(root)
        self.set_child(clamp)

        # --- Printer hero card ---
        hero = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        hero.add_css_class("card")
        hero.add_css_class("hero-card")

        top_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=14)

        # Real printer icon from IPP printer-icons when available, fallback to symbolic icon
        self._icon_stack = Gtk.Stack()
        self._icon_stack.set_size_request(56, 56)
        self._icon_stack.set_valign(Gtk.Align.CENTER)
        fallback_ico = Gtk.Image.new_from_icon_name("printer-symbolic")
        fallback_ico.set_pixel_size(48)
        fallback_ico.add_css_class("accent")
        self._icon_stack.add_named(fallback_ico, "symbolic")

        self._printer_pic = Gtk.Picture()
        self._printer_pic.set_size_request(56, 56)
        self._printer_pic.set_can_shrink(True)
        self._printer_pic.set_content_fit(Gtk.ContentFit.CONTAIN)
        self._icon_stack.add_named(self._printer_pic, "photo")
        self._icon_stack.set_visible_child_name("symbolic")

        title_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        title_box.set_hexpand(True)
        self._model_lbl = Gtk.Label(label=tr("dashboard.searching_printer"), xalign=0)
        self._model_lbl.add_css_class("title-2")
        self._meta_lbl = Gtk.Label(label=tr("dashboard.querying_network"), xalign=0)
        self._meta_lbl.add_css_class("dim-label")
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

        actions = Gtk.FlowBox()
        actions.set_selection_mode(Gtk.SelectionMode.NONE)
        actions.set_column_spacing(8)
        actions.set_row_spacing(8)
        actions.set_homogeneous(False)
        actions.set_max_children_per_line(6)

        self._btn_refresh = self._make_action_btn(tr("dashboard.btn_refresh"), "view-refresh-symbolic", self._handle_refresh_clicked)
        self._btn_web = self._make_action_btn(tr("dashboard.btn_web_ui"), "web-browser-symbolic", self._handle_open_web)
        self._btn_test = self._make_action_btn(tr("dashboard.btn_test_page_color"), "document-print-symbolic", self._handle_test_page)
        self._btn_pause = self._make_action_btn(tr("dashboard.btn_pause"), "media-playback-pause-symbolic", self._handle_toggle_pause)
        self._btn_cups = self._make_action_btn(tr("dashboard.btn_cups"), "preferences-system-symbolic", self._handle_open_cups)

        for btn in (self._btn_refresh, self._btn_web, self._btn_test, self._btn_pause, self._btn_cups):
            actions.append(btn)

        hero.append(actions)
        root.append(hero)

        # --- Supply levels section ---
        toner_header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        toner_title = Gtk.Label(label=tr("dashboard.supplies_title"), xalign=0)
        toner_title.add_css_class("title-4")
        toner_title.set_hexpand(True)
        self._toner_source_lbl = Gtk.Label(label="", xalign=1)
        self._toner_source_lbl.add_css_class("dim-label")
        self._toner_source_lbl.add_css_class("caption")
        toner_header.append(toner_title)
        toner_header.append(self._toner_source_lbl)
        root.append(toner_header)

        self._toner_grid = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        self._toner_grid.add_css_class("card")
        self._toner_grid.add_css_class("toners-panel")
        self._toner_placeholder = Gtk.Label(label=tr("dashboard.supplies_loading"))
        self._toner_placeholder.add_css_class("dim-label")
        self._toner_placeholder.set_margin_top(12)
        self._toner_placeholder.set_margin_bottom(12)
        self._toner_grid.append(self._toner_placeholder)
        root.append(self._toner_grid)

        # --- Optional Counters & Maintenance section (RFC 3805 SNMP + IPP trays) ---
        # Hidden automatically if the printer doesn't expose SNMP or tray info.
        self._maint_section = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        self._maint_section.set_visible(False)

        maint_title = Gtk.Label(label=tr("dashboard.maint_title"), xalign=0)
        maint_title.add_css_class("title-4")
        self._maint_section.append(maint_title)

        self._maint_group = Adw.PreferencesGroup()
        self._maint_rows: list[Gtk.Widget] = []
        self._maint_section.append(self._maint_group)

        self._maint_supplies_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self._maint_supplies_card.add_css_class("card")
        self._maint_supplies_card.add_css_class("toners-panel")
        self._maint_supplies_card.set_visible(False)
        self._maint_section.append(self._maint_supplies_card)

        root.append(self._maint_section)

        # --- Print queue section ---
        queue_header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        queue_title = Gtk.Label(label=tr("dashboard.queue_title"), xalign=0)
        queue_title.add_css_class("title-4")
        queue_title.set_hexpand(True)

        self._chk_completed = Gtk.CheckButton(label=tr("dashboard.show_history"))
        self._chk_completed.connect("toggled", self._on_toggle_completed)
        queue_header.append(queue_title)
        queue_header.append(self._chk_completed)
        root.append(queue_header)

        self._jobs_group = Adw.PreferencesGroup()
        self._job_rows: list[Gtk.Widget] = []
        root.append(self._jobs_group)
        self._render_jobs([])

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
        self._btn_refresh.set_sensitive(not loading)

    def update_status(
        self,
        status: PrinterStatus,
        jobs: list[PrintJob],
        snmp: Optional[SnmpMaintenanceInfo] = None,
    ) -> None:
        self._current_status = status

        # Real printer icon if fetched via IPP printer-icons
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
            empty.set_margin_top(12)
            empty.set_margin_bottom(12)
            self._toner_grid.append(empty)

        self._render_maintenance(status, snmp)
        self._render_jobs(jobs)

    def _render_maintenance(self, status: PrinterStatus, snmp: Optional[SnmpMaintenanceInfo]) -> None:
        for row in self._maint_rows:
            self._maint_group.remove(row)
        self._maint_rows.clear()
        while child := self._maint_supplies_card.get_first_child():
            self._maint_supplies_card.remove(child)

        has_snmp = bool(snmp and snmp.available)
        has_trays = bool(status.input_trays)
        if not has_snmp and not has_trays:
            self._maint_section.set_visible(False)
            return

        if has_snmp and snmp is not None:
            if snmp.total_pages is not None:
                row = Adw.ActionRow(title=tr("dashboard.total_pages"))
                val = Gtk.Label(label=f"{snmp.total_pages:,}".replace(",", " "))
                val.add_css_class("heading")
                val.add_css_class("numeric")
                row.add_suffix(val)
                self._maint_group.add(row)
                self._maint_rows.append(row)

            if snmp.serial_number:
                row = Adw.ActionRow(title=tr("dashboard.serial_number"))
                val = Gtk.Label(label=snmp.serial_number)
                val.add_css_class("dim-label")
                val.set_selectable(True)
                row.add_suffix(val)
                self._maint_group.add(row)
                self._maint_rows.append(row)

        if has_trays:
            tray_parts: list[str] = []
            for t in status.input_trays:
                part = t.name
                if t.max_capacity:
                    part += f" ({t.max_capacity})"
                if t.is_empty:
                    part += f" — {tr('dashboard.tray_empty')}"
                tray_parts.append(part)
            row = Adw.ActionRow(title=tr("dashboard.trays_label"), subtitle=" • ".join(tray_parts))
            self._maint_group.add(row)
            self._maint_rows.append(row)

        if has_snmp and snmp is not None and snmp.supplies:
            for item in snmp.supplies:
                self._maint_supplies_card.append(MaintenanceSupplyRow(item))
            self._maint_supplies_card.set_visible(True)
        else:
            self._maint_supplies_card.set_visible(False)

        self._maint_group.set_visible(bool(self._maint_rows))
        self._maint_section.set_visible(bool(self._maint_rows) or self._maint_supplies_card.get_visible())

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
            row = Adw.ActionRow(title=job.title, subtitle=sub)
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
            self._on_toast(tr("dashboard.toast_no_cups"))
            return

        color_ok = self._capabilities.color_supported

        def worker() -> None:
            try:
                job_id = print_test_page(printer_name, ip=ip, color_supported=color_ok)
                GLib.idle_add(self._on_toast, tr("dashboard.toast_test_sent", job_id=job_id))
                GLib.idle_add(self._on_refresh)
            except Exception as exc:
                GLib.idle_add(self._on_toast, tr("dashboard.toast_print_error", error=exc))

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
                GLib.idle_add(self._on_toast, tr("dashboard.toast_cups_denied", error=exc))

        threading.Thread(target=worker, daemon=True).start()

    def _handle_cancel_job(self, _btn: Gtk.Button, job_id: int) -> None:
        def worker() -> None:
            try:
                cancel_job(job_id)
                GLib.idle_add(self._on_toast, tr("dashboard.toast_job_cancelled", job_id=job_id))
                GLib.idle_add(self._refresh_jobs_only)
            except Exception as exc:
                GLib.idle_add(self._on_toast, tr("dashboard.toast_job_cancel_error", job_id=job_id, error=exc))

        threading.Thread(target=worker, daemon=True).start()
