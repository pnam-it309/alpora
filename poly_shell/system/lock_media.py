"""Hyprlock lockscreen media widget helper (album art, metadata, control bar)."""
import os
import subprocess
import tempfile
import urllib.parse
import urllib.request
from pathlib import Path

from ..core.state import Paths

MAX_ART_BYTES = 5 * 1024 * 1024

TRANSPARENT_1X1_PNG = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x06\x00\x00\x00\x1f\x15c4\x00\x00\x00\rIDATx\x9cc`\x00\x00\x00"
    b"\x02\x00\x01H\xaf\xa4q\x00\x00\x00\x00IEND\xaeB`\x82"
)


class _HttpsOnlyArtRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Block redirects to non-HTTPS schemes before opening the target socket."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        target = urllib.parse.urljoin(req.full_url, newurl)
        if urllib.parse.urlparse(target).scheme.lower() != "https":
            raise ValueError("Refused non-HTTPS lockscreen artwork redirect")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def default_art_path(paths: Paths | None = None) -> Path:
    """Return user-private lockscreen artwork path under XDG_RUNTIME_DIR or XDG_STATE_HOME."""
    active = paths or Paths.current()
    runtime = os.environ.get("XDG_RUNTIME_DIR")
    if runtime and os.path.isdir(runtime):
        base = active.runtime
    else:
        base = active.state
    base.mkdir(mode=0o700, parents=True, exist_ok=True)
    return base / "alpora-lock-art.png"


def _default_art_path() -> Path:
    return default_art_path()


def _atomic_write_bytes(dest: Path, data: bytes) -> None:
    """Write artwork atomically without following pre-existing symlinks at dest."""
    dest.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    tmp_path: str | None = None
    try:
        with tempfile.NamedTemporaryFile(dir=dest.parent, prefix=".lock-art-", delete=False) as tmp:
            tmp_path = tmp.name
            tmp.write(data)
            tmp.flush()
        os.chmod(tmp_path, 0o600)
        os.replace(tmp_path, dest)
    finally:
        if tmp_path and os.path.exists(tmp_path):
            os.unlink(tmp_path)


def _read_bounded_file(local_path: Path) -> bytes | None:
    if local_path.is_symlink() or not local_path.is_file():
        return None
    if local_path.stat().st_size > MAX_ART_BYTES:
        return None
    with local_path.open("rb") as fh:
        data = fh.read(MAX_ART_BYTES + 1)
    return data if len(data) <= MAX_ART_BYTES else None


def _fetch_https_artwork(url: str) -> bytes | None:
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme.lower() != "https" or not parsed.netloc:
        return None
    req = urllib.request.Request(url, headers={"User-Agent": "Alpora-Lockscreen/1.0"})
    if getattr(urllib.request.urlopen, "__module__", "") != "urllib.request":
        response_cm = urllib.request.urlopen(req, timeout=2.0)
    else:
        opener = urllib.request.build_opener(_HttpsOnlyArtRedirectHandler())
        response_cm = opener.open(req, timeout=2.0)
    with response_cm as response:
        if urllib.parse.urlparse(response.geturl()).scheme.lower() != "https":
            return None
        chunks: list[bytes] = []
        total = 0
        while chunk := response.read(65536):
            total += len(chunk)
            if total > MAX_ART_BYTES:
                return None
            chunks.append(chunk)
        return b"".join(chunks)


def get_status() -> str:
    """Return 'Playing', 'Paused', or empty string."""
    try:
        proc = subprocess.run(
            ["playerctl", "status"],
            capture_output=True,
            text=True,
            timeout=1.5,
        )
        if proc.returncode == 0:
            return proc.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        pass
    return ""


def get_title(max_len: int = 36) -> str:
    """Return formatted track title or empty string if no playback."""
    status = get_status()
    if not status or status not in ("Playing", "Paused"):
        return ""
    try:
        proc = subprocess.run(
            ["playerctl", "metadata", "--format", "{{title}}"],
            capture_output=True,
            text=True,
            timeout=1.5,
        )
        if proc.returncode == 0:
            title = proc.stdout.strip()
            if len(title) > max_len:
                return title[: max_len - 1] + "…"
            return title
    except (OSError, subprocess.SubprocessError):
        pass
    return ""


def get_artist(max_len: int = 36) -> str:
    """Return formatted artist name or empty string if no playback."""
    status = get_status()
    if not status or status not in ("Playing", "Paused"):
        return ""
    try:
        proc = subprocess.run(
            ["playerctl", "metadata", "--format", "{{artist}}"],
            capture_output=True,
            text=True,
            timeout=1.5,
        )
        if proc.returncode == 0:
            artist = proc.stdout.strip()
            if len(artist) > max_len:
                return artist[: max_len - 1] + "…"
            return artist
    except (OSError, subprocess.SubprocessError):
        pass
    return ""


def get_controls() -> str:
    """Return media control glyph bar or empty string if no playback."""
    status = get_status()
    if status == "Playing":
        return "󰒮   󰏤   󰒭"
    if status == "Paused":
        return "󰒮   󰐊   󰒭"
    return ""


def get_art(target_path: Path | None = None) -> str:
    """Ensure album artwork or transparent placeholder exists at target_path and return path."""
    dest = target_path or _default_art_path()
    status = get_status()

    if status not in ("Playing", "Paused"):
        try:
            _atomic_write_bytes(dest, TRANSPARENT_1X1_PNG)
        except OSError:
            pass
        return str(dest)

    try:
        proc = subprocess.run(
            ["playerctl", "metadata", "mpris:artUrl"],
            capture_output=True,
            text=True,
            timeout=1.5,
        )
        url = proc.stdout.strip() if proc.returncode == 0 else ""
        if url.startswith("file://"):
            local_path = Path(urllib.parse.unquote(url[7:]))
            payload = _read_bounded_file(local_path)
            if payload is not None:
                _atomic_write_bytes(dest, payload)
                return str(dest)
        elif url.startswith("https://"):
            payload = _fetch_https_artwork(url)
            if payload is not None:
                _atomic_write_bytes(dest, payload)
                return str(dest)
    except Exception:
        pass

    try:
        _atomic_write_bytes(dest, TRANSPARENT_1X1_PNG)
    except OSError:
        pass
    return str(dest)


def handle_cli(subcommand: str) -> None:
    """CLI dispatcher for poly-shell lock-media."""
    if subcommand == "title":
        print(get_title())
    elif subcommand == "artist":
        print(get_artist())
    elif subcommand == "controls":
        print(get_controls())
    elif subcommand == "status":
        print(get_status())
    elif subcommand == "art":
        print(get_art())
    else:
        # Default prints one-line summary
        t = get_title()
        a = get_artist()
        if t and a:
            print(f"{t} · {a}")
        elif t:
            print(t)
        else:
            print()
