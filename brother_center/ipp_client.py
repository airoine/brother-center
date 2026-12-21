"""Interrogation IPP en temps réel de l'imprimante (toners/encres, état, LCD, URL Web)."""

from __future__ import annotations

import re
import shutil
import subprocess
from dataclasses import dataclass, field
from typing import Optional

try:
    import cups
except ImportError:
    cups = None


@dataclass
class TonerInfo:
    code: str          # ex: "BK", "C", "M", "Y"
    label: str         # ex: "Noir (BK)"
    color_hex: str     # ex: "#242424", "#00AEEF", ...
    level: int         # 0..100 ou -1 si inconnu
    low_level: int = 10
    high_level: int = 100
    supply_type: str = "toner"

    @property
    def is_low(self) -> bool:
        return 0 <= self.level <= self.low_level


@dataclass
class PrinterStatus:
    online: bool = False
    source: str = "aucune"  # "ipp_direct", "cups_cache", "offline"
    printer_name: str = ""
    model: str = "Imprimante Brother"
    ip: Optional[str] = None
    state: str = "inconnu"        # "idle", "processing", "stopped", "offline"
    state_label: str = "Hors ligne"
    state_reasons: list[str] = field(default_factory=list)
    lcd_message: str = ""
    uptime_seconds: Optional[int] = None
    web_url: Optional[str] = None
    supply_url: Optional[str] = None
    toners: list[TonerInfo] = field(default_factory=list)
    error: str = ""


TONER_LABELS = {
    "BK": "Noir",
    "BLACK": "Noir",
    "K": "Noir",
    "C": "Cyan",
    "CYAN": "Cyan",
    "M": "Magenta",
    "MAGENTA": "Magenta",
    "Y": "Jaune",
    "YELLOW": "Jaune",
    "LC": "Cyan clair",
    "LM": "Magenta clair",
    "GY": "Gris",
}

DEFAULT_TONER_COLORS = {
    "BK": "#242424",
    "BLACK": "#242424",
    "K": "#242424",
    "C": "#00AEEF",
    "CYAN": "#00AEEF",
    "M": "#EC008C",
    "MAGENTA": "#EC008C",
    "Y": "#F5C400",
    "YELLOW": "#F5C400",
    "GY": "#77767B",
}

SUPPLY_TYPE_LABELS = {
    "toner": "Toner",
    "ink": "Encre",
    "ink-cartridge": "Cartouche d'encre",
    "opc": "Tambour",
    "transfer-unit": "Unité de courroie",
    "fuser": "Unité de fusion",
    "waste-toner": "Bac de récupération",
}

STATE_LABELS = {
    "idle": "Prête",
    "processing": "Impression en cours",
    "stopped": "En pause / Arrêtée",
    "offline": "Hors ligne",
}

REASON_LABELS = {
    "toner-low": "Niveau de toner faible",
    "toner-empty": "Toner vide",
    "marker-supply-low": "Consommable faible",
    "marker-supply-empty": "Consommable vide",
    "media-empty": "Plus de papier",
    "media-needed": "Papier requis",
    "media-jam": "Bourrage papier",
    "cover-open": "Capot ouvert",
    "door-open": "Capot ouvert",
    "paused": "Imprimante en pause",
    "offline-report": "Imprimante hors ligne",
    "other-warning": "Avertissement imprimante",
}


def _normalize_color(code: str, raw_hex: str) -> str:
    upper = code.upper().strip()
    if upper in DEFAULT_TONER_COLORS:
        return DEFAULT_TONER_COLORS[upper]
    if raw_hex and raw_hex.startswith("#") and len(raw_hex) == 7:
        return raw_hex
    return "#3584E4"


def _label_for_code(code: str, supply_type: str = "toner") -> str:
    upper = code.upper().strip()
    name = TONER_LABELS.get(upper)
    if name:
        return f"{name} ({upper})"
    if code:
        return code
    return SUPPLY_TYPE_LABELS.get(supply_type, "Consommable")


def _clean_lang_tag(text: str) -> str:
    return re.sub(r"\[[a-zA-Z]{2}(?:-[a-zA-Z]{2})?\]$", "", text).strip()


def _parse_ipptool_output(stdout: str) -> dict[str, str]:
    attrs: dict[str, str] = {}
    line_re = re.compile(r"^\s*([a-z0-9-]+)\s+\([^)]+\)\s*=\s*(.*)$")
    for line in stdout.splitlines():
        m = line_re.match(line)
        if m:
            attrs[m.group(1)] = m.group(2).strip()
    return attrs


def _build_toners(
    names: list[str],
    colors: list[str],
    levels: list[int],
    lows: list[int],
    highs: list[int],
    types: list[str],
) -> list[TonerInfo]:
    count = max(len(levels), len(names))
    default_codes = ["BK"] if count == 1 else ["BK", "C", "M", "Y"]
    toners: list[TonerInfo] = []
    for i in range(count):
        code = names[i] if i < len(names) and names[i] else (default_codes[i] if i < len(default_codes) else f"T{i+1}")
        raw_color = colors[i] if i < len(colors) else ""
        lvl = levels[i] if i < len(levels) else -1
        low = lows[i] if i < len(lows) else 10
        high = highs[i] if i < len(highs) else 100
        stype = types[i] if i < len(types) else "toner"
        toners.append(
            TonerInfo(
                code=code,
                label=_label_for_code(code, stype),
                color_hex=_normalize_color(code, raw_color),
                level=lvl,
                low_level=low,
                high_level=high,
                supply_type=stype,
            )
        )
    return toners


def query_direct_ipp(ip: str, timeout: int = 6) -> Optional[PrinterStatus]:
    """Interroge l'imprimante directement en IPP pour obtenir l'état temps réel."""
    if not ip or not shutil.which("ipptool"):
        return None

    uri = f"ipp://{ip}/ipp/print"
    try:
        proc = subprocess.run(
            ["ipptool", "-T", str(timeout), "-tv", uri, "get-printer-attributes.test"],
            capture_output=True,
            text=True,
            timeout=timeout + 3,
            check=False,
        )
    except Exception:
        return None

    attrs = _parse_ipptool_output(proc.stdout)
    if not attrs or "printer-state" not in attrs:
        return None

    state = attrs.get("printer-state", "idle").lower()
    reasons = [r.strip() for r in attrs.get("printer-state-reasons", "none").split(",") if r.strip() and r.strip() != "none"]
    lcd = _clean_lang_tag(attrs.get("printer-alert-description", ""))

    names = [x.strip() for x in attrs.get("marker-names", "").split(",") if x.strip()]
    colors = [x.strip() for x in attrs.get("marker-colors", "").split(",") if x.strip()]
    levels = [int(x) for x in attrs.get("marker-levels", "").split(",") if x.strip().lstrip("-").isdigit()]
    lows = [int(x) for x in attrs.get("marker-low-levels", "").split(",") if x.strip().lstrip("-").isdigit()]
    highs = [int(x) for x in attrs.get("marker-high-levels", "").split(",") if x.strip().lstrip("-").isdigit()]
    types = [x.strip() for x in attrs.get("marker-types", "").split(",") if x.strip()]

    toners = _build_toners(names, colors, levels, lows, highs, types)

    uptime = None
    if attrs.get("printer-up-time", "").isdigit():
        uptime = int(attrs["printer-up-time"])

    supply_url = attrs.get("printer-supply-info-uri") or f"http://{ip}/"
    web_url = f"http://{ip}/"

    state_label = STATE_LABELS.get(state, state.capitalize())
    if lcd and state == "idle":
        state_label = lcd

    return PrinterStatus(
        online=True,
        source="ipp_direct",
        printer_name=attrs.get("printer-name", ""),
        model=attrs.get("printer-make-and-model", "Imprimante réseau"),
        ip=ip,
        state=state,
        state_label=state_label,
        state_reasons=reasons,
        lcd_message=lcd,
        uptime_seconds=uptime,
        web_url=web_url,
        supply_url=supply_url,
        toners=toners,
    )


def query_cups_fallback(cups_printer_name: str, ip: Optional[str] = None) -> PrinterStatus:
    """Repli sur les attributs CUPS locaux si l'interrogation IPP directe échoue."""
    status = PrinterStatus(
        online=False,
        source="offline",
        printer_name=cups_printer_name,
        ip=ip,
        web_url=f"http://{ip}/" if ip else None,
        supply_url=f"http://{ip}/" if ip else None,
    )
    if cups is None or not cups_printer_name:
        status.error = "Aucune imprimante CUPS détectée."
        return status

    try:
        conn = cups.Connection()
        attrs = conn.getPrinterAttributes(cups_printer_name)
    except Exception as exc:
        status.error = f"Impossible de lire l'état CUPS : {exc}"
        return status

    state_num = int(attrs.get("printer-state", 3))
    state_map = {3: "idle", 4: "processing", 5: "stopped"}
    state = state_map.get(state_num, "idle")

    names = list(attrs.get("marker-names", []) or [])
    colors = list(attrs.get("marker-colors", []) or [])
    levels = [int(x) for x in (attrs.get("marker-levels", []) or [])]
    lows = [int(x) for x in (attrs.get("marker-low-levels", []) or [])]
    highs = [int(x) for x in (attrs.get("marker-high-levels", []) or [])]
    types = list(attrs.get("marker-types", []) or [])

    reasons = [r for r in (attrs.get("printer-state-reasons", []) or []) if r and r != "none"]

    status.online = state != "stopped"
    status.source = "cups_cache"
    status.model = attrs.get("printer-info") or attrs.get("printer-make-and-model") or cups_printer_name
    status.state = state
    status.state_label = STATE_LABELS.get(state, state) + " (cache CUPS)"
    status.state_reasons = reasons
    status.toners = _build_toners(names, colors, levels, lows, highs, types)
    return status


def get_printer_status(cups_printer_name: str, ip: Optional[str] = None) -> PrinterStatus:
    """Récupère l'état le plus frais possible (IPP direct, sinon cache CUPS)."""
    if ip:
        live = query_direct_ipp(ip)
        if live is not None:
            if cups_printer_name:
                live.printer_name = cups_printer_name
            return live
    return query_cups_fallback(cups_printer_name, ip=ip)


def translate_reason(reason: str) -> str:
    base = reason.removesuffix("-warning").removesuffix("-error").removesuffix("-report")
    return REASON_LABELS.get(reason) or REASON_LABELS.get(base) or reason


def format_uptime(seconds: Optional[int]) -> str:
    if seconds is None:
        return "—"
    days, rem = divmod(seconds, 86400)
    hours, rem = divmod(rem, 3600)
    minutes, _ = divmod(rem, 60)
    parts = []
    if days:
        parts.append(f"{days} j")
    if hours:
        parts.append(f"{hours} h")
    parts.append(f"{minutes} min")
    return " ".join(parts)
