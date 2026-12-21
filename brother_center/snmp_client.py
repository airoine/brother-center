"""Pure-Python RFC 3805 (Printer-MIB) SNMPv2c read-only client.

Requires zero third-party packages. Fails silently and quickly on USB printers,
offline printers, or networks where SNMP (UDP/161) is disabled.
"""

from __future__ import annotations

import socket
from dataclasses import dataclass, field
from typing import Any, Optional


# Standard RFC 3805 (Printer-MIB) OIDs — vendor-independent
OID_MARKER_LIFE_COUNT = "1.3.6.1.2.1.43.10.2.1.4"       # prtMarkerLifeCount (total impressions)
OID_SERIAL_NUMBER = "1.3.6.1.2.1.43.5.1.1.17"           # prtGeneralSerialNumber
OID_SUPPLY_TYPE = "1.3.6.1.2.1.43.11.1.1.5"             # prtMarkerSuppliesType
OID_SUPPLY_DESC = "1.3.6.1.2.1.43.11.1.1.6"             # prtMarkerSuppliesDescription
OID_SUPPLY_MAX = "1.3.6.1.2.1.43.11.1.1.8"              # prtMarkerSuppliesMaxCapacity
OID_SUPPLY_LEVEL = "1.3.6.1.2.1.43.11.1.1.9"            # prtMarkerSuppliesLevel

# RFC 3805 prtMarkerSuppliesType enum values that represent primary toner/ink
# (already displayed in the primary IPP supplies panel when IPP provides them)
PRIMARY_CONSUMABLE_TYPES = {3, 5, 6, 21}  # toner, ink, inkCartridge, tonerCartridge


@dataclass
class MaintenanceSupply:
    description: str
    supply_type: int
    percent: int = -1          # 0..100 when exact capacity is known, else -1
    status_ok: bool = True     # True when RFC 3805 reports -3 ("some remaining / OK")
    remaining: Optional[int] = None
    max_capacity: Optional[int] = None


@dataclass
class SnmpMaintenanceInfo:
    available: bool = False
    total_pages: Optional[int] = None
    serial_number: str = ""
    supplies: list[MaintenanceSupply] = field(default_factory=list)


def _encode_len(n: int) -> bytes:
    if n < 0x80:
        return bytes([n])
    b = n.to_bytes((n.bit_length() + 7) // 8, "big")
    return bytes([0x80 | len(b)]) + b


def _encode_int(v: int) -> bytes:
    if v == 0:
        b = b"\x00"
    else:
        nbytes = (v.bit_length() + 8) // 8
        b = v.to_bytes(nbytes, "big", signed=True)
    return b"\x02" + _encode_len(len(b)) + b


def _encode_str(s: str) -> bytes:
    b = s.encode("ascii", errors="ignore")
    return b"\x04" + _encode_len(len(b)) + b


def _encode_oid(oid_str: str) -> bytes:
    parts = [int(x) for x in oid_str.strip(".").split(".")]
    out = bytearray([40 * parts[0] + parts[1]])
    for p in parts[2:]:
        if p == 0:
            out.append(0)
        else:
            buf: list[int] = []
            while p > 0:
                buf.append((p & 0x7F) | 0x80)
                p >>= 7
            buf[0] &= 0x7F
            out.extend(reversed(buf))
    return b"\x06" + _encode_len(len(out)) + bytes(out)


def _encode_seq(tag: int, payload: bytes) -> bytes:
    return bytes([tag]) + _encode_len(len(payload)) + payload


def _decode_tlv(data: bytes, offset: int = 0) -> tuple[int, bytes, int]:
    tag = data[offset]
    offset += 1
    length = data[offset]
    offset += 1
    if length & 0x80:
        n = length & 0x7F
        length = int.from_bytes(data[offset : offset + n], "big")
        offset += n
    val = data[offset : offset + length]
    return tag, val, offset + length


def _decode_oid(raw: bytes) -> str:
    if not raw:
        return ""
    parts = [raw[0] // 40, raw[0] % 40]
    v = 0
    for byte in raw[1:]:
        v = (v << 7) | (byte & 0x7F)
        if not (byte & 0x80):
            parts.append(v)
            v = 0
    return ".".join(str(x) for x in parts)


def _decode_value(tag: int, raw: bytes) -> Any:
    if tag == 0x02:  # INTEGER
        return int.from_bytes(raw, "big", signed=True) if raw else 0
    if tag in (0x41, 0x42, 0x43):  # Counter32, Gauge32, TimeTicks
        return int.from_bytes(raw, "big", signed=False) if raw else 0
    if tag == 0x04:  # OCTET STRING
        return raw.decode("utf-8", errors="replace").strip("\x00 ").strip()
    if tag == 0x06:  # OBJECT IDENTIFIER
        return _decode_oid(raw)
    return None


def _snmp_getnext(sock: socket.socket, ip: str, oid: str, req_id: int, community: str = "public") -> tuple[str, int, Any]:
    vb = _encode_seq(0x30, _encode_oid(oid) + b"\x05\x00")
    vbl = _encode_seq(0x30, vb)
    pdu = _encode_seq(0xA1, _encode_int(req_id) + _encode_int(0) + _encode_int(0) + vbl)  # GetNextRequest
    msg = _encode_seq(0x30, _encode_int(1) + _encode_str(community) + pdu)  # SNMPv2c
    sock.sendto(msg, (ip, 161))
    resp, _ = sock.recvfrom(4096)

    _, seq, _ = _decode_tlv(resp, 0)
    _, _, off = _decode_tlv(seq, 0)      # version
    _, _, off = _decode_tlv(seq, off)    # community
    _, pdu_v, _ = _decode_tlv(seq, off)  # GetResponse PDU
    _, _, off = _decode_tlv(pdu_v, 0)    # request-id
    _, err_b, off = _decode_tlv(pdu_v, off)
    if err_b and int.from_bytes(err_b, "big", signed=True) != 0:
        return "", 0x82, None
    _, _, off = _decode_tlv(pdu_v, off)  # error-index
    _, vbl_v, _ = _decode_tlv(pdu_v, off)
    _, vb_v, _ = _decode_tlv(vbl_v, 0)
    _, oid_b, off = _decode_tlv(vb_v, 0)
    vtag, vval, _ = _decode_tlv(vb_v, off)
    return _decode_oid(oid_b), vtag, _decode_value(vtag, vval)


def _walk(sock: socket.socket, ip: str, base_oid: str, max_items: int = 24) -> list[tuple[str, Any]]:
    results: list[tuple[str, Any]] = []
    cur = base_oid
    prefix = base_oid + "."
    for idx in range(1, max_items + 1):
        try:
            oid, tag, val = _snmp_getnext(sock, ip, cur, req_id=idx)
        except OSError:
            break
        if not oid or not oid.startswith(prefix) or tag in (0x80, 0x81, 0x82):
            break
        results.append((oid, val))
        cur = oid
    return results


def parse_snmp_supplies(
    descs: list[tuple[str, Any]],
    types: list[tuple[str, Any]],
    maxes: list[tuple[str, Any]],
    levels: list[tuple[str, Any]],
    skip_primary_consumables: bool = True,
) -> list[MaintenanceSupply]:
    """Assemble RFC 3805 supply table entries into MaintenanceSupply items."""
    by_idx: dict[str, dict[str, Any]] = {}

    def _put(rows: list[tuple[str, Any]], field_name: str) -> None:
        for oid, val in rows:
            idx = oid.rsplit(".", 1)[-1]
            by_idx.setdefault(idx, {})[field_name] = val

    _put(descs, "desc")
    _put(types, "type")
    _put(maxes, "max")
    _put(levels, "level")

    items: list[MaintenanceSupply] = []
    for idx in sorted(by_idx, key=lambda x: int(x) if x.isdigit() else 999):
        row = by_idx[idx]
        desc = str(row.get("desc", "")).strip()
        if not desc:
            continue
        stype = int(row.get("type", 1)) if isinstance(row.get("type"), int) else 1
        if skip_primary_consumables and stype in PRIMARY_CONSUMABLE_TYPES:
            continue

        raw_max = row.get("max")
        raw_lvl = row.get("level")
        max_cap = int(raw_max) if isinstance(raw_max, int) and raw_max > 0 else None

        percent = -1
        status_ok = True
        remaining: Optional[int] = None

        if isinstance(raw_lvl, int):
            if raw_lvl >= 0 and max_cap:
                percent = max(0, min(100, round(raw_lvl * 100 / max_cap)))
                remaining = raw_lvl
                status_ok = percent > 10
            elif raw_lvl == 0:
                percent = 0
                status_ok = False
            elif raw_lvl == -3:
                # RFC 3805: -3 means "some remaining / OK"
                status_ok = True
            elif raw_lvl == -2:
                # RFC 3805: -2 means "unknown"
                continue

        items.append(
            MaintenanceSupply(
                description=desc,
                supply_type=stype,
                percent=percent,
                status_ok=status_ok,
                remaining=remaining,
                max_capacity=max_cap,
            )
        )
    return items


def query_snmp_maintenance(ip: Optional[str], timeout: float = 1.2) -> SnmpMaintenanceInfo:
    """Query RFC 3805 Printer-MIB counters & maintenance units. Never raises."""
    info = SnmpMaintenanceInfo()
    if not ip:
        return info

    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.settimeout(timeout)
    try:
        # Fast probe: total page counter first. If printer doesn't answer SNMP, bail out immediately.
        life_rows = _walk(sock, ip, OID_MARKER_LIFE_COUNT, max_items=4)
        serial_rows = _walk(sock, ip, OID_SERIAL_NUMBER, max_items=2) if life_rows else []
        if not life_rows and not serial_rows:
            return info

        info.available = True
        if life_rows and isinstance(life_rows[0][1], int) and life_rows[0][1] >= 0:
            info.total_pages = int(life_rows[0][1])
        if serial_rows and isinstance(serial_rows[0][1], str):
            info.serial_number = serial_rows[0][1].strip()

        descs = _walk(sock, ip, OID_SUPPLY_DESC, max_items=24)
        if descs:
            types = _walk(sock, ip, OID_SUPPLY_TYPE, max_items=24)
            maxes = _walk(sock, ip, OID_SUPPLY_MAX, max_items=24)
            levels = _walk(sock, ip, OID_SUPPLY_LEVEL, max_items=24)
            info.supplies = parse_snmp_supplies(descs, types, maxes, levels, skip_primary_consumables=True)
    except Exception:
        return info
    finally:
        sock.close()

    return info
