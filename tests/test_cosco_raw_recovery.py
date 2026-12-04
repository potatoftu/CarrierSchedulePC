import json
import tempfile
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

import cosco
import schedule_common as sc


class CoscoParseTests(unittest.TestCase):
    def setUp(self):
        self.start = date.today()

    def _leg(self, *, route_id="route-1", sequence=1, pod_code="NYC", pod="New York",
             etd=None, eta=None, **extra):
        etd = etd or (self.start + timedelta(days=2)).strftime("%Y-%m-%d 08:00")
        eta = eta or (self.start + timedelta(days=15)).strftime("%Y-%m-%d 12:00")
        leg = {
            "id": route_id,
            "legSequence": sequence,
            "polPortCode": "HPH",
            "podPortCode": pod_code,
            "pod": pod,
            "etd": etd,
            "eta": eta,
            "cutOff": (self.start + timedelta(days=1)).strftime("%Y-%m-%d 17:00"),
            "siCutoff": (self.start + timedelta(days=1)).strftime("%Y-%m-%d 12:00"),
            "service": "AWE4",
            "vessel": "COSCO SHIPPING",
            "extVoyage": "123E",
        }
        leg.update(extra)
        return leg

    def test_direct_routing_is_kept_with_cutoffs_and_voyage(self):
        body = {"data": {"content": {"data": [self._leg()]}}}
        stats = {}

        rows = cosco.parse(body, "HPH", "NYC", False, self.start, stats)

        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["ts_port"], "direct")
        self.assertEqual(rows[0]["pod"], "NYC")
        self.assertEqual(rows[0]["vessel"], "COSCO SHIPPING 123E / AWE4")
        self.assertIsNotNone(rows[0]["cy"])
        self.assertIsNotNone(rows[0]["si"])
        self.assertEqual(stats["routings"], 1)

    def test_transshipment_routing_uses_intermediate_port(self):
        first = self._leg(pod_code="SIN", pod="Singapore", sequence=1)
        second = self._leg(route_id=None, pod_code="NYC", pod="New York", sequence=2,
                           etd=(self.start + timedelta(days=8)).strftime("%Y-%m-%d 08:00"))
        body = {"data": {"content": {"data": [second, first]}}}

        rows = cosco.parse(body, "HPH", "NYC", True, self.start)

        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["ts_port"], "Singapore")
        self.assertIn("COSCO SHIPPING 123E + COSCO SHIPPING 123E", rows[0]["vessel"])

    def test_transshipment_is_excluded_when_route_is_direct_only(self):
        first = self._leg(pod_code="SIN", pod="Singapore", sequence=1)
        second = self._leg(route_id=None, pod_code="NYC", pod="New York", sequence=2)
        body = {"data": {"content": {"data": [first, second]}}}
        stats = {}

        rows = cosco.parse(body, "HPH", "NYC", False, self.start, stats)

        self.assertEqual(rows, [])
        self.assertIn("transshipment (route is direct only)", stats)

    def test_wrong_destination_port_is_rejected(self):
        body = {"data": {"content": {"data": [self._leg(pod_code="SAV", pod="Savannah")]}}}
        stats = {}

        rows = cosco.parse(body, "HPH", "NYC", True, self.start, stats)

        self.assertEqual(rows, [])
        self.assertTrue(any("ends at" in reason for reason in stats))

    def test_missing_dates_are_skipped(self):
        body = {"data": {"content": {"data": [self._leg(etd="not-a-date")]}}}
        stats = {}

        rows = cosco.parse(body, "HPH", "NYC", True, self.start, stats)

        self.assertEqual(rows, [])
        self.assertIn("missing dates", stats)


class RawRecoveryTests(unittest.TestCase):
    def _cosco_body(self):
        start = date.today()
        return {"data": {"content": {"data": [{
            "id": "route-raw",
            "legSequence": 1,
            "polPortCode": "HPH",
            "podPortCode": "NYC",
            "pod": "New York",
            "etd": (start + timedelta(days=2)).strftime("%Y-%m-%d 08:00"),
            "eta": (start + timedelta(days=15)).strftime("%Y-%m-%d 12:00"),
            "cutOff": (start + timedelta(days=1)).strftime("%Y-%m-%d 17:00"),
            "siCutoff": (start + timedelta(days=1)).strftime("%Y-%m-%d 12:00"),
            "service": "AWE4",
            "vessel": "COSCO SHIPPING",
            "extVoyage": "123E",
        }]}}}

    def test_raw_filename_timestamp_pattern_matches_cosco_filename(self):
        filename = "HPH_NYC_20261204_101530.json"

        match = sc.re.compile(r"_(\d{8}_\d{6})(?:_routings)?\.(?:json|html|pdf)$", sc.re.I).search(filename)

        self.assertIsNotNone(match)
        self.assertEqual(match.group(1), "20261204_101530")

    def test_recover_from_raw_calls_cosco_parser_and_writes_parsed_route(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            workbook = root / "Schedule_template.xlsx"
            raw_dir = root / "raw_COSCO"
            raw_dir.mkdir()
            raw_file = raw_dir / f"HPH_NYC_{datetime.now():%Y%m%d_%H%M%S}.json"
            raw_file.write_text(json.dumps(self._cosco_body()), encoding="utf-8")
            writes = []

            def capture_write(xlsx, routes, carrier, **kwargs):
                writes.append((Path(xlsx), routes, carrier, kwargs))
                return []

            with patch.object(sc, "_load_carrier_module", return_value=cosco), \
                    patch.object(sc, "write_workbook", side_effect=capture_write):
                recovered = sc._recover_from_raw(workbook, keep_raw=True)

            self.assertTrue(recovered)
            self.assertEqual(len(writes), 1)
            written_xlsx, route_data, carrier, options = writes[0]
            self.assertEqual(written_xlsx, workbook)
            self.assertEqual(carrier, "COSCO")
            self.assertIn(("HPH", "NYC"), route_data)
            self.assertEqual(len(route_data[("HPH", "NYC")]), 1)
            self.assertEqual(route_data[("HPH", "NYC")][0]["vessel"], "COSCO SHIPPING 123E / AWE4")
            self.assertFalse(options["backup"])
            self.assertTrue(raw_file.exists(), "keep_raw=True should leave the raw fixture intact")

    def test_invalid_raw_json_does_not_report_recovery(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            (root / "raw_COSCO").mkdir()
            raw_file = root / "raw_COSCO" / f"HPH_NYC_{datetime.now():%Y%m%d_%H%M%S}.json"
            raw_file.write_text("{broken json", encoding="utf-8")

            with patch.object(sc, "_load_carrier_module", return_value=cosco), \
                    patch.object(sc, "write_workbook") as write_workbook:
                recovered = sc._recover_from_raw(root / "Schedule_template.xlsx", keep_raw=True)

            self.assertFalse(recovered)
            write_workbook.assert_not_called()
            self.assertTrue(raw_file.exists())


if __name__ == "__main__":
    unittest.main()
