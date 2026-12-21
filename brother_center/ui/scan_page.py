"""Onglet Scanner : numérisation Vitre / ADF multi-pages, aperçu, rotation, export PDF/PNG/JPG et photocopie."""

from __future__ import annotations

import datetime
import tempfile
import threading
from pathlib import Path
from typing import Callable, Optional

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gio, GLib, Gtk

from brother_center.discovery import DiscoveredScanner
from brother_center.printer import PrintOptions, print_file
from brother_center.scanner import (
    ScanCancelledError,
    ScannedPage,
    ScanOptions,
    ScannerController,
    export_pages_images,
    export_pages_pdf,
    rotate_page_image,
)


SOURCE_CHOICES = [
    ("Vitre d'exposition (1 page)", "flatbed"),
    ("Chargeur automatique ADF (multi-pages)", "adf"),
]

MODE_CHOICES = [
    ("Couleur", "color"),
    ("Niveaux de gris", "gray"),
    ("Noir & Blanc (document texte)", "bw"),
]

DPI_CHOICES = [
    ("100 DPI (rapide)", 100),
    ("200 DPI (standard)", 200),
    ("300 DPI (recommandé)", 300),
    ("600 DPI (haute qualité)", 600),
]

FORMAT_CHOICES = ["A4", "A5", "Letter", "Complet"]


class ScanPage(Gtk.Box):
    """Espace de numérisation complet avec panneau de réglages et prévisualisation multi-pages."""

    def __init__(
        self,
        get_printer_name: Callable[[], str],
        get_default_save_dir: Callable[[], str],
        on_rediscover_scanners: Callable[[], None],
        on_toast: Callable[[str], None],
    ) -> None:
        super().__init__(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        self._get_printer_name = get_printer_name
        self._get_default_save_dir = get_default_save_dir
        self._on_rediscover_scanners = on_rediscover_scanners
        self._on_toast = on_toast

        self._controller = ScannerController()
        self._scanners: list[DiscoveredScanner] = []
        self._pages: list[ScannedPage] = []
        self._current_index: int = -1
        self._scanning = False

        # --- Colonne gauche : réglages du scanner ---
        sidebar_scroll = Gtk.ScrolledWindow()
        sidebar_scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        sidebar_scroll.set_size_request(340, -1)
        sidebar_scroll.add_css_class("scan-sidebar")

        sidebar = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
        sidebar.set_margin_top(16)
        sidebar.set_margin_bottom(16)
        sidebar.set_margin_start(14)
        sidebar.set_margin_end(14)
        sidebar_scroll.set_child(sidebar)

        # Sélection du scanner
        dev_group = Adw.PreferencesGroup(title="Scanner")
        self._combo_scanner = Adw.ComboRow(title="Périphérique")
        self._combo_scanner.set_model(Gtk.StringList.new(["Recherche en cours..."]))
        dev_group.add(self._combo_scanner)

        btn_rescan_dev = Gtk.Button(label="Rechercher les scanners")
        btn_rescan_dev.set_margin_top(6)
        btn_rescan_dev.connect("clicked", lambda _b: self._on_rediscover_scanners())
        dev_group.add(btn_rescan_dev)
        sidebar.append(dev_group)

        # Réglages
        cfg_group = Adw.PreferencesGroup(title="Réglages de numérisation")

        self._combo_source = Adw.ComboRow(title="Source")
        self._combo_source.set_model(Gtk.StringList.new([s[0] for s in SOURCE_CHOICES]))
        cfg_group.add(self._combo_source)

        self._combo_mode = Adw.ComboRow(title="Couleur")
        self._combo_mode.set_model(Gtk.StringList.new([m[0] for m in MODE_CHOICES]))
        cfg_group.add(self._combo_mode)

        self._combo_dpi = Adw.ComboRow(title="Résolution")
        self._combo_dpi.set_model(Gtk.StringList.new([d[0] for d in DPI_CHOICES]))
        self._combo_dpi.set_selected(2)  # 300 DPI
        cfg_group.add(self._combo_dpi)

        self._combo_format = Adw.ComboRow(title="Format")
        self._combo_format.set_model(Gtk.StringList.new(FORMAT_CHOICES))
        cfg_group.add(self._combo_format)

        self._spin_brightness = Adw.SpinRow.new_with_range(-50, 50, 5)
        self._spin_brightness.set_title("Luminosité (%)")
        self._spin_brightness.set_value(0)
        cfg_group.add(self._spin_brightness)

        self._spin_contrast = Adw.SpinRow.new_with_range(-50, 50, 5)
        self._spin_contrast.set_title("Contraste (%)")
        self._spin_contrast.set_value(0)
        cfg_group.add(self._spin_contrast)

        sidebar.append(cfg_group)

        # Boutons lancer / annuler
        self._btn_scan = Gtk.Button()
        self._btn_scan.add_css_class("suggested-action")
        self._btn_scan.add_css_class("pill")
        scan_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        scan_box.set_halign(Gtk.Align.CENTER)
        scan_box.set_margin_top(6)
        scan_box.set_margin_bottom(6)
        scan_box.append(Gtk.Image.new_from_icon_name("scanner-symbolic"))
        scan_box.append(Gtk.Label(label="Numériser"))
        self._btn_scan.set_child(scan_box)
        self._btn_scan.connect("clicked", self._on_start_scan)
        sidebar.append(self._btn_scan)

        self._btn_cancel = Gtk.Button(label="Annuler la numérisation")
        self._btn_cancel.add_css_class("destructive-action")
        self._btn_cancel.set_visible(False)
        self._btn_cancel.connect("clicked", self._on_cancel_scan)
        sidebar.append(self._btn_cancel)

        self._scan_status_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self._scan_status_box.set_visible(False)
        self._scan_spinner = Gtk.Spinner()
        self._scan_status_lbl = Gtk.Label(label="Numérisation en cours...", xalign=0)
        self._scan_status_lbl.set_wrap(True)
        self._scan_status_lbl.add_css_class("dim-label")
        self._scan_status_box.append(self._scan_spinner)
        self._scan_status_box.append(self._scan_status_lbl)
        sidebar.append(self._scan_status_box)

        sep = Gtk.Separator(orientation=Gtk.Orientation.VERTICAL)

        # --- Colonne droite : aperçu + actions multi-pages + export ---
        right = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        right.set_hexpand(True)
        right.set_vexpand(True)
        right.set_margin_top(12)
        right.set_margin_bottom(12)
        right.set_margin_start(14)
        right.set_margin_end(14)

        # Barre d'outils page courante
        toolbar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)

        self._btn_prev = Gtk.Button(icon_name="go-previous-symbolic", tooltip_text="Page précédente")
        self._btn_prev.connect("clicked", lambda _b: self._select_page(self._current_index - 1))

        self._page_lbl = Gtk.Label(label="Aucune page")
        self._page_lbl.add_css_class("heading")
        self._page_lbl.set_margin_start(6)
        self._page_lbl.set_margin_end(6)

        self._btn_next = Gtk.Button(icon_name="go-next-symbolic", tooltip_text="Page suivante")
        self._btn_next.connect("clicked", lambda _b: self._select_page(self._current_index + 1))

        spacer = Gtk.Box()
        spacer.set_hexpand(True)

        self._btn_rot_l = Gtk.Button(icon_name="object-rotate-left-symbolic", tooltip_text="Pivoter de 90° à gauche")
        self._btn_rot_l.connect("clicked", lambda _b: self._rotate_current(-90))

        self._btn_rot_r = Gtk.Button(icon_name="object-rotate-right-symbolic", tooltip_text="Pivoter de 90° à droite")
        self._btn_rot_r.connect("clicked", lambda _b: self._rotate_current(90))

        self._btn_del_page = Gtk.Button(icon_name="user-trash-symbolic", tooltip_text="Supprimer cette page")
        self._btn_del_page.add_css_class("destructive-action")
        self._btn_del_page.connect("clicked", self._on_delete_page)

        self._btn_clear_all = Gtk.Button(label="Tout effacer")
        self._btn_clear_all.connect("clicked", self._on_clear_all)

        for w in (
            self._btn_prev,
            self._page_lbl,
            self._btn_next,
            spacer,
            self._btn_rot_l,
            self._btn_rot_r,
            self._btn_del_page,
            self._btn_clear_all,
        ):
            toolbar.append(w)
        right.append(toolbar)

        # Zone d'aperçu centrale (Stack vide / image)
        self._preview_stack = Gtk.Stack()
        self._preview_stack.set_vexpand(True)
        self._preview_stack.set_hexpand(True)

        empty_status = Adw.StatusPage(
            icon_name="scanner-symbolic",
            title="Prêt à numériser",
            description="Placez un document sur la vitre ou dans le chargeur automatique (ADF), puis cliquez sur « Numériser ». Vous pouvez accumuler plusieurs pages avant d'exporter en PDF ou de photocopier.",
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

        # Barre d'export et photocopie
        export_bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        export_bar.set_halign(Gtk.Align.END)

        self._btn_copy = Gtk.Button()
        copy_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        copy_box.append(Gtk.Image.new_from_icon_name("document-print-symbolic"))
        copy_box.append(Gtk.Label(label="Photocopier"))
        self._btn_copy.set_child(copy_box)
        self._btn_copy.connect("clicked", self._on_photocopy)

        self._btn_save_png = Gtk.Button(label="Exporter PNG")
        self._btn_save_png.connect("clicked", lambda _b: self._open_save_dialog("PNG"))

        self._btn_save_jpg = Gtk.Button(label="Exporter JPEG")
        self._btn_save_jpg.connect("clicked", lambda _b: self._open_save_dialog("JPEG"))

        self._btn_save_pdf = Gtk.Button()
        self._btn_save_pdf.add_css_class("suggested-action")
        pdf_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        pdf_box.append(Gtk.Image.new_from_icon_name("document-save-symbolic"))
        pdf_box.append(Gtk.Label(label="Enregistrer en PDF"))
        self._btn_save_pdf.set_child(pdf_box)
        self._btn_save_pdf.connect("clicked", lambda _b: self._open_save_dialog("PDF"))

        for btn in (self._btn_copy, self._btn_save_png, self._btn_save_jpg, self._btn_save_pdf):
            export_bar.append(btn)
        right.append(export_bar)

        self.append(sidebar_scroll)
        self.append(sep)
        self.append(right)

        self._update_page_ui()

    def set_scanners(self, scanners: list[DiscoveredScanner], preferred_device: str = "") -> None:
        self._scanners = scanners
        if not scanners:
            self._combo_scanner.set_model(Gtk.StringList.new(["Aucun scanner détecté"]))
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
        for i, (_, val) in enumerate(DPI_CHOICES):
            if val == dpi:
                self._combo_dpi.set_selected(i)
                break
        for i, (_, val) in enumerate(MODE_CHOICES):
            if val == mode:
                self._combo_mode.set_selected(i)
                break
        if page_format in FORMAT_CHOICES:
            self._combo_format.set_selected(FORMAT_CHOICES.index(page_format))

    def cleanup(self) -> None:
        self._controller.cancel()
        self._controller.cleanup()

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
            self._on_toast("Aucun scanner détecté.")
            return

        opts = ScanOptions(
            device=scanner.device,
            backend=scanner.backend,
            source=SOURCE_CHOICES[self._combo_source.get_selected()][1],
            mode=MODE_CHOICES[self._combo_mode.get_selected()][1],
            dpi=DPI_CHOICES[self._combo_dpi.get_selected()][1],
            page_format=FORMAT_CHOICES[self._combo_format.get_selected()],
            brightness=int(self._spin_brightness.get_value()),
            contrast=int(self._spin_contrast.get_value()),
        )

        self._scanning = True
        self._btn_scan.set_sensitive(False)
        self._btn_cancel.set_visible(True)
        self._scan_status_box.set_visible(True)
        self._scan_spinner.start()
        self._scan_status_lbl.set_text("Connexion au scanner...")

        def on_status(msg: str) -> None:
            GLib.idle_add(self._scan_status_lbl.set_text, msg)

        def worker() -> None:
            try:
                new_pages = self._controller.scan(opts, on_status=on_status)

                def on_ok() -> None:
                    self._finish_scan_ui()
                    self._pages.extend(new_pages)
                    self._select_page(len(self._pages) - 1)
                    self._on_toast(f"{len(new_pages)} page(s) numérisée(s) avec succès.")

                GLib.idle_add(on_ok)
            except ScanCancelledError:
                def on_cancelled() -> None:
                    self._finish_scan_ui()
                    self._on_toast("Numérisation annulée.")

                GLib.idle_add(on_cancelled)
            except Exception as exc:
                err_msg = str(exc)

                def on_err() -> None:
                    self._finish_scan_ui()
                    self._on_toast(f"Erreur scanner : {err_msg}")

                GLib.idle_add(on_err)

        threading.Thread(target=worker, daemon=True).start()

    def _finish_scan_ui(self) -> None:
        self._scanning = False
        self._scan_spinner.stop()
        self._scan_status_box.set_visible(False)
        self._btn_cancel.set_visible(False)
        self._btn_scan.set_sensitive(bool(self._scanners))

    def _on_cancel_scan(self, _btn: Gtk.Button) -> None:
        self._scan_status_lbl.set_text("Annulation en cours...")
        self._controller.cancel()

    def _select_page(self, index: int) -> None:
        if not self._pages:
            self._current_index = -1
        else:
            self._current_index = max(0, min(len(self._pages) - 1, index))
        self._update_page_ui()

    def _update_page_ui(self) -> None:
        total = len(self._pages)
        has_pages = total > 0 and 0 <= self._current_index < total

        self._btn_prev.set_sensitive(has_pages and self._current_index > 0)
        self._btn_next.set_sensitive(has_pages and self._current_index < total - 1)
        self._btn_rot_l.set_sensitive(has_pages)
        self._btn_rot_r.set_sensitive(has_pages)
        self._btn_del_page.set_sensitive(has_pages)
        self._btn_clear_all.set_sensitive(has_pages)
        self._btn_save_pdf.set_sensitive(has_pages)
        self._btn_save_png.set_sensitive(has_pages)
        self._btn_save_jpg.set_sensitive(has_pages)
        self._btn_copy.set_sensitive(has_pages)

        if not has_pages:
            self._page_lbl.set_text("Aucune page")
            self._preview_stack.set_visible_child_name("empty")
            self._picture.set_paintable(None)
            return

        self._page_lbl.set_text(f"Page {self._current_index + 1} / {total}")
        page = self._pages[self._current_index]
        try:
            tex = Gdk.Texture.new_from_filename(str(page.path))
            self._picture.set_paintable(tex)
            self._preview_stack.set_visible_child_name("preview")
        except Exception as exc:
            self._on_toast(f"Impossible d'afficher l'aperçu : {exc}")

    def _rotate_current(self, delta: int) -> None:
        if not (0 <= self._current_index < len(self._pages)):
            return
        page = self._pages[self._current_index]
        try:
            rotate_page_image(page, delta)
            self._update_page_ui()
        except Exception as exc:
            self._on_toast(f"Erreur de rotation : {exc}")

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
        dialog = Gtk.FileDialog(title=f"Enregistrer la numérisation ({fmt})")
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

        def worker() -> None:
            try:
                if fmt == "PDF":
                    if dest.suffix.lower() != ".pdf":
                        out = dest.with_suffix(".pdf")
                    else:
                        out = dest
                    export_pages_pdf(pages_copy, out)
                    msg = f"PDF enregistré : {out.name}"
                else:
                    saved = export_pages_images(pages_copy, dest, fmt=fmt)
                    msg = f"{len(saved)} image(s) enregistrée(s) ({saved[0].name})."
                GLib.idle_add(self._on_toast, msg)
            except Exception as exc:
                GLib.idle_add(self._on_toast, f"Erreur d'enregistrement : {exc}")

        threading.Thread(target=worker, daemon=True).start()

    def _on_photocopy(self, _btn: Gtk.Button) -> None:
        printer_name = self._get_printer_name()
        if not printer_name:
            self._on_toast("Aucune imprimante CUPS disponible pour la photocopie.")
            return
        if not self._pages:
            return

        pages_copy = list(self._pages)
        color_mode = "monochrome" if MODE_CHOICES[self._combo_mode.get_selected()][1] in ("gray", "bw") else "color"

        def worker() -> None:
            try:
                tmp_pdf = Path(tempfile.gettempdir()) / "brother_center_photocopy.pdf"
                export_pages_pdf(pages_copy, tmp_pdf)
                job_id = print_file(
                    printer_name,
                    str(tmp_pdf),
                    PrintOptions(copies=1, color_mode=color_mode),
                    title="Photocopie Brother Center",
                )
                GLib.idle_add(self._on_toast, f"Photocopie envoyée à {printer_name} (travail #{job_id}).")
            except Exception as exc:
                GLib.idle_add(self._on_toast, f"Erreur de photocopie : {exc}")

        threading.Thread(target=worker, daemon=True).start()
