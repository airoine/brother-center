"""Real-time IPP printer status query (toners/ink, state, LCD message, Web UI URL)."""

from __future__ import annotations

import re
import shutil
import subprocess
import tempfile
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from brother_center.i18n import tr

try:
    import cups
except ImportError:
    cups = None


@dataclass
class TonerInfo:
    code: str          # e.g. "BK", "C", "M", "Y"
    label: str         # e.g. "Black (BK)"
    color_hex: str     # e.g. "#242424", "#00AEEF", ...
    level: int         # 0..100 or -1 if unknown
    low_level: int = 10
    high_level: int = 100
    supply_type: str = "toner"

    @property
    def is_low(self) -> bool:
        return 0 <= self.level <= self.low_level


@dataclass
class InputTrayInfo:
    name: str
    max_capacity: Optional[int] = None
    media_type: str = ""
    is_empty: bool = False


@dataclass
class PrinterStatus:
    online: bool = False
    source: str = "none"          # "ipp_direct", "cups_cache", "offline"
    printer_name: str = ""
    model: str = ""
    ip: Optional[str] = None
    state: str = "unknown"        # "idle", "processing", "stopped", "offline"
    state_label: str = ""
    state_reasons: list[str] = field(default_factory=list)
    lcd_message: str = ""
    uptime_seconds: Optional[int] = None
    web_url: Optional[str] = None
    supply_url: Optional[str] = None
    icon_url: Optional[str] = None
    icon_path: Optional[Path] = None
    input_trays: list[InputTrayInfo] = field(default_factory=list)
    toners: list[TonerInfo] = field(default_factory=list)
    error: str = ""

    def __post_init__(self) -> None:
        if not self.model:
            self.model = tr("printer.default_model")
        if not self.state_label:
            self.state_label = tr("state.offline")


TONER_KEY_ALIASES = {
    "BK": "toner.BK",
    "BLACK": "toner.BK",
    "K": "toner.BK",
    "C": "toner.C",
    "CYAN": "toner.C",
    "M": "toner.M",
    "MAGENTA": "toner.M",
    "Y": "toner.Y",
    "YELLOW": "toner.Y",
    "LC": "toner.LC",
    "LM": "toner.LM",
    "GY": "toner.GY",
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

KNOWN_SUPPLY_TYPES = {"toner", "ink", "ink-cartridge", "opc", "transfer-unit", "fuser", "waste-toner"}
KNOWN_REASONS = {
    "toner-low",
    "toner-empty",
    "marker-supply-low",
    "marker-supply-empty",
    "media-empty",
    "media-needed",
    "media-jam",
    "cover-open",
    "door-open",
    "paused",
    "offline-report",
    "other-warning",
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
    key = TONER_KEY_ALIASES.get(upper)
    if key:
        return f"{tr(key)} ({upper})"
    if code:
        return code
    if supply_type in KNOWN_SUPPLY_TYPES:
        return tr(f"supply.{supply_type}")
    return tr("supply.default")


def _state_label(state: str) -> str:
    if state in ("idle", "processing", "stopped", "offline"):
        return tr(f"state.{state}")
    return state.capitalize() if state else tr("state.unknown")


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


def _parse_input_trays(raw: str) -> list[InputTrayInfo]:
    """Parse IPP printer-input-tray octetStrings (universal RFC/PWG format)."""
    if not raw:
        return []
    trays: list[InputTrayInfo] = []
    for entry in raw.split(","):
        kv: dict[str, str] = {}
        for part in entry.split(";"):
            if "=" in part:
                k, v = part.split("=", 1)
                kv[k.strip().lower()] = v.strip().replace("\\ ", " ")
        name = kv.get("name", "").strip()
        if not name or name.upper() == "AUTO":
            continue
        cap = int(kv["maxcapacity"]) if kv.get("maxcapacity", "").isdigit() and int(kv["maxcapacity"]) > 0 else None
        lvl_str = kv.get("level", "")
        is_empty = lvl_str == "0"
        trays.append(
            InputTrayInfo(
                name=name,
                max_capacity=cap,
                media_type=kv.get("mediatype", ""),
                is_empty=is_empty,
            )
        )
    return trays


def fetch_printer_icon(icon_url: Optional[str], ip: Optional[str] = None) -> Optional[Path]:
    """Download and cache the printer's official PNG icon exposed via IPP printer-icons."""
    if not icon_url or not icon_url.startswith(("http://", "https://")):
        return None
    safe_key = re.sub(r"[^a-zA-Z0-9._-]", "_", ip or "printer")
    cache_path = Path(tempfile.gettempdir()) / f"brother_center_icon_{safe_key}.png"
    if cache_path.is_file() and cache_path.stat().st_size > 200:
        return cache_path
    try:
        req = urllib.request.Request(icon_url, headers={"User-Agent": "BrotherCenter"})
        with urllib.request.urlopen(req, timeout=2.5) as resp:
            data = resp.read(512 * 1024)
        if data.startswith(b"\x89PNG"):
            cache_path.write_bytes(data)
            return cache_path
    except Exception:
        return None
    return None


def query_direct_ipp(ip: str, timeout: int = 6) -> Optional[PrinterStatus]:
    """Query the printer directly over IPP for real-time status and supply levels."""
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

    # Parse IPP printer-icons (prefer 128px or 512px PNG)
    icon_candidates = [u.strip() for u in attrs.get("printer-icons", "").split(",") if u.strip().startswith(("http://", "https://"))]
    icon_url = None
    for cand in icon_candidates:
        if "128" in cand or "512" in cand:
            icon_url = cand
            break
    if not icon_url and icon_candidates:
        icon_url = icon_candidates[0]
    icon_path = fetch_printer_icon(icon_url, ip=ip)

    input_trays = _parse_input_trays(attrs.get("printer-input-tray", ""))

    state_label = _state_label(state)
    if lcd and state == "idle":
        state_label = lcd

    return PrinterStatus(
        online=True,
        source="ipp_direct",
        printer_name=attrs.get("printer-name", ""),
        model=attrs.get("printer-make-and-model", tr("printer.network_default_model")),
        ip=ip,
        state=state,
        state_label=state_label,
        state_reasons=reasons,
        lcd_message=lcd,
        uptime_seconds=uptime,
        web_url=web_url,
        supply_url=supply_url,
        icon_url=icon_url,
        icon_path=icon_path,
        input_trays=input_trays,
        toners=toners,
    )


def query_cups_fallback(cups_printer_name: str, ip: Optional[str] = None) -> PrinterStatus:
    """Fallback to local CUPS attributes when direct IPP is unavailable."""
    status = PrinterStatus(
        online=False,
        source="offline",
        printer_name=cups_printer_name,
        ip=ip,
        web_url=f"http://{ip}/" if ip else None,
        supply_url=f"http://{ip}/" if ip else None,
    )
    if cups is None or not cups_printer_name:
        status.error = tr("printer.err_no_cups")
        return status

    try:
        conn = cups.Connection()
        attrs = conn.getPrinterAttributes(cups_printer_name)
    except Exception as exc:
        status.error = tr("printer.err_cups_read", error=exc)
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
    status.state_label = _state_label(state) + tr("state.cups_cache_suffix")
    status.state_reasons = reasons
    status.toners = _build_toners(names, colors, levels, lows, highs, types)
    return status


def get_printer_status(cups_printer_name: str, ip: Optional[str] = None) -> PrinterStatus:
    """Fetch the freshest available status (direct IPP first, then CUPS cache)."""
    if ip:
        live = query_direct_ipp(ip)
        if live is not None:
            if cups_printer_name:
                live.printer_name = cups_printer_name
            return live
    return query_cups_fallback(cups_printer_name, ip=ip)


def translate_reason(reason: str) -> str:
    if reason in KNOWN_REASONS:
        return tr(f"reason.{reason}")
    base = reason.removesuffix("-warning").removesuffix("-error").removesuffix("-report")
    if base in KNOWN_REASONS:
        return tr(f"reason.{base}")
    return reason


def format_uptime(seconds: Optional[int]) -> str:
    if seconds is None:
        return "—"
    days, rem = divmod(seconds, 86400)
    hours, rem = divmod(rem, 3600)
    minutes, _ = divmod(rem, 60)
    parts = []
    if days:
        parts.append(f"{days} {tr('unit.day_short')}")
    if hours:
        parts.append(f"{hours} {tr('unit.hour_short')}")
    parts.append(f"{minutes} {tr('unit.min_short')}")
    return " ".join(parts)
