import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from poly_shell.organizer import organizer
from poly_shell.state import ConfigError, Paths


class OrganizerTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        self.paths = Paths(root / "config", root / "state", root / "runtime")

    def test_concurrent_adds_and_day_boundaries_survive_reload(self):
        with ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(lambda index: organizer(self.paths, "task-add", {"date": "2026-10-19", "title": f"Task {index}"}), range(12)))
        state = organizer(self.paths)
        self.assertEqual(len(state["tasks"]), 12)
        self.assertEqual(len({item["id"] for item in state["tasks"]}), 12)
        identifier = state["tasks"][0]["id"]
        organizer(self.paths, "task-toggle", {"id": identifier})
        self.assertTrue(organizer(self.paths)["tasks"][0]["done"])
        organizer(self.paths, "item-remove", {"id": identifier})
        self.assertEqual(len(organizer(self.paths)["tasks"]), 11)

    def test_invalid_date_time_and_payload_preserve_saved_data(self):
        organizer(self.paths)
        target = self.paths.state / "organizer.json"
        before = target.read_bytes()
        for payload in ({"date": "2026-02-30", "title": "Test", "time": "12:00"},
                        {"date": "2026-10-19", "title": "Test", "time": "25:61"},
                        {"date": "2026-10-19", "title": " ", "time": "12:00"}):
            with self.assertRaises(ConfigError): organizer(self.paths, "event-add", payload)
            self.assertEqual(target.read_bytes(), before)

    def test_timer_is_idempotent_and_tracks_wall_clock_after_restart(self):
        organizer(self.paths, "timer-start", now=100)
        self.assertEqual(organizer(self.paths, "timer-start", now=200)["timer"]["endsAt"], 1600)
        self.assertEqual(organizer(self.paths, "timer-pause", now=700)["timer"]["remaining"], 900)
        self.assertEqual(organizer(self.paths, "timer-start", now=1000)["timer"]["endsAt"], 1900)
        self.assertEqual(organizer(self.paths, now=2000)["timer"], {"duration": 1500, "remaining": 0, "endsAt": 0})
        self.assertEqual(organizer(self.paths, "timer-reset", now=2000)["timer"]["remaining"], 1500)

    def test_failed_write_and_corrupt_file_are_preserved(self):
        organizer(self.paths)
        target = self.paths.state / "organizer.json"
        before = target.read_bytes()
        with patch("poly_shell.state.os.replace", side_effect=OSError("disk full")):
            with self.assertRaises(OSError): organizer(self.paths, "note", {"text": "important"})
        self.assertEqual(target.read_bytes(), before)
        target.write_text("corrupt")
        with self.assertRaises(ConfigError): organizer(self.paths)
        self.assertEqual(target.read_text(), "corrupt")

    def test_notes_and_events_keep_literal_text(self):
        note = "Заметка\n`$(not a command)`\n<script>literal text</script>"
        organizer(self.paths, "note", {"text": note})
        organizer(self.paths, "event-add", {"date": "2026-10-20", "time": "09:05", "title": "Созвон"})
        saved = organizer(self.paths)
        self.assertEqual(saved["note"], note)
        self.assertEqual(saved["events"][0]["date"], "2026-10-20")

    def test_event_reminder_is_optional_and_validated(self):
        organizer(self.paths, "event-add", {"date": "2026-10-20", "title": "A", "time": "09:00", "remind": 15})
        organizer(self.paths, "event-add", {"date": "2026-10-20", "title": "B", "time": "10:00", "remind": None})
        events = organizer(self.paths)["events"]
        self.assertEqual(events[0]["remind"], 15)
        self.assertNotIn("remind", events[1])
        for bad in (7, "5", True, -1):
            with self.assertRaises(ConfigError):
                organizer(self.paths, "event-add", {"date": "2026-10-20", "title": "C", "time": "11:00", "remind": bad})

    def test_icalendar_export_and_import(self):
        organizer(self.paths, "event-add", {"date": "2026-11-28", "title": "Keynote Demo", "time": "14:00", "remind": 30})
        organizer(self.paths, "task-add", {"date": "2026-11-28", "title": "Verify Display Layout"})

        ics_path = self.paths.state / "export_test.ics"
        organizer(self.paths, "export", {"file": str(ics_path)})
        self.assertTrue(ics_path.exists())
        content = ics_path.read_text(encoding="utf-8")
        self.assertIn("BEGIN:VCALENDAR", content)
        self.assertIn("Keynote Demo", content)
        self.assertIn("Verify Display Layout", content)
        self.assertIn("TRIGGER:-PT30M", content)

        # Import into fresh paths
        fresh_root = self.paths.state / "fresh"
        fresh_paths = Paths(fresh_root / "config", fresh_root / "state", fresh_root / "runtime")
        fresh_state = organizer(fresh_paths, "import", {"file": str(ics_path)})
        self.assertEqual(len(fresh_state["events"]), 1)
        self.assertEqual(len(fresh_state["tasks"]), 1)
        self.assertEqual(fresh_state["events"][0]["title"], "Keynote Demo")
        self.assertEqual(fresh_state["events"][0]["time"], "14:00")
        self.assertEqual(fresh_state["events"][0]["remind"], 30)
        self.assertEqual(fresh_state["tasks"][0]["title"], "Verify Display Layout")

    def test_ipc_import_export_containment_and_size_caps(self):
        with self.assertRaises(ConfigError):
            organizer(self.paths, "import", {"file": "/etc/passwd"}, ipc=True)
        with self.assertRaises(ConfigError):
            organizer(self.paths, "export", {"file": "/etc/alpora-evil.ics"}, ipc=True)
        with self.assertRaises(ConfigError):
            organizer(self.paths, "import", {"file": "/tmp/unrelated-outside.ics"}, ipc=True)

        # Symlink export target must be rejected
        real_file = self.paths.state / "real.ics"
        real_file.write_text("BEGIN:VCALENDAR\nEND:VCALENDAR\n", encoding="utf-8")
        sym_file = self.paths.state / "link.ics"
        sym_file.symlink_to(real_file)
        with self.assertRaises(ConfigError):
            organizer(self.paths, "export", {"file": str(sym_file)}, ipc=True)

        # Oversized import file must be rejected
        huge_ics = self.paths.state / "huge.ics"
        huge_ics.write_bytes(b"A" * (5 * 1024 * 1024 + 64))
        with self.assertRaises(ConfigError):
            organizer(self.paths, "import", {"file": str(huge_ics)}, ipc=True)


if __name__ == "__main__": unittest.main()
