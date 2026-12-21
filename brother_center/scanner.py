"""Numérisation via SANE (scanimage) — compatible AirScan/eSCL, brscan3/4/5 et scanners génériques."""

from __future__ import annotations

import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

from PIL import Image, ImageEnhance


PAGE_FORMATS_MM: dict[str, tuple[float, float]] = {
    "A4": (210.0, 296.9),
    "A5": (148.0, 210.0),
    "Letter": (215.9, 279.4),
    "Complet": (215.9, 296.9),
}


@dataclass
class ScanOptions:
    device: str
    backend: str = "airscan"        # "airscan", "escl", "brother5", "brother4", "brother3", "other"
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
            raise RuntimeError("L'outil 'scanimage' (paquet sane-utils) est introuvable.")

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
        elif opts.backend in ("airscan", "escl") or opts.device.startswith(("airscan:", "escl:")):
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

    def scan(
        self,
        opts: ScanOptions,
        on_status: Optional[Callable[[str], None]] = None,
    ) -> list[ScannedPage]:
        """Lance une numérisation (1 page sur vitre ou multi-pages via ADF)."""
        self._cancelled = False
        self._counter += 1
        batch_dir = self._work_dir / f"run_{self._counter}"
        batch_dir.mkdir(parents=True, exist_ok=True)

        is_batch = opts.source == "adf"
        target = batch_dir / ("page_%04d.png" if is_batch else "page_0001.png")

        cmd = self._build_command(opts, target, is_batch=is_batch)
        if on_status:
            on_status("Numérisation en cours..." if not is_batch else "Numérisation du chargeur automatique (ADF)...")

        self._proc = subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        _, stderr = self._proc.communicate()
        rc = self._proc.returncode
        self._proc = None

        if self._cancelled:
            raise ScanCancelledError("Numérisation annulée.")

        files = sorted(p for p in batch_dir.glob("page_*.png") if p.stat().st_size > 0)

        # Avec --batch sur ADF, scanimage termine souvent avec code 7 ("Document feeder out of documents")
        # alors que toutes les feuilles ont bien été numérisées.
        if not files:
            msg = (stderr or "").strip()
            low = msg.lower()
            if "out of documents" in low or "no documents" in low:
                raise RuntimeError("Le chargeur automatique (ADF) est vide. Placez vos feuilles ou choisissez la vitre.")
            if is_batch and ("unrecognized option" in low or "invalid argument" in low):
                raise RuntimeError("Ce scanner ne semble pas disposer d'un chargeur automatique (ADF). Sélectionnez la vitre.")
            if rc != 0:
                raise RuntimeError(msg or f"Échec de scanimage (code {rc}).")
            raise RuntimeError("Aucune image n'a été produite par le scanner.")

        pages: list[ScannedPage] = []
        for p in files:
            self._post_process(p, opts)
            pages.append(ScannedPage(path=p, dpi=opts.dpi))
        return pages


def rotate_page_image(page: ScannedPage, delta_degrees: int) -> None:
    """Fait pivoter le fichier PNG de la page de ±90° sur disque."""
    with Image.open(page.path) as img:
        rotated = img.rotate(-delta_degrees, expand=True)
        rotated.save(page.path, "PNG")
    page.rotation = (page.rotation + delta_degrees) % 360


def export_pages_pdf(pages: list[ScannedPage], destination: Path) -> Path:
    """Exporte toutes les pages numérisées dans un seul fichier PDF."""
    if not pages:
        raise ValueError("Aucune page à enregistrer.")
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
    return destination


def export_pages_images(pages: list[ScannedPage], destination: Path, fmt: str = "PNG") -> list[Path]:
    """Exporte les pages en PNG ou JPEG (ajoute _01, _02... si plusieurs pages)."""
    if not pages:
        raise ValueError("Aucune page à enregistrer.")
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
