"""Gestion de l'impression, des capacités matérielles et de la file d'attente via CUPS."""

from __future__ import annotations

import datetime
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from PIL import Image, ImageDraw, ImageFont

try:
    import cups
except ImportError:
    cups = None


@dataclass
class PrinterCapabilities:
    color_supported: bool = True
    duplex_supported: bool = True
    sides_supported: list[str] = field(
        default_factory=lambda: ["one-sided", "two-sided-long-edge", "two-sided-short-edge"]
    )


@dataclass
class PrintOptions:
    copies: int = 1
    page_ranges: str = ""              # ex: "1-3,5"
    color_mode: str = "color"          # "color" ou "monochrome"
    sides: str = "one-sided"           # "one-sided", "two-sided-long-edge", "two-sided-short-edge"
    media: str = "iso_a4_210x297mm"    # A4, A5, Letter...
    media_type: str = "Stationery"     # Stationery, PhotographicGlossy, Envelope, Labels...
    scaling: str = "auto"              # auto, fit, fill, none
    orientation: str = "portrait"      # portrait, landscape


@dataclass
class PrintJob:
    job_id: int
    title: str
    state: int
    state_label: str
    size_kb: int
    printer_name: str
    created_at: str


JOB_STATES = {
    3: "En attente",
    4: "Suspendu",
    5: "En cours",
    6: "Arrêté",
    7: "Annulé",
    8: "Abandonné",
    9: "Terminé",
}


def _conn():
    if cups is None:
        raise RuntimeError("Le module python3-cups n'est pas installé.")
    return cups.Connection()


def get_printer_capabilities(printer_name: str) -> PrinterCapabilities:
    """Interroge CUPS pour connaître les capacités réelles (couleur, recto-verso) du modèle."""
    caps = PrinterCapabilities()
    if cups is None or not printer_name:
        return caps
    try:
        conn = cups.Connection()
        attrs = conn.getPrinterAttributes(printer_name)
    except Exception:
        return caps

    if "color-supported" in attrs:
        caps.color_supported = bool(attrs["color-supported"])
    elif "print-color-mode-supported" in attrs:
        modes = attrs.get("print-color-mode-supported") or []
        caps.color_supported = "color" in modes

    sides = list(attrs.get("sides-supported") or [])
    if sides:
        caps.sides_supported = sides
        caps.duplex_supported = any(s.startswith("two-sided") for s in sides)

    return caps


def build_cups_options(opts: PrintOptions) -> dict[str, str]:
    cups_opts: dict[str, str] = {
        "copies": str(max(1, min(99, int(opts.copies)))),
        "sides": opts.sides,
        "media": opts.media,
        "MediaType": opts.media_type,
        "print-scaling": opts.scaling,
    }
    if opts.color_mode == "monochrome":
        cups_opts["print-color-mode"] = "monochrome"
        cups_opts["ColorModel"] = "Gray"
    else:
        cups_opts["print-color-mode"] = "color"
        cups_opts["ColorModel"] = "RGB"

    if opts.orientation == "landscape":
        cups_opts["orientation-requested"] = "4"

    cleaned_ranges = opts.page_ranges.strip().replace(" ", "")
    if cleaned_ranges:
        cups_opts["page-ranges"] = cleaned_ranges

    return cups_opts


def print_file(printer_name: str, file_path: str, opts: PrintOptions, title: Optional[str] = None) -> int:
    """Envoie un fichier à l'imprimante CUPS et retourne l'ID du travail."""
    path = Path(file_path)
    if not path.is_file():
        raise FileNotFoundError(f"Fichier introuvable : {file_path}")
    conn = _conn()
    job_title = title or path.name
    cups_opts = build_cups_options(opts)
    return int(conn.printFile(printer_name, str(path), job_title, cups_opts))


def list_jobs(printer_name: str = "", include_completed: bool = False) -> list[PrintJob]:
    """Liste les travaux d'impression actifs (ou récents)."""
    if cups is None:
        return []
    try:
        conn = cups.Connection()
        which = "all" if include_completed else "not-completed"
        raw_jobs = conn.getJobs(which_jobs=which, my_jobs=False)
    except Exception:
        return []

    jobs: list[PrintJob] = []
    for job_id, info in sorted(raw_jobs.items(), reverse=True):
        uri = info.get("job-printer-uri", "")
        p_name = uri.rsplit("/", 1)[-1] if "/" in uri else ""
        if printer_name and p_name and p_name != printer_name:
            continue
        state = int(info.get("job-state", 3))
        ts = info.get("time-at-creation", 0)
        created = datetime.datetime.fromtimestamp(ts).strftime("%d/%m %H:%M") if ts else ""
        jobs.append(
            PrintJob(
                job_id=int(job_id),
                title=str(info.get("job-name", f"Document #{job_id}")),
                state=state,
                state_label=JOB_STATES.get(state, str(state)),
                size_kb=int(info.get("job-k-octets", 0)),
                printer_name=p_name or printer_name,
                created_at=created,
            )
        )
        if len(jobs) >= 20:
            break
    return jobs


def cancel_job(job_id: int) -> None:
    conn = _conn()
    conn.cancelJob(int(job_id))


def pause_printer(printer_name: str) -> None:
    conn = _conn()
    conn.disablePrinter(printer_name)


def resume_printer(printer_name: str) -> None:
    conn = _conn()
    conn.enablePrinter(printer_name)


def generate_color_test_page(printer_name: str, ip: Optional[str] = None, color_supported: bool = True) -> Path:
    """Génère une page de test A4 en PDF (CMJN pour couleur ou dégradé de gris pour monochrome)."""
    w, h = 1240, 1754  # A4 à 150 DPI
    img = Image.new("RGB", (w, h), "white")
    draw = ImageDraw.Draw(img)

    try:
        font_title = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 44)
        font_sub = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 26)
        font_small = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 22)
    except OSError:
        font_title = ImageFont.load_default()
        font_sub = ImageFont.load_default()
        font_small = ImageFont.load_default()

    draw.rectangle([60, 60, w - 60, h - 60], outline="#333333", width=3)

    title_txt = "Brother Center — Page de test CMJN" if color_supported else "Brother Center — Page de test"
    draw.text((110, 110), title_txt, fill="#111111", font=font_title)
    now_str = datetime.datetime.now().strftime("%d/%m/%Y à %H:%M:%S")
    draw.text((110, 180), f"Imprimante : {printer_name}   |   IP : {ip or 'locale / USB'}", fill="#444444", font=font_sub)
    draw.text((110, 222), f"Date : {now_str}", fill="#666666", font=font_small)

    bars = (
        [
            ("Noir (BK)", (20, 20, 20)),
            ("Cyan (C)", (0, 174, 239)),
            ("Magenta (M)", (236, 0, 140)),
            ("Jaune (Y)", (255, 220, 0)),
        ]
        if color_supported
        else [("Noir / Niveaux de gris (BK)", (20, 20, 20))]
    )
    y = 320
    for label, rgb in bars:
        draw.text((110, y), label, fill="#111111", font=font_sub)
        y += 42
        steps = 5
        bar_w = (w - 220) // steps
        for s in range(steps):
            factor = (s + 1) / steps
            r = int(255 - (255 - rgb[0]) * factor)
            g = int(255 - (255 - rgb[1]) * factor)
            b = int(255 - (255 - rgb[2]) * factor)
            x0 = 110 + s * bar_w
            draw.rectangle([x0, y, x0 + bar_w - 8, y + 95], fill=(r, g, b), outline="#CCCCCC")
            draw.text((x0 + 14, y + 104), f"{int(factor * 100)}%", fill="#555555", font=font_small)
        y += 165

    y += 40
    draw.text((110, y), "Test de finesse et d'alignement :", fill="#111111", font=font_sub)
    y += 50
    for i in range(1, 6):
        draw.line([(110, y), (w - 110, y)], fill="#000000", width=i)
        y += 28

    draw.text(
        (110, h - 135),
        "Généré par Brother Center — Vérification des consommables et de la netteté.",
        fill="#666666",
        font=font_small,
    )

    tmp = Path(tempfile.gettempdir()) / "brother_center_test_page.pdf"
    img.save(str(tmp), "PDF", resolution=150.0)
    return tmp


def print_test_page(printer_name: str, ip: Optional[str] = None, color_supported: bool = True) -> int:
    pdf_path = generate_color_test_page(printer_name, ip=ip, color_supported=color_supported)
    mode = "color" if color_supported else "monochrome"
    return print_file(printer_name, str(pdf_path), PrintOptions(color_mode=mode), title="Page de test Brother Center")
