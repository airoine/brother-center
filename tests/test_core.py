"""Offline unit tests for Brother Center (runnable in GitHub Actions CI)."""

from __future__ import annotations

import json
import os
import re
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from brother_center.discovery import (
    BRSANE_LINE_RE,
    DiscoveredScanner,
    _classify_scanner,
    _extract_escl_model,
    _extract_valid_ipv4,
    _parse_airscan_discover,
    list_scanners,
    pick_fallback_scanner,
)
from brother_center.i18n import (
    LOCALES_DIR,
    available_languages,
    detect_system_language,
    init_language,
    tr,
)
from brother_center.ipp_client import (
    _build_toners,
    _clean_lang_tag,
    _parse_input_trays,
    _parse_ipptool_output,
    format_uptime,
    translate_reason,
)
from brother_center.printer import PrintOptions, build_cups_options, generate_color_test_page
from brother_center.scanner import (
    ScanOptions,
    ScannedPage,
    ScannerController,
    compose_id_card_pdf,
    crop_page_image,
    export_pages_images,
    export_pages_pdf,
    is_stale_device_open_error,
    rotate_page_image,
)
from brother_center.snmp_client import _decode_oid, _encode_oid, parse_snmp_supplies, query_snmp_maintenance


SAMPLE_IPPTOOL = """
"/usr/share/cups/ipptool/get-printer-attributes.test":
    Get-Printer-Attributes:
        printer-name (nameWithoutLanguage) = BRW001122334455
        printer-make-and-model (textWithoutLanguage) = Brother DCP-L3560CDW series
        printer-state (enum) = idle
        printer-state-reasons (keyword) = none
        printer-up-time (integer) = 90061
        printer-alert-description (textWithLanguage) = Veille[fr]
        marker-colors (1setOf nameWithoutLanguage) = #000000,#00FFFF,#FF00FF,#FFFF00
        marker-levels (1setOf integer) = 80,60,5,40
        marker-low-levels (1setOf integer) = 10,10,10,10
        marker-high-levels (1setOf integer) = 100,100,100,100
        marker-names (1setOf nameWithoutLanguage) = BK,C,M,Y
        marker-types (1setOf keyword) = toner,toner,toner,toner
"""

PLACEHOLDER_RE = re.compile(r"\{([a-zA-Z0-9_]+)\}")


class TestI18n(unittest.TestCase):
    def tearDown(self) -> None:
        init_language("en")

    def test_required_locales_exist(self) -> None:
        codes = {code for code, _ in available_languages()}
        self.assertTrue({"en", "fr", "es", "de"}.issubset(codes))

    def test_locale_key_and_placeholder_parity(self) -> None:
        with (LOCALES_DIR / "en.json").open("r", encoding="utf-8") as fh:
            en_data = json.load(fh)
        en_keys = set(en_data.keys())

        for code, _ in available_languages():
            with (LOCALES_DIR / f"{code}.json").open("r", encoding="utf-8") as fh:
                data = json.load(fh)
            keys = set(data.keys())
            missing = en_keys - keys
            extra = keys - en_keys
            self.assertEqual(missing, set(), f"Missing keys in {code}.json: {sorted(missing)}")
            self.assertEqual(extra, set(), f"Unexpected extra keys in {code}.json: {sorted(extra)}")
            for k, en_val in en_data.items():
                self.assertEqual(
                    set(PLACEHOLDER_RE.findall(en_val)),
                    set(PLACEHOLDER_RE.findall(data[k])),
                    f"Placeholder mismatch for key '{k}' in {code}.json",
                )

    def test_detect_system_language(self) -> None:
        cases = [
            ({"LANG": "fr_FR.UTF-8"}, "fr"),
            ({"LANG": "es_ES.UTF-8"}, "es"),
            ({"LANG": "de_DE.UTF-8"}, "de"),
            ({"LANG": "en_GB.UTF-8"}, "en"),
            ({"LANG": "ja_JP.UTF-8"}, "en"),
            ({"LANGUAGE": "de_AT:en", "LANG": "fr_FR.UTF-8"}, "de"),
        ]
        for env, expected in cases:
            with patch.dict(os.environ, env, clear=True), patch("locale.getlocale", return_value=(None, None)):
                self.assertEqual(detect_system_language(), expected)

    def test_translation_lookup(self) -> None:
        init_language("fr")
        self.assertEqual(tr("tab.scan"), "Scanner")
        init_language("es")
        self.assertEqual(tr("tab.print"), "Imprimir")
        init_language("de")
        self.assertEqual(tr("tab.settings"), "Einstellungen")
        init_language("en")
        self.assertEqual(tr("tab.dashboard"), "Dashboard")


class TestIppClient(unittest.TestCase):
    def setUp(self) -> None:
        init_language("fr")

    def test_parse_ipptool_output(self) -> None:
        attrs = _parse_ipptool_output(SAMPLE_IPPTOOL)
        self.assertEqual(attrs["printer-state"], "idle")
        self.assertEqual(attrs["marker-names"], "BK,C,M,Y")
        self.assertEqual(_clean_lang_tag(attrs["printer-alert-description"]), "Veille")

    def test_build_toners_color_and_mono(self) -> None:
        color = _build_toners(["BK", "C", "M", "Y"], [], [80, 60, 5, 40], [10, 10, 10, 10], [100] * 4, ["toner"] * 4)
        self.assertEqual(len(color), 4)
        self.assertFalse(color[0].is_low)
        self.assertTrue(color[2].is_low)
        self.assertEqual(color[1].label, "Cyan (C)")

        mono = _build_toners([], [], [75], [10], [100], ["toner"])
        self.assertEqual(len(mono), 1)
        self.assertEqual(mono[0].code, "BK")
        self.assertEqual(mono[0].level, 75)

    def test_helpers(self) -> None:
        self.assertEqual(format_uptime(90061), "1 j 1 h 1 min")
        self.assertEqual(format_uptime(None), "—")
        self.assertEqual(translate_reason("toner-low-warning"), "Niveau de toner faible")

    def test_parse_input_trays(self) -> None:
        raw = (
            "name=AUTO;maxcapacity=250;level=-3;mediatype=stationery;,"
            "name=MANUAL\\ TRAY;maxcapacity=1;level=0;mediatype=stationery;,"
            "name=TRAY1;maxcapacity=250;level=-3;mediatype=stationery;"
        )
        trays = _parse_input_trays(raw)
        self.assertEqual(len(trays), 2)
        self.assertEqual(trays[0].name, "MANUAL TRAY")
        self.assertTrue(trays[0].is_empty)
        self.assertEqual(trays[1].name, "TRAY1")
        self.assertEqual(trays[1].max_capacity, 250)
        self.assertFalse(trays[1].is_empty)


class TestSnmpClient(unittest.TestCase):
    def test_oid_roundtrip(self) -> None:
        oid = "1.3.6.1.2.1.43.10.2.1.4.1.1"
        encoded = _encode_oid(oid)
        self.assertEqual(encoded[0], 0x06)
        self.assertEqual(_decode_oid(encoded[2:]), oid)

    def test_parse_snmp_supplies(self) -> None:
        descs = [
            ("1.3.6.1.2.1.43.11.1.1.6.1.1", "Black Toner Cartridge"),
            ("1.3.6.1.2.1.43.11.1.1.6.1.2", "Waste Toner Box"),
            ("1.3.6.1.2.1.43.11.1.1.6.1.3", "Belt Unit"),
            ("1.3.6.1.2.1.43.11.1.1.6.1.4", "Black Drum Unit"),
        ]
        types = [
            ("1.3.6.1.2.1.43.11.1.1.5.1.1", 3),  # toner -> skipped
            ("1.3.6.1.2.1.43.11.1.1.5.1.2", 4),  # wasteToner
            ("1.3.6.1.2.1.43.11.1.1.5.1.3", 1),  # belt
            ("1.3.6.1.2.1.43.11.1.1.5.1.4", 9),  # opc/drum
        ]
        maxes = [
            ("1.3.6.1.2.1.43.11.1.1.8.1.1", -2),
            ("1.3.6.1.2.1.43.11.1.1.8.1.2", -2),
            ("1.3.6.1.2.1.43.11.1.1.8.1.3", 50000),
            ("1.3.6.1.2.1.43.11.1.1.8.1.4", 20000),
        ]
        levels = [
            ("1.3.6.1.2.1.43.11.1.1.9.1.1", -3),
            ("1.3.6.1.2.1.43.11.1.1.9.1.2", -3),
            ("1.3.6.1.2.1.43.11.1.1.9.1.3", 45000),
            ("1.3.6.1.2.1.43.11.1.1.9.1.4", 1000),
        ]
        items = parse_snmp_supplies(descs, types, maxes, levels)
        self.assertEqual(len(items), 3)
        self.assertEqual(items[0].description, "Waste Toner Box")
        self.assertEqual(items[0].percent, -1)
        self.assertTrue(items[0].status_ok)
        self.assertEqual(items[1].percent, 90)
        self.assertTrue(items[1].status_ok)
        self.assertEqual(items[2].percent, 5)
        self.assertFalse(items[2].status_ok)

    def test_snmp_no_ip_returns_unavailable(self) -> None:
        res = query_snmp_maintenance(None)
        self.assertFalse(res.available)


class TestDiscovery(unittest.TestCase):
    def setUp(self) -> None:
        init_language("en")

    def test_extract_valid_ipv4(self) -> None:
        self.assertEqual(_extract_valid_ipv4("http://192.168.1.42:80/eSCL/"), "192.168.1.42")
        self.assertIsNone(_extract_valid_ipv4("http://127.0.0.1:631/printers/test"))

    def test_classify_scanners(self) -> None:
        self.assertEqual(
            _classify_scanner("airscan:e0:Brother", "eSCL Brother MFC-L2710DW ip=192.168.1.20"),
            ("airscan", "Brother MFC-L2710DW (AirScan / eSCL)"),
        )
        self.assertEqual(
            _classify_scanner("airscan:w1:Brother DCP-L3560CDW series", "WSD Brother DCP-L3560CDW series ip=192.0.2.46"),
            ("airscan_wsd", "Brother DCP-L3560CDW series (AirScan / WSD)"),
        )
        self.assertEqual(
            _classify_scanner(
                "airscan:escl:Brother DCP-L3560CDW series:http://192.0.2.46:80/eSCL/",
                "",
            ),
            ("airscan", "Brother DCP-L3560CDW series (AirScan / eSCL)"),
        )
        self.assertEqual(
            _classify_scanner("brother5:net1;dev0", "Brother DCP-L3560CDW DCP-L3560CDW"),
            ("brother5", "Brother DCP-L3560CDW (Brother Driver)"),
        )
        self.assertEqual(
            _classify_scanner("brother4:bus2;dev3", "Brother MFC-J491DW"),
            ("brother4", "Brother MFC-J491DW (USB)"),
        )

    def test_parse_airscan_discover_prefers_ipv4_escl(self) -> None:
        sample = """
[devices]
  Brother DCP-L3560CDW series = https://[fe80::1%253]:443/eSCL/, eSCL
  Brother DCP-L3560CDW series = https://192.0.2.46:443/eSCL/, eSCL
  Brother DCP-L3560CDW series = http://192.0.2.46:80/eSCL/, eSCL
  Brother DCP-L3560CDW series = http://192.0.2.46:80/WebServices/ScannerService, WSD
  Legacy WSD Only = http://192.0.2.50:80/WebServices/ScannerService, WSD
"""
        found = _parse_airscan_discover(sample)
        self.assertEqual(len(found), 2)
        by_ip = {s.ip: s for s in found}
        self.assertEqual(
            by_ip["192.0.2.46"].device,
            "airscan:escl:Brother DCP-L3560CDW series:http://192.0.2.46:80/eSCL/",
        )
        self.assertEqual(by_ip["192.0.2.46"].backend, "airscan")
        self.assertEqual(
            by_ip["192.0.2.50"].device,
            "airscan:wsd:Legacy WSD Only:http://192.0.2.50:80/WebServices/ScannerService",
        )
        self.assertEqual(by_ip["192.0.2.50"].backend, "airscan_wsd")

    def test_extract_escl_model(self) -> None:
        xml = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<scan:ScannerCapabilities xmlns:scan="http://schemas.hp.com/imaging/escl/2011/05/03" '
            'xmlns:pwg="http://www.pwg.org/schemas/2010/12/sm">'
            "<pwg:MakeAndModel>Brother DCP-L3560CDW series</pwg:MakeAndModel>"
            "</scan:ScannerCapabilities>"
        )
        self.assertEqual(_extract_escl_model(xml), "Brother DCP-L3560CDW series")

    def test_list_scanners_replaces_ephemeral_w1_with_direct_escl(self) -> None:
        direct_entry = DiscoveredScanner(
            device="airscan:escl:Brother DCP-L3560CDW series:http://192.0.2.46:80/eSCL/",
            label="Brother DCP-L3560CDW series (AirScan / eSCL)",
            backend="airscan",
            ip="192.0.2.46",
        )
        scanimage_out = (
            "device `brother5:net1;dev0' is a Brother DCP-L3560CDW DCP-L3560CDW\n"
            "device `airscan:w1:Brother DCP-L3560CDW series' is a WSD Brother DCP-L3560CDW series ip=192.0.2.46\n"
        )

        class _FakeProc:
            stdout = scanimage_out

        with (
            patch("brother_center.discovery._has_sane_airscan", return_value=True),
            patch("brother_center.discovery._discover_airscan_direct", return_value=[direct_entry]),
            patch("shutil.which", return_value="/usr/bin/scanimage"),
            patch("subprocess.run", return_value=_FakeProc()),
        ):
            scanners = list_scanners(use_full_probe=True, printer_ip="192.0.2.46")

        devs = [s.device for s in scanners]
        self.assertEqual(devs[0], direct_entry.device)
        self.assertIn("brother5:net1;dev0", devs)
        self.assertNotIn("airscan:w1:Brother DCP-L3560CDW series", devs)

    def test_pick_fallback_scanner(self) -> None:
        direct = DiscoveredScanner(
            device="airscan:escl:Brother DCP-L3560CDW series:http://192.0.2.46:80/eSCL/",
            label="Brother DCP-L3560CDW series (AirScan / eSCL)",
            backend="airscan",
            ip="192.0.2.46",
        )
        br5 = DiscoveredScanner(
            device="brother5:net1;dev0",
            label="Brother DCP-L3560CDW (Brother Driver)",
            backend="brother5",
            ip="192.0.2.46",
        )
        stale = DiscoveredScanner(
            device="airscan:w1:Brother DCP-L3560CDW series",
            label="Brother DCP-L3560CDW series (AirScan / WSD)",
            backend="airscan_wsd",
            ip="192.0.2.46",
        )
        picked = pick_fallback_scanner(stale.device, [stale, br5, direct])
        self.assertIsNotNone(picked)
        assert picked is not None
        self.assertEqual(picked.device, direct.device)

    def test_brsane_line_regex(self) -> None:
        m = BRSANE_LINE_RE.match("* HL-L2390DW [   192.168.0.55]  HL-L2390DW")
        self.assertIsNotNone(m)
        assert m is not None
        self.assertEqual(m.group(1).strip(), "HL-L2390DW")
        self.assertEqual(m.group(2), "192.168.0.55")


class TestPrinter(unittest.TestCase):
    def test_build_cups_options(self) -> None:
        opts = build_cups_options(
            PrintOptions(
                copies=3,
                page_ranges="1-2, 4",
                color_mode="monochrome",
                sides="two-sided-long-edge",
                media_source="manual",
                number_up=2,
                orientation="landscape",
            )
        )
        self.assertEqual(opts["copies"], "3")
        self.assertEqual(opts["page-ranges"], "1-2,4")
        self.assertEqual(opts["ColorModel"], "Gray")
        self.assertEqual(opts["sides"], "two-sided-long-edge")
        self.assertEqual(opts["media-source"], "manual")
        self.assertEqual(opts["number-up"], "2")
        self.assertEqual(opts["orientation-requested"], "4")

    def test_generate_test_pages(self) -> None:
        for color_ok in (True, False):
            pdf = generate_color_test_page("TestPrinter", ip="192.0.2.10", color_supported=color_ok)
            self.assertTrue(pdf.is_file())
            self.assertGreater(pdf.stat().st_size, 5000)


class TestScanner(unittest.TestCase):
    @patch("shutil.which", return_value="/usr/bin/scanimage")
    def test_build_commands_for_backends(self, _mock_which) -> None:
        ctrl = ScannerController()
        try:
            cmd_air = ctrl._build_command(
                ScanOptions(device="airscan:e0:Test", backend="airscan", source="adf", mode="color", dpi=300),
                Path("/tmp/page_%04d.png"),
                is_batch=True,
            )
            self.assertIn("ADF", cmd_air)
            self.assertIn("--batch=/tmp/page_%04d.png", cmd_air)

            cmd_br4 = ctrl._build_command(
                ScanOptions(device="brother4:net1;dev0", backend="brother4", source="flatbed", mode="bw", dpi=200),
                Path("/tmp/page_0001.png"),
                is_batch=False,
            )
            self.assertIn("Black & White", cmd_br4)
            self.assertIn("FlatBed", cmd_br4)
        finally:
            ctrl.cleanup()

    def test_rotate_and_export(self) -> None:
        with tempfile.TemporaryDirectory(prefix="bc-unit-") as tmp:
            tdir = Path(tmp)
            p1, p2 = tdir / "p1.png", tdir / "p2.png"
            Image.new("RGB", (300, 500), "white").save(p1)
            Image.new("RGB", (300, 500), "lightgray").save(p2)

            sp1, sp2 = ScannedPage(p1, 300), ScannedPage(p2, 300)
            rotate_page_image(sp1, 90)
            with Image.open(sp1.path) as im:
                self.assertEqual(im.size, (500, 300))

            pdf = export_pages_pdf([sp1, sp2], tdir / "doc.pdf")
            self.assertTrue(pdf.is_file())
            self.assertGreater(pdf.stat().st_size, 1000)

            jpgs = export_pages_images([sp1, sp2], tdir / "img.jpg", fmt="JPEG")
            self.assertEqual(len(jpgs), 2)
            self.assertTrue(all(f.is_file() for f in jpgs))

            # Crop & ID card layout
            crop_page_image(sp1, 0.1, 0.1, 0.9, 0.9)
            with Image.open(sp1.path) as im:
                self.assertEqual(im.size, (400, 240))

            id_pdf = compose_id_card_pdf(sp1, sp2, tdir / "id_card.pdf")
            self.assertTrue(id_pdf.is_file())
            self.assertGreater(id_pdf.stat().st_size, 1000)

    def test_stale_device_open_error_detection(self) -> None:
        self.assertTrue(
            is_stale_device_open_error(
                "scanimage: open of device airscan:w1:Brother DCP-L3560CDW series failed: Invalid argument"
            )
        )
        self.assertFalse(
            is_stale_device_open_error(
                "scanimage: setting of option --resolution failed (Invalid argument)"
            )
        )

    @patch("shutil.which", return_value="/usr/bin/scanimage")
    def test_scan_auto_recovers_from_stale_airscan_w1(self, _mock_which) -> None:
        ctrl = ScannerController()
        calls: list[list[str]] = []

        def fake_run(cmd: list[str]) -> tuple[int, str]:
            calls.append(cmd)
            if len(calls) == 1:
                return (
                    1,
                    "scanimage: open of device airscan:w1:Brother DCP-L3560CDW series failed: Invalid argument",
                )
            out_idx = cmd.index("-o") + 1
            Image.new("RGB", (100, 140), "white").save(cmd[out_idx], "PNG")
            return 0, ""

        try:
            with patch.object(ctrl, "_run_scanimage", side_effect=fake_run):
                pages = ctrl.scan(
                    ScanOptions(
                        device="airscan:w1:Brother DCP-L3560CDW series",
                        backend="airscan_wsd",
                        source="flatbed",
                        mode="color",
                        dpi=300,
                    ),
                    resolve_fallback=lambda _old: (
                        "airscan:escl:Brother DCP-L3560CDW series:http://192.0.2.46:80/eSCL/",
                        "airscan",
                    ),
                )
            self.assertEqual(len(pages), 1)
            self.assertEqual(len(calls), 2)
            self.assertIn("airscan:w1:Brother DCP-L3560CDW series", calls[0])
            self.assertIn(
                "airscan:escl:Brother DCP-L3560CDW series:http://192.0.2.46:80/eSCL/",
                calls[1],
            )
        finally:
            ctrl.cleanup()

    @patch("shutil.which", return_value="/usr/bin/scanimage")
    def test_adf_open_failure_not_misreported_as_no_adf(self, _mock_which) -> None:
        init_language("en")
        ctrl = ScannerController()
        err_text = "scanimage: open of device airscan:w1:Brother DCP-L3560CDW series failed: Invalid argument"
        try:
            with patch.object(ctrl, "_run_scanimage", return_value=(1, err_text)):
                with self.assertRaises(RuntimeError) as ctx:
                    ctrl.scan(
                        ScanOptions(
                            device="airscan:w1:Brother DCP-L3560CDW series",
                            backend="airscan_wsd",
                            source="adf",
                            mode="color",
                            dpi=300,
                        )
                    )
            self.assertIn("open of device", str(ctx.exception))
        finally:
            ctrl.cleanup()


if __name__ == "__main__":
    unittest.main()
