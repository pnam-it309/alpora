"""Unit tests for developer_metrics and ical_sync services."""

from __future__ import annotations

import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from poly_shell.core.state import ConfigError
from poly_shell.services import developer_metrics as dm
from poly_shell.services.ical_sync import (
    escape_ics,
    export_to_ics,
    import_from_ics,
    parse_ics_date_time,
    parse_ics_trigger,
    unfold_ics,
    unescape_ics,
)


class DeveloperMetricsAndIcalTests(unittest.TestCase):
    def tearDown(self):
        dm._last_cpu_times = None
        dm._last_cpu_percent = 0.0
        dm._cached_cpu_model = None
        dm._gpu_cache = None
        dm._gpu_cache_time = 0.0
        dm._nvidia_smi_path = None
        dm._nvidia_smi_checked = False
        dm._processes_cache = ([], [])
        dm._processes_cache_time = 0.0

    def test_number_and_cpu_percent_delta(self):
        self.assertIsNone(dm._number("N/A"))
        self.assertIsNone(dm._number(-5))
        self.assertEqual(dm._number("42.36"), 42.4)

        with patch.object(dm, "_read_cpu_times", side_effect=[(1000, 400), (1100, 440), None]):
            self.assertEqual(dm._cpu_percent(), 0.0)
            self.assertEqual(dm._cpu_percent(), 60.0)
            self.assertIsNone(dm._cpu_percent())

    def test_gpu_nvidia_and_unavailable_fallback(self):
        proc = SimpleNamespace(stdout="NVIDIA RTX 4060, 2048, 8192, 55, 45.2\n")
        with patch("shutil.which", return_value="/usr/bin/nvidia-smi"), patch("subprocess.run", return_value=proc):
            gpu = dm._gpu()
        self.assertTrue(gpu["available"])
        self.assertEqual(gpu["provider"], "NVIDIA")
        self.assertEqual(gpu["utilization_percent"], 25.0)
        self.assertEqual(gpu["temperature_c"], 55.0)

        dm._gpu_cache = None
        dm._gpu_cache_time = 0.0
        dm._nvidia_smi_checked = False
        with (
            patch("shutil.which", return_value=None),
            patch.object(Path, "glob", return_value=[]),
        ):
            gpu_none = dm._gpu()
        self.assertFalse(gpu_none["available"])
        self.assertEqual(gpu_none["provider"], "")

    def test_processes_and_snapshot_handles_errors(self):
        ps_out = "  101 python3 12.5 3.4\n  bad line\n  102 kitty 4.0 8.2\n"
        with patch("subprocess.run", return_value=SimpleNamespace(stdout=ps_out)):
            top_cpu, top_mem = dm._processes()
        self.assertEqual(top_cpu[0]["pid"], 101)
        self.assertEqual(top_mem[0]["pid"], 102)

        dm._processes_cache = ([], [])
        dm._processes_cache_time = 0.0
        with patch("subprocess.run", side_effect=subprocess.SubprocessError("ps failed")):
            self.assertEqual(dm._processes(), ([], []))

        with tempfile.TemporaryDirectory():
            snap = dm.snapshot()
        for key in ("sampled_at", "hostname", "cpu", "memory", "gpu", "network", "disk", "uptime_seconds"):
            self.assertIn(key, snap)

    def test_ical_escape_unfold_and_parsers(self):
        raw = "SUMMARY:Hello\\, World\\; Line1\r\n  Line2"
        self.assertEqual(unfold_ics(raw), ["SUMMARY:Hello\\, World\\; Line1 Line2"])
        text = "Meet; team, 1\\2\nNext"
        self.assertEqual(unescape_ics(escape_ics(text)), text)

        self.assertEqual(parse_ics_date_time("DTSTART;TZID=Asia/Ho_Chi_Minh:20261207T143000Z"), ("2026-12-07", "14:30"))
        self.assertEqual(parse_ics_date_time("20261208"), ("2026-12-08", "09:00"))
        _, fallback_time = parse_ics_date_time("not-a-date")
        self.assertEqual(fallback_time, "09:00")

        self.assertEqual(parse_ics_trigger("PT0M"), 0)
        self.assertEqual(parse_ics_trigger("-P1D"), 1440)
        self.assertEqual(parse_ics_trigger("-PT2H"), 120)
        self.assertEqual(parse_ics_trigger("-PT14M"), 15)

    def test_ical_export_import_roundtrip_and_invalid_input(self):
        events = [{"id": "ev1", "date": "2026-12-07", "time": "09:30", "title": "Standup, Team;", "remind": 15}]
        tasks = [
            {"id": "tk1", "date": "2026-12-07", "title": "Ship Wave 3", "done": True},
            {"id": "tk2", "date": "2026-12-08", "title": "Review PR", "done": False},
        ]
        ics = export_to_ics(events, tasks)
        parsed_events, parsed_tasks = import_from_ics(ics)
        self.assertEqual(len(parsed_events), 1)
        self.assertEqual(parsed_events[0]["id"], "ev1")
        self.assertEqual(parsed_events[0]["title"], "Standup, Team;")
        self.assertEqual(parsed_events[0]["remind"], 15)
        self.assertEqual(len(parsed_tasks), 2)
        self.assertTrue(parsed_tasks[0]["done"])
        self.assertFalse(parsed_tasks[1]["done"])

        with self.assertRaises(ConfigError):
            import_from_ics("NOT AN ICS FILE")


if __name__ == "__main__":
    unittest.main()
