"""Découverte automatique des imprimantes CUPS, de leur IP réseau et des scanners SANE."""

from __future__ import annotations

import re
import shutil
import subprocess
from dataclasses import dataclass
from typing import Optional

from brother_center.i18n import tr

try:
    import cups
except ImportError:
    cups = None


IPV4_RE = re.compile(r"\b(\d{1,3}(?:\.\d{1,3}){3})\b")
BRSANE_LINE_RE = re.compile(r"^\*?\s*([^\[]+?)\s*\[\s*(\d{1,3}(?:\.\d{1,3}){3})\s*\]\s*(.*)$")


@dataclass
class DiscoveredPrinter:
    name: str
    info: str
    make_and_model: str
    device_uri: str
    state: int
    is_brother: bool


@dataclass
class DiscoveredScanner:
    device: str
    label: str
    backend: str  # "airscan", "escl", "brother5", "brother4", "brother3", "other"
    ip: Optional[str] = None


def list_cups_printers() -> list[DiscoveredPrinter]:
    """Retourne les imprimantes enregistrées dans CUPS (Brother en premier)."""
    if cups is None:
        return []
    try:
        conn = cups.Connection()
        raw = conn.getPrinters()
    except Exception:
        return []

    result: list[DiscoveredPrinter] = []
    for name, attrs in raw.items():
        info = attrs.get("printer-info", "") or name
        model = attrs.get("printer-make-and-model", "") or ""
        uri = attrs.get("device-uri", "") or ""
        state = int(attrs.get("printer-state", 3))
        combined = f"{name} {info} {model} {uri}".lower()
        is_brother = any(k in combined for k in ("brother", "dcp-", "mfc-", "hl-", "fax-"))
        result.append(
            DiscoveredPrinter(
                name=name,
                info=info,
                make_and_model=model,
                device_uri=uri,
                state=state,
                is_brother=is_brother,
            )
        )

    result.sort(key=lambda p: (not p.is_brother, p.name.lower()))
    return result


def pick_default_printer(preferred_name: str = "") -> Optional[DiscoveredPrinter]:
    printers = list_cups_printers()
    if not printers:
        return None
    if preferred_name:
        for p in printers:
            if p.name == preferred_name:
                return p
    return printers[0]


def _extract_valid_ipv4(text: str) -> Optional[str]:
    for match in IPV4_RE.finditer(text):
        ip = match.group(1)
        if not ip.startswith("127.") and not ip.startswith("0."):
            return ip
    return None


def _resolve_mdns_hostname(device_uri: str) -> Optional[str]:
    """Tente de résoudre un hôte .local présent dans une URI (ipp://BRW....local/...)."""
    host_match = re.search(r"://([^/:?]+\.local)", device_uri)
    if not host_match or not shutil.which("avahi-resolve"):
        return None
    try:
        proc = subprocess.run(
            ["avahi-resolve", "-4", "-n", host_match.group(1)],
            capture_output=True,
            text=True,
            timeout=4,
            check=False,
        )
        return _extract_valid_ipv4(proc.stdout)
    except Exception:
        return None


def discover_printer_ip(preferred_ip: str = "", device_uri: str = "") -> Optional[str]:
    """Détecte l'adresse IPv4 de l'imprimante sur le réseau local."""
    if preferred_ip and IPV4_RE.fullmatch(preferred_ip.strip()):
        return preferred_ip.strip()

    # 1. Extraire directement depuis device-uri si une IPv4 y figure
    if device_uri:
        ip = _extract_valid_ipv4(device_uri)
        if ip:
            return ip
        # Si l'imprimante est uniquement en USB, inutile de chercher une IP réseau
        if device_uri.startswith("usb://"):
            return None
        resolved = _resolve_mdns_hostname(device_uri)
        if resolved:
            return resolved

    # 2. Utiliser airscan-discover (rapide et fiable pour eSCL/AirPrint/WSD)
    if shutil.which("airscan-discover"):
        try:
            proc = subprocess.run(
                ["airscan-discover"],
                capture_output=True,
                text=True,
                timeout=6,
                check=False,
            )
            brother_ip = None
            any_ip = None
            for line in proc.stdout.splitlines():
                ip = _extract_valid_ipv4(line)
                if ip:
                    low = line.lower()
                    if any(k in low for k in ("brother", "dcp-", "mfc-", "hl-")):
                        brother_ip = ip
                        break
                    if any_ip is None:
                        any_ip = ip
            if brother_ip:
                return brother_ip
            if any_ip:
                return any_ip
        except Exception:
            pass

    # 3. Utiliser brsaneconfig5 / brsaneconfig4 / brsaneconfig3 si installé
    for tool in ("brsaneconfig5", "brsaneconfig4", "brsaneconfig3"):
        if shutil.which(tool):
            try:
                proc = subprocess.run(
                    [tool, "-q"],
                    capture_output=True,
                    text=True,
                    timeout=4,
                    check=False,
                )
                for line in proc.stdout.splitlines():
                    ip = _extract_valid_ipv4(line)
                    if ip:
                        return ip
            except Exception:
                pass

    return None


def _classify_scanner(dev: str, desc: str) -> tuple[str, str]:
    """Retourne (backend, libellé propre) pour un périphérique SANE."""
    if dev.startswith("airscan:"):
        clean = re.sub(r"^(?:eSCL|WSD)\s+", "", desc.split(" ip=")[0]).strip()
        return "airscan", f"{clean} (AirScan / eSCL)"
    if dev.startswith("escl:"):
        clean = desc.split(" ip=")[0].strip()
        return "escl", f"{clean} (eSCL)"
    for prefix in ("brother5", "brother4", "brother3"):
        if dev.startswith(f"{prefix}:"):
            parts = desc.split()
            if len(parts) >= 2 and parts[-1] == parts[-2]:
                parts.pop()
            suffix = "USB" if "bus" in dev else tr("discovery.brother_driver")
            return prefix, f"{' '.join(parts)} ({suffix})"
    return "other", desc


def _quick_brsane_scanners() -> list[DiscoveredScanner]:
    """Détection quasi instantanée des scanners Brother configurés via brsaneconfig."""
    scanners: list[DiscoveredScanner] = []
    for tool, prefix in (("brsaneconfig5", "brother5"), ("brsaneconfig4", "brother4"), ("brsaneconfig3", "brother3")):
        if not shutil.which(tool):
            continue
        try:
            proc = subprocess.run([tool, "-q"], capture_output=True, text=True, timeout=4, check=False)
        except Exception:
            continue
        idx = 0
        for line in proc.stdout.splitlines():
            m = BRSANE_LINE_RE.match(line.strip())
            if not m:
                continue
            friendly = m.group(1).strip()
            ip = m.group(2).strip()
            model = m.group(3).strip() or friendly
            label_model = model if model.lower().startswith("brother") else f"Brother {model}"
            scanners.append(
                DiscoveredScanner(
                    device=f"{prefix}:net1;dev{idx}",
                    label=f"{label_model} ({tr('discovery.brother_driver')})",
                    backend=prefix,
                    ip=ip,
                )
            )
            idx += 1
        if scanners:
            break
    return scanners


def list_scanners(use_full_probe: bool = True) -> list[DiscoveredScanner]:
    """Liste les scanners disponibles via scanimage -L ou pré-détection rapide brsaneconfig."""
    scanners: list[DiscoveredScanner] = []
    seen: set[str] = set()

    if use_full_probe and shutil.which("scanimage"):
        try:
            proc = subprocess.run(
                ["scanimage", "-L"],
                capture_output=True,
                text=True,
                timeout=22,
                check=False,
            )
            pattern = re.compile(r"device `([^']+)' is a (.+)")
            for line in proc.stdout.splitlines():
                m = pattern.search(line)
                if not m:
                    continue
                dev, desc = m.group(1).strip(), m.group(2).strip()
                if dev in seen:
                    continue
                seen.add(dev)
                ip = _extract_valid_ipv4(desc)
                backend, label = _classify_scanner(dev, desc)
                scanners.append(DiscoveredScanner(device=dev, label=label, backend=backend, ip=ip))
        except Exception:
            pass

    if not scanners:
        scanners = _quick_brsane_scanners()

    # Priorité : airscan d'abord (très fiable sans pilote), puis escl, puis pilotes Brother
    order = {"airscan": 0, "escl": 1, "brother5": 2, "brother4": 3, "brother3": 4, "other": 5}
    scanners.sort(key=lambda s: (order.get(s.backend, 9), s.label.lower()))
    return scanners
