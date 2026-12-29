"""Numérisation via SANE (scanimage) — compatible AirScan/eSCL, brscan3/4/5 et scanners génériques."""

from __future__ import annotations

import shutil
import subprocess
import tempfile
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Callable, Optional

from PIL import Image, ImageEnhance

from brother_center.i18n import tr


PAGE_FORMATS_MM: dict[str, tuple[float, float]] = {
    "A4": (210.0, 296.9),
    "A5": (148.0, 210.0),
    "Letter": (215.9, 279.4),
    "Complet": (215.9, 296.9),
}


@dataclass
class ScanOptions:
    device: str
    backend: str = "airscan"        # "airscan", "airscan_wsd", "escl", "brother5", "brother4", "brother3", "other"
    source: str = "flatbed"         # "flatbed" ou "adf"
    mode: str = "color"             # "color", "gray", "bw"
    dpi: int = 300
    page_format: str = "A4"
    brightness: int = 0             # -50..50
    contrast: int = 0               # -50..50


@dataclass
class ScannedPage:
    path: Path
    dpi: int
    rotation: int = 0               # 0, 90, 180, 270


class ScanCancelledError(Exception):
    pass


def _is_brother_driver(opts: ScanOptions) -> bool:
    return opts.backend in ("brother5", "brother4", "brother3") or opts.device.startswith(
        ("brother5:", "brother4:", "brother3:")
    )


def is_stale_device_open_error(stderr: str) -> bool:
    """Détecte un échec d'ouverture SANE lié à une URI éphémère ou obsolète (ex: airscan:w1:...)."""
    low = (stderr or "").lower()
    if "open of device" not in low:
        return False
    return any(
        needle in low
        for needle in (
            "invalid argument",
            "no such device",
            "not found",
            "error during device i/o",
        )
    )


class ScannerController:
    """Pilote scanimage avec prise en charge de l'annulation et du chargeur ADF."""

    def __init__(self) -> None:
        self._proc: Optional[subprocess.Popen[str]] = None
        self._cancelled = False
        self._work_dir = Path(tempfile.mkdtemp(prefix="brother-center-scan-"))
        self._counter = 0

    def cancel(self) -> None:
        self._cancelled = True
        proc = self._proc
        if proc and proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=2)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass

    def cleanup(self) -> None:
        shutil.rmtree(self._work_dir, ignore_errors=True)

    def _build_command(self, opts: ScanOptions, output_template: Path, is_batch: bool) -> list[str]:
        if not shutil.which("scanimage"):
            raise RuntimeError(tr("scan.err_no_scanimage"))

        cmd = ["scanimage", "-d", opts.device, "--format=png", "--resolution", str(opts.dpi)]

        if _is_brother_driver(opts):
            mode_map = {
                "color": "24bit Color[Fast]",
                "gray": "True Gray",
                "bw": "Black & White",
            }
            cmd.extend(["--mode", mode_map.get(opts.mode, "24bit Color[Fast]")])
            source_val = "Automatic Document Feeder(left aligned)" if opts.source == "adf" else "FlatBed"
            cmd.extend(["--source", source_val])
        elif opts.backend in ("airscan", "airscan_wsd", "escl") or opts.device.startswith(("airscan:", "escl:")):
            # airscan / eSCL supporte Color et Gray (bw est post-traité via Pillow si demandé)
            mode_val = "Gray" if opts.mode in ("gray", "bw") else "Color"
            cmd.extend(["--mode", mode_val])
            source_val = "ADF" if opts.source == "adf" else "Flatbed"
            cmd.extend(["--source", source_val])
        else:
            # Backend SANE générique
            mode_val = "Gray" if opts.mode in ("gray", "bw") else "Color"
            cmd.extend(["--mode", mode_val])
            if opts.source == "adf":
                cmd.extend(["--source", "ADF"])

        # Géométrie
        w_mm, h_mm = PAGE_FORMATS_MM.get(opts.page_format, PAGE_FORMATS_MM["A4"])
        cmd.extend(["-l", "0", "-t", "0", "-x", f"{w_mm:.1f}", "-y", f"{h_mm:.1f}"])

        if is_batch:
            cmd.extend([f"--batch={output_template}", "--batch-start=1"])
        else:
            cmd.extend(["-o", str(output_template)])

        return cmd

    def _post_process(self, path: Path, opts: ScanOptions) -> None:
        """Applique luminosité, contraste ou seuillage Noir & Blanc si demandé."""
        need_bw = opts.mode == "bw" and not _is_brother_driver(opts)
        if opts.brightness == 0 and opts.contrast == 0 and not need_bw:
            return
        with Image.open(path) as img:
            work = img.convert("RGB")
            if opts.brightness != 0:
                factor = max(0.2, 1.0 + (opts.brightness / 100.0))
                work = ImageEnhance.Brightness(work).enhance(factor)
            if opts.contrast != 0:
                factor = max(0.2, 1.0 + (opts.contrast / 100.0))
                work = ImageEnhance.Contrast(work).enhance(factor)
            if need_bw:
                work = work.convert("L").point(lambda p: 255 if p > 165 else 0, mode="1").convert("L")
            work.save(path, "PNG")

    def _run_scanimage(self, cmd: list[str]) -> tuple[int, str]:
        self._proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            encoding="utf-8",
            errors="replace",
        )
        _, stderr = self._proc.communicate()
        rc = self._proc.returncode
        self._proc = None
        return rc, stderr or ""

    def scan(
        self,
        opts: ScanOptions,
        on_status: Optional[Callable[[str], None]] = None,
        resolve_fallback: Optional[Callable[[str], Optional[tuple[str, str]]]] = None,
    ) -> list[ScannedPage]:
        """Lance une numérisation (1 page sur vitre ou multi-pages via ADF).

        En cas d'échec d'ouverture sur un périphérique éphémère (ex: airscan:w1:...),
        tente une re-détection automatique via ``resolve_fallback`` puis relance une fois.
        """
        self._cancelled = False
        self._counter += 1
        batch_dir = self._work_dir / f"run_{self._counter}"
        batch_dir.mkdir(parents=True, exist_ok=True)

        is_batch = opts.source == "adf"
        target = batch_dir / ("page_%04d.png" if is_batch else "page_0001.png")

        active_opts = opts
        cmd = self._build_command(active_opts, target, is_batch=is_batch)
        if on_status:
            on_status(tr("scan.status_flatbed") if not is_batch else tr("scan.status_adf"))

        rc, stderr = self._run_scanimage(cmd)
        if self._cancelled:
            raise ScanCancelledError(tr("scan.err_cancelled"))

        files = sorted(p for p in batch_dir.glob("page_*.png") if p.stat().st_size > 0)

        # Auto-récupération si l'URI SANE a changé entre la détection et le scan (airscan:e0/w1, DHCP...)
        if not files and resolve_fallback is not None and is_stale_device_open_error(stderr):
            if on_status:
                on_status(tr("scan.status_reconnecting"))
            fallback = resolve_fallback(active_opts.device)
            if self._cancelled:
                raise ScanCancelledError(tr("scan.err_cancelled"))
            if fallback is not None:
                new_device, new_backend = fallback
                if new_device and new_device != active_opts.device:
                    for leftover in batch_dir.glob("page_*.png"):
                        leftover.unlink(missing_ok=True)
                    active_opts = replace(active_opts, device=new_device, backend=new_backend)
                    cmd = self._build_command(active_opts, target, is_batch=is_batch)
                    if on_status:
                        on_status(tr("scan.status_flatbed") if not is_batch else tr("scan.status_adf"))
                    rc, stderr = self._run_scanimage(cmd)
                    if self._cancelled:
                        raise ScanCancelledError(tr("scan.err_cancelled"))
                    files = sorted(p for p in batch_dir.glob("page_*.png") if p.stat().st_size > 0)

        # Avec --batch sur ADF, scanimage termine souvent avec code 7 ("Document feeder out of documents")
        # alors que toutes les feuilles ont bien été numérisées.
        if not files:
            msg = stderr.strip()
            low = msg.lower()
            if "out of documents" in low or "no documents" in low:
                raise RuntimeError(tr("scan.err_adf_empty"))
            if is_batch and "open of device" not in low and ("unrecognized option" in low or "invalid argument" in low):
                raise RuntimeError(tr("scan.err_no_adf"))
            if rc != 0:
                raise RuntimeError(msg or tr("scan.err_scanimage_failed", code=rc))
            raise RuntimeError(tr("scan.err_no_image"))

        pages: list[ScannedPage] = []
        for p in files:
            self._post_process(p, active_opts)
            pages.append(ScannedPage(path=p, dpi=active_opts.dpi))
        return pages


def rotate_page_image(page: ScannedPage, delta_degrees: int) -> None:
    """Fait pivoter le fichier PNG de la page de ±90° sur disque."""
    with Image.open(page.path) as img:
        rotated = img.rotate(-delta_degrees, expand=True)
        rotated.save(page.path, "PNG")
    page.rotation = (page.rotation + delta_degrees) % 360


def crop_page_image(page: ScannedPage, x0: float, y0: float, x1: float, y1: float) -> None:
    """Crop the page PNG using normalized [0..1] coordinates."""
    left_f, right_f = sorted((max(0.0, min(1.0, x0)), max(0.0, min(1.0, x1))))
    top_f, bottom_f = sorted((max(0.0, min(1.0, y0)), max(0.0, min(1.0, y1))))
    if (right_f - left_f) < 0.05 or (bottom_f - top_f) < 0.05:
        raise ValueError(tr("scan.err_crop_too_small"))
    with Image.open(page.path) as img:
        w, h = img.size
        box = (int(left_f * w), int(top_f * h), int(right_f * w), int(bottom_f * h))
        cropped = img.crop(box)
        cropped.save(page.path, "PNG")


def compose_id_card_pdf(page_front: ScannedPage, page_back: ScannedPage, destination: Path) -> Path:
    """Compose two scanned pages (e.g. ID card front & back) onto a single A4 PDF page."""
    # A4 at 200 DPI = 1654 x 2339 px
    a4_w, a4_h = 1654, 2339
    margin = 100
    slot_w = a4_w - 2 * margin
    slot_h = (a4_h - 3 * margin) // 2

    canvas = Image.new("RGB", (a4_w, a4_h), "white")
    for idx, page in enumerate((page_front, page_back)):
        with Image.open(page.path) as raw:
            im = raw.convert("RGB")
            im.thumbnail((slot_w, slot_h), Image.Resampling.LANCZOS)
            px = (a4_w - im.width) // 2
            py = margin + idx * (slot_h + margin) + (slot_h - im.height) // 2
            canvas.paste(im, (px, py))

    canvas.save(str(destination), "PDF", resolution=200.0)
    return destination


OCR_LANG_MAP = {
    "en": "eng",
    "fr": "fra",
    "es": "spa",
    "de": "deu",
}


def ocr_backend_available() -> Optional[str]:
    """Return 'ocrmypdf' or 'tesseract' if installed, else None."""
    if shutil.which("ocrmypdf"):
        return "ocrmypdf"
    if shutil.which("tesseract"):
        return "tesseract"
    return None


def export_pages_pdf(pages: list[ScannedPage], destination: Path, enable_ocr: bool = False, ui_lang: str = "en") -> Path:
    """Export all scanned pages into a single PDF (with optional OCR if installed)."""
    if not pages:
        raise ValueError(tr("scan.err_no_pages"))
    images: list[Image.Image] = []
    try:
        for page in pages:
            with Image.open(page.path) as im:
                images.append(im.convert("RGB"))
        first, rest = images[0], images[1:]
        dpi = float(pages[0].dpi or 300)
        first.save(str(destination), "PDF", resolution=dpi, save_all=True, append_images=rest)
    finally:
        for im in images:
            im.close()

    if enable_ocr:
        backend = ocr_backend_available()
        tess_lang = OCR_LANG_MAP.get(ui_lang, "eng")
        if backend == "ocrmypdf":
            tmp_ocr = destination.with_suffix(".ocr.pdf")
            proc = subprocess.run(
                ["ocrmypdf", "--skip-text", "-l", tess_lang, str(destination), str(tmp_ocr)],
                capture_output=True,
                encoding="utf-8",
                errors="replace",
                timeout=120,
                check=False,
            )
            if proc.returncode == 0 and tmp_ocr.is_file():
                tmp_ocr.replace(destination)
            else:
                tmp_ocr.unlink(missing_ok=True)
        elif backend == "tesseract":
            # Build per-page searchable PDFs with tesseract if only 1 page (or fallback gracefully)
            if len(pages) == 1:
                out_base = destination.with_suffix("")
                proc = subprocess.run(
                    ["tesseract", str(pages[0].path), str(out_base), "-l", tess_lang, "pdf"],
                    capture_output=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=90,
                    check=False,
                )
                if proc.returncode != 0:
                    # Try English fallback if language pack not installed
                    subprocess.run(
                        ["tesseract", str(pages[0].path), str(out_base), "-l", "eng", "pdf"],
                        capture_output=True,
                        encoding="utf-8",
                        errors="replace",
                        timeout=90,
                        check=False,
                    )

    return destination


def export_pages_images(pages: list[ScannedPage], destination: Path, fmt: str = "PNG") -> list[Path]:
    """Exporte les pages en PNG ou JPEG (ajoute _01, _02... si plusieurs pages)."""
    if not pages:
        raise ValueError(tr("scan.err_no_pages"))
    saved: list[Path] = []
    ext = ".jpg" if fmt.upper() == "JPEG" else ".png"
    stem = destination.stem
    parent = destination.parent

    for idx, page in enumerate(pages, start=1):
        out = parent / (f"{stem}{ext}" if len(pages) == 1 else f"{stem}_{idx:02d}{ext}")
        with Image.open(page.path) as im:
            if fmt.upper() == "JPEG":
                im.convert("RGB").save(str(out), "JPEG", quality=92)
            else:
                im.save(str(out), "PNG")
        saved.append(out)
    return saved
