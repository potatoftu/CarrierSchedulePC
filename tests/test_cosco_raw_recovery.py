import json
import tempfile
import unittest
from datetime import date
from pathlib import Path

import cosco
import schedule_common as sc


class CoscoParseTests(unittest.TestCase):
    def _routing(self, *, pod_port_code="NYC", leg_sequence=1, pod="New York"):
        return {
            "id": "route-1",
            "legSequence": leg_sequence,
            "polPortCode": "HPH",
            "podPortCode": pod_port_code,
            "pod": pod,
            "etd": "2026-12-10 08:00",
            "eta": "2027-01-05 12:00",
            "cutOff": "2026-12-08 17:00",
            "siCutoff": "2026-12-09 12:00",
            "service": "AWE4",
            "vessel": "COSCO SHIPPING",
            "extVoyage": "123E",
        }

    def test_direct_routing_is_kept(self):
        body = {"data": {"content": {"data": [self._routing()]}}}
        stats = {}
        rows = cosco.parse(body, "HPH", "NYC", False, date(2026, 12, 1), stats)

        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["ts_port"], "direct")
        self.assertEqual(rows[0]["pod"], "NYC")
        self.assertEqual(stats["routings"], 1)

    def test_transshipment_routing_uses_all_multi_leg_ports(self):
        first = self._routing(pod_port_code="SIN", pod="Singapore", leg_sequence=1)
        second = self._routing(pod_port_code="NYC", pod="New York", leg_sequence=2)
        second["id"] = None
        body = {"data": {"content": {"data": [first, second]}}}

        rows = cosco.parse(body, "HPH", "NYC", True, date(2026, 12, 1))

        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["ts_port"], "Singapore")

    def test_wrong_destination_port_is_skipped(self):
        body = {"data": {"content": {"data": [self._routing(pod_port_code="SAV", pod="Savannah")]}}}
        stats = {}
        rows = cosco.parse(body, "HPH", "NYC", True, date(2026, 12, 1), stats)

        self.assertEqual(rows, [])
        self.assertTrue(any("ends at" in reason for reason in stats))


class RawRecoveryTests(unittest.TestCase):
    def test_raw_cosco_filename_matches_timestamp_regex(self):
        raw_regex = sc.re.compile(r"_(\d{8}_\d{6})(?:_routings)?\.(?:json|html|pdf)$", sc.re.I)
        filename = "HPH_NYC_20261204_101530.json"

        match = raw_regex.search(filename)

        self.assertIsNotNone(match)
        self.assertEqual(match.group(1), "20261204_101530")

    def test_cosco_raw_json_can_be_parsed_by_recovery_module(self):
        body = {"data": {"content": {"data": [{
            "id": "route-1", "legSequence": 1, "polPortCode": "HPH",
            "podPortCode": "NYC", "pod": "New York", "etd": "2026-12-10 08:00",
            "eta": "2027-01-05 12:00", "cutOff": "2026-12-08 17:00",
            "siCutoff": "2026-12-09 12:00", "service": "AWE4",
            "vessel": "COSCO SHIPPING", "extVoyage": "123E",
        }]}}}
        with tempfile.TemporaryDirectory() as temp_dir:
            raw_file = Path(temp_dir) / "HPH_NYC_20261204_101530.json"
            raw_file.write_text(json.dumps(body), encoding="utf-8")
            recovered = json.loads(raw_file.read_text(encoding="utf-8"))

        rows = cosco.parse(recovered, "HPH", "NYC", False, date(2026, 12, 1))
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["vessel"].startswith("COSCO SHIPPING 123E"), True)


if __name__ == "__main__":
    unittest.main()
