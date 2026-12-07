"""Unit tests for CalDAV remote synchronization."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from poly_shell.core.state import ConfigError, Paths
from poly_shell.services.caldav_sync import sync_planner
from poly_shell.services.organizer import organizer

SAMPLE_MULTISTATUS = """<?xml version="1.0" encoding="utf-8" ?>
<D:multistatus xmlns:D="DAV:" xmlns:C="urn:ietf:params:xml:ns:caldav">
  <D:response>
    <D:href>/cal/remote-ev-1.ics</D:href>
    <D:propstat>
      <D:prop>
        <D:getetag>"etag-101"</D:getetag>
        <C:calendar-data>BEGIN:VCALENDAR
VERSION:2.0
BEGIN:VEVENT
UID:remote-ev-1
DTSTART:20261205T100000
SUMMARY:Remote Synced Meeting
END:VEVENT
END:VCALENDAR</C:calendar-data>
      </D:prop>
      <D:status>HTTP/1.1 200 OK</D:status>
    </D:propstat>
  </D:response>
</D:multistatus>"""


class _FakeResponse:
    def __init__(self, status: int, body: str, headers: dict[str, str] | None = None):
        self.status = status
        self._body = body.encode("utf-8")
        self.headers = headers or {}

    def read(self) -> bytes:
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False


class TestCalDAVSync(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.paths = Paths(root / "config", root / "state", root / "runtime")
        self.paths.config.mkdir(parents=True, exist_ok=True)
        self.paths.state.mkdir(parents=True, exist_ok=True)
        self.paths.runtime.mkdir(parents=True, exist_ok=True)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_missing_config_raises_config_error(self):
        with self.assertRaises(ConfigError):
            sync_planner(self.paths, {"events": [], "tasks": []})

    @patch("urllib.request.urlopen")
    def test_fetch_and_sync_planner(self, mock_urlopen):
        (self.paths.config / "caldav.json").write_text(
            '{"url": "https://dav.example.com/calendars/user/personal", "username": "alice"}',
            encoding="utf-8",
        )
        mock_urlopen.side_effect = [
            _FakeResponse(207, SAMPLE_MULTISTATUS),
            _FakeResponse(201, "", {"ETag": '"etag-local-1"'}),
        ]

        data = {
            "events": [
                {"id": "local-ev-1", "date": "2026-12-05", "time": "14:00", "title": "Local Event", "reminder": 15}
            ],
            "tasks": [],
            "notes": "",
            "timer": {"duration": 1500, "remaining": 1500, "endsAt": 0},
        }
        summary = sync_planner(self.paths, data)
        self.assertEqual(summary["pulled"], 1)
        self.assertEqual(summary["pushed"], 1)
        titles = [e["title"] for e in data["events"]]
        self.assertIn("Remote Synced Meeting", titles)
        self.assertTrue((self.paths.state / "caldav-etags.json").exists())

    @patch("urllib.request.urlopen")
    def test_organizer_sync_dry_run(self, mock_urlopen):
        (self.paths.config / "caldav.json").write_text(
            '{"url": "https://dav.example.com/calendars/user/personal"}',
            encoding="utf-8",
        )
        mock_urlopen.return_value = _FakeResponse(207, SAMPLE_MULTISTATUS)
        result = organizer(self.paths, "sync", {"dry_run": True})
        self.assertEqual(len(result["events"]), 1)
        self.assertEqual(result["events"][0]["id"], "remote-ev-1")
        self.assertFalse((self.paths.state / "caldav-etags.json").exists())

    def test_sync_blocks_ipc_url_and_username_overrides(self):
        (self.paths.config / "caldav.json").write_text(
            '{"url": "https://dav.example.com/calendars/user/personal", "username": "alice"}',
            encoding="utf-8",
        )
        for bad_payload in (
            {"url": "https://evil.example.com/steal"},
            {"username": "victim"},
            {"password": "secret"},
            {"allow_insecure_http": True},
        ):
            with self.assertRaises(ConfigError):
                sync_planner(self.paths, {"events": [], "tasks": []}, bad_payload)

    def test_caldav_requires_https_unless_explicitly_enabled(self):
        (self.paths.config / "caldav.json").write_text(
            '{"url": "http://dav.example.com/cal"}',
            encoding="utf-8",
        )
        with self.assertRaises(ConfigError):
            sync_planner(self.paths, {"events": [], "tasks": []})

        (self.paths.config / "caldav.json").write_text(
            '{"url": "http://127.0.0.1:5232/cal", "allow_insecure_http": true}',
            encoding="utf-8",
        )
        with patch("urllib.request.urlopen", return_value=_FakeResponse(207, SAMPLE_MULTISTATUS)):
            summary = sync_planner(self.paths, {"events": [], "tasks": []}, {"dry_run": True})
        self.assertEqual(summary["pulled"], 1)

    @patch("urllib.request.urlopen")
    def test_caldav_rejects_xxe_doctype_and_oversized_response(self, mock_urlopen):
        (self.paths.config / "caldav.json").write_text(
            '{"url": "https://dav.example.com/calendars/user/personal"}',
            encoding="utf-8",
        )
        xxe_xml = '<?xml version="1.0"?><!DOCTYPE foo [<!ENTITY xxe SYSTEM "file:///etc/passwd">]><D:multistatus xmlns:D="DAV:"/>'
        mock_urlopen.return_value = _FakeResponse(207, xxe_xml)
        with self.assertRaises(ConfigError):
            sync_planner(self.paths, {"events": [], "tasks": []}, {"dry_run": True})

        oversized = "x" * (5 * 1024 * 1024 + 10)
        mock_urlopen.return_value = _FakeResponse(207, oversized)
        with self.assertRaises(ConfigError):
            sync_planner(self.paths, {"events": [], "tasks": []}, {"dry_run": True})

    def test_null_password_falls_back_to_env_and_redirect_blocks_downgrade(self):
        import os
        import urllib.request

        from poly_shell.services.caldav_sync import _CalDAVRedirectHandler, load_caldav_config

        (self.paths.config / "caldav.json").write_text(
            '{"url": "https://dav.example.com/cal", "username": "alice", "password": null}',
            encoding="utf-8",
        )
        with patch.dict(os.environ, {"ALPORA_CALDAV_PASSWORD": "env-secret"}):
            cfg = load_caldav_config(self.paths)
        self.assertEqual(cfg.password, "env-secret")

        handler = _CalDAVRedirectHandler(allow_insecure_http=False, orig_netloc="dav.example.com")
        req = urllib.request.Request(
            "https://dav.example.com/cal",
            headers={"Authorization": "Basic abc"},
            method="GET",
        )
        with self.assertRaises(ConfigError):
            handler.redirect_request(req, None, 302, "Found", {}, "http://127.0.0.1:8080/steal")

        # Cross-origin HTTPS redirect must strip Authorization header
        cross_req = handler.redirect_request(
            req, None, 302, "Found", {}, "https://cdn.example.net/cal"
        )
        self.assertIsNotNone(cross_req)
        self.assertFalse(cross_req.has_header("Authorization"))


if __name__ == "__main__":
    unittest.main()
