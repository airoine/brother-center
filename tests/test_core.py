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

from brother_center.discovery import BRSANE_LINE_RE, _classify_scanner, _extract_valid_ipv4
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
    _parse_ipptool_output,
    format_uptime,
    translate_reason,
)
from brother_center.printer import PrintOptions, build_cups_options, generate_color_test_page
from brother_center.scanner import (
    ScannedPage,
    ScanOptions,
    ScannerController,
    export_pages_images,
    export_pages_pdf,
    rotate_page_image,
)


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
            _classify_scanner("brother5:net1;dev0", "Brother DCP-L3560CDW DCP-L3560CDW"),
            ("brother5", "Brother DCP-L3560CDW (Brother Driver)"),
        )
        self.assertEqual(
            _classify_scanner("brother4:bus2;dev3", "Brother MFC-J491DW"),
            ("brother4", "Brother MFC-J491DW (USB)"),
        )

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
                orientation="landscape",
            )
        )
        self.assertEqual(opts["copies"], "3")
        self.assertEqual(opts["page-ranges"], "1-2,4")
        self.assertEqual(opts["ColorModel"], "Gray")
        self.assertEqual(opts["sides"], "two-sided-long-edge")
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


if __name__ == "__main__":
    unittest.main()
