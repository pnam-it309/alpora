"""CalDAV remote synchronization client for ALPORA Day Planner (zero external dependencies)."""
from __future__ import annotations

import base64
import json
import os
import re
import subprocess
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path
from typing import Any

try:
    import defusedxml.ElementTree as _DEFUSED_ET
except ImportError:
    _DEFUSED_ET = None

from ..core.state import ConfigError, atomic_json, read_object
from .ical_sync import export_to_ics, import_from_ics

DAV_NS = "DAV:"
CALDAV_NS = "urn:ietf:params:xml:ns:caldav"
MAX_CALDAV_RESPONSE_BYTES = 5 * 1024 * 1024
_UNSAFE_XML_DECL = re.compile(r"<!\s*(?:DOCTYPE|ENTITY)\b", re.IGNORECASE)
_DISALLOWED_OVERRIDE_KEYS = frozenset({"url", "username", "password", "allow_insecure_http"})

CALENDAR_QUERY_BODY = """<?xml version="1.0" encoding="utf-8" ?>
<C:calendar-query xmlns:D="DAV:" xmlns:C="urn:ietf:params:xml:ns:caldav">
  <D:prop>
    <D:getetag/>
    <C:calendar-data/>
  </D:prop>
  <C:filter>
    <C:comp-filter name="VCALENDAR"/>
  </C:filter>
</C:calendar-query>"""


@dataclass(frozen=True)
class CalDAVConfig:
    """Validated CalDAV endpoint configuration (credentials stay outside JSON)."""

    url: str
    username: str = ""
    password: str = ""
    allow_insecure_http: bool = False


def _validate_caldav_url(url: str, *, allow_insecure_http: bool = False) -> str:
    if not isinstance(url, str):
        raise ConfigError("CalDAV URL must be a string")
    cleaned = url.strip().rstrip("/")
    if not cleaned or any(ord(c) < 32 or ord(c) == 127 for c in cleaned) or re.search(r"\s", cleaned):
        raise ConfigError("CalDAV URL contains invalid whitespace or control characters")
    parsed = urllib.parse.urlparse(cleaned)
    allowed_schemes = ("https", "http") if allow_insecure_http else ("https",)
    if parsed.scheme not in allowed_schemes or not parsed.netloc:
        if parsed.scheme == "http" and not allow_insecure_http:
            raise ConfigError(
                "CalDAV URL must use https:// (set 'allow_insecure_http': true in caldav.json for local HTTP)"
            )
        raise ConfigError(
            "CalDAV URL is not configured. Set an https:// 'url' in ~/.config/poly-shell/caldav.json"
        )
    return cleaned


def _lookup_secret_tool(username: str) -> str:
    if not username:
        return ""
    try:
        proc = subprocess.run(
            ["secret-tool", "lookup", "service", "alpora-caldav", "user", username],
            capture_output=True,
            text=True,
            timeout=3,
            check=False,
        )
        return proc.stdout.strip() if proc.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError):
        return ""


def _store_secret_tool(username: str, password: str) -> bool:
    if not username or not password:
        return False
    try:
        proc = subprocess.run(
            ["secret-tool", "store", "--label=ALPORA CalDAV", "service", "alpora-caldav", "user", username],
            input=password,
            capture_output=True,
            text=True,
            timeout=3,
            check=False,
        )
        return proc.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def get_caldav_status(paths: Any) -> dict[str, Any]:
    """Return non-secret CalDAV configuration summary for settings UI."""
    cfg_path = paths.config / "caldav.json"
    if not cfg_path.exists():
        return {"configured": False, "url": "", "username": "", "allow_insecure_http": False}
    try:
        raw = read_object(cfg_path)
    except Exception:
        return {"configured": False, "url": "", "username": "", "allow_insecure_http": False}
    url = str(raw.get("url") or "").strip()
    username = str(raw.get("username") or "").strip()
    return {
        "configured": bool(url),
        "url": url,
        "username": username,
        "allow_insecure_http": bool(raw.get("allow_insecure_http") is True),
    }


def save_caldav_config(
    paths: Any,
    url: str,
    username: str = "",
    password: str = "",
    *,
    allow_insecure_http: bool = False,
) -> dict[str, Any]:
    """Validate and persist CalDAV configuration in config/caldav.json and keyring."""
    clean_url = _validate_caldav_url(url, allow_insecure_http=allow_insecure_http)
    if not isinstance(username, str) or any(ord(c) < 32 or ord(c) == 127 for c in username):
        raise ConfigError("Invalid control character in CalDAV username")
    clean_user = username.strip()
    if not isinstance(password, str) or "\x00" in password or "\r" in password or "\n" in password:
        raise ConfigError("Invalid character in CalDAV password")

    paths.config.mkdir(parents=True, exist_ok=True)
    cfg_path = paths.config / "caldav.json"
    payload: dict[str, Any] = {
        "url": clean_url,
        "username": clean_user,
    }
    if allow_insecure_http:
        payload["allow_insecure_http"] = True
    atomic_json(cfg_path, payload)

    keyring_saved = False
    clean_pw = password.strip()
    if clean_pw and clean_user:
        keyring_saved = _store_secret_tool(clean_user, clean_pw)

    return {
        "success": True,
        "configured": True,
        "url": clean_url,
        "username": clean_user,
        "keyring_saved": keyring_saved,
    }


def _safe_str_field(raw: dict[str, Any], key: str) -> str:
    val = raw.get(key)
    if val is None:
        return ""
    if not isinstance(val, str):
        raise ConfigError(f"CalDAV '{key}' must be a string")
    return val


def load_caldav_config(paths: Any) -> CalDAVConfig:
    """Load CalDAV config from config/caldav.json and env/keyring without accepting IPC overrides."""
    cfg_path = paths.config / "caldav.json"
    raw = read_object(cfg_path) if cfg_path.exists() else {}
    allow_insecure = raw.get("allow_insecure_http") is True
    url = _validate_caldav_url(_safe_str_field(raw, "url"), allow_insecure_http=allow_insecure)
    username = _safe_str_field(raw, "username")
    if any(ord(c) < 32 or ord(c) == 127 for c in username):
        raise ConfigError("Invalid control character in CalDAV username")
    username = username.strip()
    password = (
        _safe_str_field(raw, "password").strip()
        or os.environ.get("ALPORA_CALDAV_PASSWORD", "").strip()
        or _lookup_secret_tool(username)
    )
    return CalDAVConfig(url=url, username=username, password=password, allow_insecure_http=allow_insecure)


class _CalDAVRedirectHandler(urllib.request.HTTPRedirectHandler):
    def __init__(self, *, allow_insecure_http: bool, orig_netloc: str) -> None:
        self.allow_insecure_http = allow_insecure_http
        self.orig_netloc = orig_netloc

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        _validate_caldav_url(newurl, allow_insecure_http=self.allow_insecure_http)
        new_req = super().redirect_request(req, fp, code, msg, headers, newurl)
        if new_req is not None and urllib.parse.urlparse(newurl).netloc != self.orig_netloc:
            new_req.remove_header("Authorization")
        return new_req


def _open_caldav_request(req: urllib.request.Request, *, timeout: float, allow_insecure_http: bool):
    if getattr(urllib.request.urlopen, "__module__", "") != "urllib.request":
        return urllib.request.urlopen(req, timeout=timeout)
    orig_netloc = urllib.parse.urlparse(req.full_url).netloc
    opener = urllib.request.build_opener(
        _CalDAVRedirectHandler(allow_insecure_http=allow_insecure_http, orig_netloc=orig_netloc)
    )
    return opener.open(req, timeout=timeout)


class CalDAVSyncClient:
    """Minimal RFC 4791 CalDAV client over urllib.request."""

    def __init__(self, config: CalDAVConfig, timeout: float = 10.0) -> None:
        self.config = config
        self.timeout = timeout

    def _auth_headers(self) -> dict[str, str]:
        headers = {"User-Agent": "ALPORA-CalDAV/1.3"}
        if self.config.username:
            token = base64.b64encode(
                f"{self.config.username}:{self.config.password}".encode()
            ).decode("ascii")
            headers["Authorization"] = f"Basic {token}"
        return headers

    def _request(
        self,
        method: str,
        url: str,
        body: str | None = None,
        headers: dict[str, str] | None = None,
    ) -> tuple[int, dict[str, str], str]:
        safe_url = _validate_caldav_url(url, allow_insecure_http=self.config.allow_insecure_http)
        all_headers = {**self._auth_headers(), **(headers or {})}
        data = body.encode("utf-8") if body is not None else None
        req = urllib.request.Request(safe_url, data=data, headers=all_headers, method=method)
        try:
            with _open_caldav_request(
                req,
                timeout=self.timeout,
                allow_insecure_http=self.config.allow_insecure_http,
            ) as resp:
                geturl = getattr(resp, "geturl", None)
                if callable(geturl):
                    final_url = geturl()
                    if isinstance(final_url, str) and final_url:
                        _validate_caldav_url(final_url, allow_insecure_http=self.config.allow_insecure_http)
                resp_headers = {k.lower(): v for k, v in resp.headers.items()}
                content_length = resp_headers.get("content-length")
                if content_length is not None:
                    try:
                        if int(content_length) > MAX_CALDAV_RESPONSE_BYTES:
                            raise ConfigError("CalDAV response exceeds maximum allowed size")
                    except ValueError:
                        pass
                try:
                    raw_bytes = resp.read(MAX_CALDAV_RESPONSE_BYTES + 1)
                except TypeError:
                    raw_bytes = resp.read()
                if len(raw_bytes) > MAX_CALDAV_RESPONSE_BYTES:
                    raise ConfigError("CalDAV response exceeds maximum allowed size")
                return resp.status, resp_headers, raw_bytes.decode("utf-8", errors="replace")
        except urllib.error.HTTPError as exc:
            raise ConfigError(f"CalDAV {method} {safe_url} failed with HTTP {exc.code}") from exc
        except urllib.error.URLError as exc:
            raise ConfigError(f"CalDAV {method} {safe_url} unreachable: {exc.reason}") from exc

    def fetch_remote_ics(self) -> list[dict[str, str]]:
        """Fetch calendar resources via CalDAV REPORT calendar-query."""
        status, _hdrs, xml_text = self._request(
            "REPORT",
            self.config.url,
            body=CALENDAR_QUERY_BODY,
            headers={"Depth": "1", "Content-Type": "application/xml; charset=utf-8"},
        )
        if status not in (200, 207):
            raise ConfigError(f"Unexpected CalDAV REPORT status: {status}")
        return _parse_multistatus(xml_text)

    def push_item_ics(self, uid: str, ics_text: str, etag: str | None = None) -> str:
        """Upload a single VCALENDAR resource via HTTP PUT and return updated ETag."""
        safe_uid = urllib.parse.quote(uid, safe="-_.")
        target_url = f"{self.config.url}/{safe_uid}.ics"
        headers: dict[str, str] = {"Content-Type": "text/calendar; charset=utf-8"}
        if etag:
            headers["If-Match"] = etag
        else:
            headers["If-None-Match"] = "*"
        _status, resp_headers, _body = self._request("PUT", target_url, body=ics_text, headers=headers)
        return resp_headers.get("etag", "")


def _parse_multistatus(xml_text: str) -> list[dict[str, str]]:
    if len(xml_text.encode("utf-8", errors="replace")) > MAX_CALDAV_RESPONSE_BYTES:
        raise ConfigError("CalDAV XML response exceeds maximum allowed size")
    if _UNSAFE_XML_DECL.search(xml_text):
        raise ConfigError("Unsafe XML DTD/ENTITY declaration in CalDAV response")
    xml_parser = _DEFUSED_ET if _DEFUSED_ET is not None else ET
    try:
        root = xml_parser.fromstring(xml_text)
    except (ET.ParseError, ValueError) as exc:
        raise ConfigError(f"Invalid CalDAV XML response: {exc}") from exc

    resources: list[dict[str, str]] = []
    for response in root.findall(f"{{{DAV_NS}}}response"):
        href_el = response.find(f"{{{DAV_NS}}}href")
        etag_el = response.find(f".//{{{DAV_NS}}}getetag")
        cal_el = response.find(f".//{{{CALDAV_NS}}}calendar-data")
        if cal_el is None or not (cal_el.text or "").strip():
            continue
        resources.append(
            {
                "href": (href_el.text or "").strip() if href_el is not None else "",
                "etag": (etag_el.text or "").strip() if etag_el is not None else "",
                "ics": (cal_el.text or "").strip(),
            }
        )
    return resources


def _load_etag_cache(path: Path) -> dict[str, str]:
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def sync_planner(
    paths: Any,
    planner_data: dict[str, Any],
    payload: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Two-way merge between local Day Planner data and a remote CalDAV calendar."""
    opts = {} if payload is None else payload
    if not isinstance(opts, dict):
        raise ConfigError("Expected JSON object for CalDAV sync")
    if _DISALLOWED_OVERRIDE_KEYS.intersection(opts.keys()):
        raise ConfigError(
            "CalDAV connection settings (url/username/password) cannot be overridden via sync payload"
        )
    dry_run = bool(opts.get("dry_run", False))
    config = load_caldav_config(paths)
    client = CalDAVSyncClient(config)

    etag_path = paths.state / "caldav-etags.json"
    etags = _load_etag_cache(etag_path)
    remote_items = client.fetch_remote_ics()

    existing_event_ids = {e["id"] for e in planner_data.get("events", [])}
    existing_task_ids = {t["id"] for t in planner_data.get("tasks", [])}
    pulled = 0

    for item in remote_items:
        imp_events, imp_tasks = import_from_ics(item["ics"])
        for ev in imp_events:
            if ev["id"] not in existing_event_ids:
                planner_data["events"].append(ev)
                existing_event_ids.add(ev["id"])
                pulled += 1
            if item["etag"]:
                etags[ev["id"]] = item["etag"]
        for task in imp_tasks:
            if task["id"] not in existing_task_ids:
                planner_data["tasks"].append(task)
                existing_task_ids.add(task["id"])
                pulled += 1
            if item["etag"]:
                etags[task["id"]] = item["etag"]

    pushed = 0
    if not dry_run:
        for ev in planner_data.get("events", []):
            if ev["id"] not in etags:
                ics_text = export_to_ics([ev], [])
                new_etag = client.push_item_ics(ev["id"], ics_text)
                etags[ev["id"]] = new_etag or "synced"
                pushed += 1
        for task in planner_data.get("tasks", []):
            if task["id"] not in etags:
                ics_text = export_to_ics([], [task])
                new_etag = client.push_item_ics(task["id"], ics_text)
                etags[task["id"]] = new_etag or "synced"
                pushed += 1
        atomic_json(etag_path, etags)

    return {"pulled": pulled, "pushed": pushed, "dry_run": dry_run}
