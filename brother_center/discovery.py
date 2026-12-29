"""Découverte automatique des imprimantes CUPS, de leur IP réseau et des scanners SANE."""

from __future__ import annotations

import re
import shutil
import ssl
import subprocess
import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from brother_center.i18n import tr

try:
    import cups
except ImportError:
    cups = None


IPV4_RE = re.compile(r"\b(\d{1,3}(?:\.\d{1,3}){3})\b")
BRSANE_LINE_RE = re.compile(r"^\*?\s*([^\[]+?)\s*\[\s*(\d{1,3}(?:\.\d{1,3}){3})\s*\]\s*(.*)$")
AIRSCAN_EPHEMERAL_RE = re.compile(r"^airscan:([ew])(\d+):(.+)$", re.IGNORECASE)
AIRSCAN_DIRECT_RE = re.compile(r"^airscan:(escl|wsd):(.+?):((?:https?|unix)://.+)$", re.IGNORECASE)

_SANE_AIRSCAN_LIB_DIRS = (
    "/usr/lib/x86_64-linux-gnu/sane",
    "/usr/lib/aarch64-linux-gnu/sane",
    "/usr/lib64/sane",
    "/usr/lib/sane",
)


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
    backend: str  # "airscan", "airscan_wsd", "escl", "brother5", "brother4", "brother3", "other"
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
            encoding="utf-8",
            errors="replace",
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
                encoding="utf-8",
                errors="replace",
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
                    encoding="utf-8",
                    errors="replace",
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


def _has_sane_airscan() -> bool:
    """Retourne True si le backend sane-airscan est disponible sur le système."""
    if shutil.which("airscan-discover"):
        return True
    for lib_dir in _SANE_AIRSCAN_LIB_DIRS:
        p = Path(lib_dir)
        if p.is_dir() and any(p.glob("libsane-airscan.so*")):
            return True
    return False


def _sanitize_airscan_name(name: str) -> str:
    """Nettoie un nom de périphérique pour l'URI directe airscan:escl:<Nom>:<URL>."""
    cleaned = re.sub(r":+", " ", name).strip()
    return re.sub(r"\s+", " ", cleaned) or "Network Scanner"


def _is_airscan_wsd(dev: str, desc: str = "") -> bool:
    """Indique si un périphérique sane-airscan utilise le protocole WSD."""
    if re.match(r"^airscan:(?:w\d+|wsd):", dev, re.IGNORECASE):
        return True
    return desc.lstrip().upper().startswith("WSD ")


def extract_scanner_model(device: str, label: str = "") -> str:
    """Extrait un nom de modèle normalisé (minuscules) pour rapprocher deux URIs d'un même scanner."""
    m_direct = AIRSCAN_DIRECT_RE.match(device)
    if m_direct:
        raw = m_direct.group(2)
    else:
        m_eph = AIRSCAN_EPHEMERAL_RE.match(device)
        if m_eph:
            raw = m_eph.group(3)
        elif label:
            raw = re.sub(r"\s*\([^)]*\)\s*$", "", label)
        else:
            raw = device
    return re.sub(r"\s+", " ", raw).strip().lower()


def _classify_scanner(dev: str, desc: str) -> tuple[str, str]:
    """Retourne (backend, libellé propre) pour un périphérique SANE."""
    if dev.startswith("airscan:"):
        m_direct = AIRSCAN_DIRECT_RE.match(dev)
        if m_direct:
            proto = m_direct.group(1).lower()
            clean = m_direct.group(2).strip()
            if proto == "wsd":
                return "airscan_wsd", f"{clean} (AirScan / WSD)"
            return "airscan", f"{clean} (AirScan / eSCL)"
        clean = re.sub(r"^(?:eSCL|WSD)\s+", "", desc.split(" ip=")[0]).strip()
        if _is_airscan_wsd(dev, desc):
            return "airscan_wsd", f"{clean} (AirScan / WSD)"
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


def _parse_airscan_discover(stdout: str) -> list[DiscoveredScanner]:
    """Parse la sortie de airscan-discover en URIs directes stables (eSCL IPv4 prioritaire)."""
    candidates: dict[str, list[tuple[str, str, str]]] = {}

    for raw_line in stdout.splitlines():
        line = raw_line.strip()
        if not line or line.startswith(("[", "#", ";")) or "=" not in line:
            continue
        name_part, rhs = line.split("=", 1)
        name = name_part.strip().strip('"').strip()
        rhs = rhs.strip()
        if not name or not rhs:
            continue

        proto = "escl"
        url = rhs
        if "," in rhs:
            left, right = rhs.rsplit(",", 1)
            right_low = right.strip().lower()
            if right_low in ("escl", "wsd"):
                url = left.strip()
                proto = right_low
        url = url.strip().strip('"').strip()
        if not url.lower().startswith(("http://", "https://", "unix://")):
            continue

        candidates.setdefault(name.lower(), []).append((name, url, proto))

    scanners: list[DiscoveredScanner] = []
    for entries in candidates.values():
        def _rank(item: tuple[str, str, str]) -> tuple[int, int, int, str]:
            _name, url, proto = item
            proto_rank = 0 if proto == "escl" else 1
            ip = _extract_valid_ipv4(url)
            if ip:
                addr_rank = 0
            elif url.lower().startswith("unix://"):
                addr_rank = 1
            else:
                addr_rank = 2
            scheme_rank = 0 if url.lower().startswith("http://") else 1
            return (proto_rank, addr_rank, scheme_rank, url)

        best_name, best_url, best_proto = min(entries, key=_rank)
        clean_name = _sanitize_airscan_name(best_name)
        ip = _extract_valid_ipv4(best_url)
        if best_proto == "escl":
            dev = f"airscan:escl:{clean_name}:{best_url}"
            backend = "airscan"
            label = f"{best_name} (AirScan / eSCL)"
        else:
            dev = f"airscan:wsd:{clean_name}:{best_url}"
            backend = "airscan_wsd"
            label = f"{best_name} (AirScan / WSD)"
        scanners.append(DiscoveredScanner(device=dev, label=label, backend=backend, ip=ip))

    return scanners


def _discover_airscan_direct() -> list[DiscoveredScanner]:
    """Découvre des URIs directes stables via airscan-discover (évite les index éphémères e0/w1)."""
    if not shutil.which("airscan-discover"):
        return []
    try:
        proc = subprocess.run(
            ["airscan-discover"],
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            timeout=6,
            check=False,
        )
        return _parse_airscan_discover(proc.stdout)
    except Exception:
        return []


def _extract_escl_model(xml_text: str) -> str:
    """Extrait <pwg:MakeAndModel> depuis une réponse XML eSCL ScannerCapabilities."""
    try:
        root = ET.fromstring(xml_text)
        for elem in root.iter():
            if elem.tag.endswith("MakeAndModel") and elem.text and elem.text.strip():
                return elem.text.strip()
    except ET.ParseError:
        pass
    m = re.search(r"<(?:\w+:)?MakeAndModel>([^<]+)</(?:\w+:)?MakeAndModel>", xml_text)
    return m.group(1).strip() if m else ""


def _probe_direct_escl(
    ip: str,
    fallback_name: str = "",
    timeout: float = 1.5,
) -> Optional[DiscoveredScanner]:
    """Interroge directement /eSCL/ScannerCapabilities en TCP (sans mDNS/WSD, compatible UFW)."""
    ip_clean = (ip or "").strip()
    if not ip_clean or _extract_valid_ipv4(ip_clean) != ip_clean:
        return None
    if not _has_sane_airscan():
        return None

    unverified_ssl = ssl._create_unverified_context()
    for scheme, port in (("http", 80), ("https", 443)):
        base_url = f"{scheme}://{ip_clean}:{port}/eSCL/"
        cap_url = f"{base_url}ScannerCapabilities"
        try:
            ctx = unverified_ssl if scheme == "https" else None
            req = urllib.request.Request(cap_url, headers={"User-Agent": "BrotherCenter"})
            with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
                if getattr(resp, "status", 200) != 200:
                    continue
                body = resp.read(65536).decode("utf-8", errors="replace")
        except Exception:
            continue

        if "ScannerCapabilities" not in body:
            continue

        model = _extract_escl_model(body) or fallback_name.strip() or f"Brother Scanner ({ip_clean})"
        clean_name = _sanitize_airscan_name(model)
        return DiscoveredScanner(
            device=f"airscan:escl:{clean_name}:{base_url}",
            label=f"{model} (AirScan / eSCL)",
            backend="airscan",
            ip=ip_clean,
        )

    return None


def _quick_brsane_scanners() -> list[DiscoveredScanner]:
    """Détection quasi instantanée des scanners Brother configurés via brsaneconfig."""
    scanners: list[DiscoveredScanner] = []
    for tool, prefix in (("brsaneconfig5", "brother5"), ("brsaneconfig4", "brother4"), ("brsaneconfig3", "brother3")):
        if not shutil.which(tool):
            continue
        try:
            proc = subprocess.run(
                [tool, "-q"],
                capture_output=True,
                encoding="utf-8",
                errors="replace",
                timeout=4,
                check=False,
            )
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


def _scanner_sort_key(s: DiscoveredScanner) -> tuple[int, int, str]:
    order = {
        "airscan": 0,
        "escl": 1,
        "brother5": 2,
        "brother4": 3,
        "brother3": 4,
        "airscan_wsd": 5,
        "other": 6,
    }
    # Préférer les URIs directes stables (airscan:escl:...) aux index éphémères (airscan:e0:...)
    is_ephemeral = 1 if AIRSCAN_EPHEMERAL_RE.match(s.device) else 0
    return (order.get(s.backend, 9), is_ephemeral, s.label.lower())


def list_scanners(
    use_full_probe: bool = True,
    printer_ip: Optional[str] = None,
) -> list[DiscoveredScanner]:
    """Liste les scanners disponibles en privilégiant des URIs AirScan/eSCL directes et stables."""
    scanners: list[DiscoveredScanner] = []
    seen: set[str] = set()
    direct_escl_ips: set[str] = set()
    direct_escl_models: set[str] = set()

    def _add(item: DiscoveredScanner) -> None:
        if item.device in seen:
            return
        seen.add(item.device)
        scanners.append(item)
        if item.backend == "airscan" and AIRSCAN_DIRECT_RE.match(item.device):
            if item.ip:
                direct_escl_ips.add(item.ip)
            norm = extract_scanner_model(item.device, item.label)
            if norm:
                direct_escl_models.add(norm)

    if not use_full_probe:
        brsane = _quick_brsane_scanners()
        candidate_ip = (printer_ip or "").strip() or next((s.ip for s in brsane if s.ip), None)
        if candidate_ip:
            direct = _probe_direct_escl(candidate_ip)
            if direct:
                _add(direct)
        for item in brsane:
            _add(item)
        scanners.sort(key=_scanner_sort_key)
        return scanners

    # 1. URIs directes stables via airscan-discover + sonde TCP directe si IP connue
    if _has_sane_airscan():
        for item in _discover_airscan_direct():
            _add(item)
        ip_hint = (printer_ip or "").strip()
        if ip_hint and ip_hint not in direct_escl_ips:
            direct = _probe_direct_escl(ip_hint)
            if direct:
                _add(direct)

    # 2. Sonde SANE complète (USB, escl:, brother3/4/5, scanners génériques)
    if shutil.which("scanimage"):
        try:
            proc = subprocess.run(
                ["scanimage", "-L"],
                capture_output=True,
                encoding="utf-8",
                errors="replace",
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
                ip = _extract_valid_ipv4(desc)
                backend, label = _classify_scanner(dev, desc)

                if AIRSCAN_EPHEMERAL_RE.match(dev):
                    norm_model = extract_scanner_model(dev, label)
                    if (ip and ip in direct_escl_ips) or (norm_model and norm_model in direct_escl_models):
                        # Remplacé par l'URI directe stable déjà trouvée
                        continue
                    if ip and _has_sane_airscan():
                        pretty_name = re.sub(r"\s*\([^)]*\)\s*$", "", label).strip()
                        upgraded = _probe_direct_escl(ip, fallback_name=pretty_name)
                        if upgraded:
                            _add(upgraded)
                            continue
                _add(DiscoveredScanner(device=dev, label=label, backend=backend, ip=ip))
        except Exception:
            pass

    if not scanners:
        brsane = _quick_brsane_scanners()
        candidate_ip = (printer_ip or "").strip() or next((s.ip for s in brsane if s.ip), None)
        if candidate_ip:
            direct = _probe_direct_escl(candidate_ip)
            if direct:
                _add(direct)
        for item in brsane:
            _add(item)

    scanners.sort(key=_scanner_sort_key)
    return scanners


def pick_fallback_scanner(
    failed_device: str,
    scanners: list[DiscoveredScanner],
) -> Optional[DiscoveredScanner]:
    """Choisit le meilleur scanner de remplacement après un échec d'ouverture de périphérique."""
    candidates = [s for s in scanners if s.device != failed_device]
    if not candidates:
        return None

    target_model = extract_scanner_model(failed_device)
    if target_model:
        # 1. Correspondance exacte ou par préfixe/sous-chaîne sur le nom de modèle
        matching = [
            s
            for s in candidates
            if (m := extract_scanner_model(s.device, s.label))
            and (m == target_model or target_model in m or m in target_model)
        ]
        if matching:
            matching.sort(key=_scanner_sort_key)
            return matching[0]

    candidates.sort(key=_scanner_sort_key)
    return candidates[0]
