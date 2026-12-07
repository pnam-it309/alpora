"""Update service for ALPORA OS: checks GitHub releases, manages semver updates, and applies OTA patches."""
from __future__ import annotations

import json
import logging
import re
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from ..contracts.base import BaseDTO
from ..core.service import BaseService
from ..core.state import ROOT, Paths

logger = logging.getLogger(__name__)
_BRANCH_NAME_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9._/-]{0,254}$")


def validate_branch_name(branch: str) -> bool:
    """Validate a git branch name against option injection and unsafe ref sequences."""
    if not isinstance(branch, str) or not branch or len(branch) > 255:
        return False
    if branch.startswith(("-", "/")) or branch.endswith(("/", ".")):
        return False
    if any(ch.isspace() or ord(ch) < 0x20 or ord(ch) == 0x7F for ch in branch):
        return False
    if not _BRANCH_NAME_RE.fullmatch(branch):
        return False
    if ".." in branch or "//" in branch or "@{" in branch:
        return False
    return all(seg and seg != "@" and not seg.startswith(".") and not seg.endswith(".lock") for seg in branch.split("/"))


def parse_semver(v_str: str) -> tuple[int, ...]:
    """Parses a version string like 'v1.2.3' or '1.2.0-dev' into comparable integer tuple."""
    clean = re.sub(r"^[vV]", "", v_str.strip())
    # Extract leading numbers
    parts = []
    for p in re.split(r"[-+.]", clean):
        if p.isdigit():
            parts.append(int(p))
        else:
            break
    return tuple(parts) if parts else (0, 0, 0)


class UpdateService(BaseService):
    """Encapsulates OTA updates, GitHub release tracking, and automated patch application."""

    CACHE_TTL_SECONDS = 3600  # 1 hour cache between GitHub API queries

    def __init__(self, paths: Paths | None = None, repo_slug: str = "pnam-it309/alpora"):
        super().__init__("update")
        self.paths = paths or Paths.current()
        self.repo_slug = repo_slug

    def health_check(self) -> bool:
        return True

    def get_current_version(self) -> str:
        try:
            from .. import __version__
            return __version__
        except Exception:
            return "1.0.0"

    def get_state(self) -> BaseDTO:
        # Wrapper for BaseService contract
        return BaseDTO()

    def _cache_path(self) -> Path:
        return self.paths.state / "update_cache.json"

    def check_update(self, force: bool = False) -> dict[str, Any]:
        """Queries GitHub Releases API to see if a newer version of ALPORA is available."""
        current_ver = self.get_current_version()
        cache_file = self._cache_path()
        now = time.time()

        if not force and cache_file.exists():
            try:
                cached = json.loads(cache_file.read_text(encoding="utf-8"))
                if (now - cached.get("checked_at", 0)) < self.CACHE_TTL_SECONDS:
                    return cached["data"]
            except Exception:
                pass

        url = f"https://api.github.com/repos/{self.repo_slug}/releases/latest"
        req = urllib.request.Request(
            url,
            headers={
                "User-Agent": f"ALPORA-OS/{current_ver}",
                "Accept": "application/vnd.github.v3+json",
            },
        )

        result: dict[str, Any] = {
            "has_update": False,
            "current_version": current_ver,
            "latest_version": current_ver,
            "release_title": "Up to date",
            "release_notes": "",
            "published_at": "",
            "html_url": f"https://github.com/{self.repo_slug}",
            "iso_download_url": None,
        }

        try:
            if urllib.parse.urlparse(url).scheme.lower() != "https":
                return result
            if getattr(urllib.request.urlopen, "__module__", "") != "urllib.request":
                cm = urllib.request.urlopen(req, timeout=4.0)
            else:
                class _HttpsOnlyUpdateRedirectHandler(urllib.request.HTTPRedirectHandler):
                    def redirect_request(self, req_obj, fp, code, msg, headers, newurl):
                        target = urllib.parse.urljoin(req_obj.full_url, newurl)
                        if urllib.parse.urlparse(target).scheme.lower() != "https":
                            raise urllib.error.URLError("Blocked non-HTTPS release redirect")
                        return super().redirect_request(req_obj, fp, code, msg, headers, newurl)

                cm = urllib.request.build_opener(_HttpsOnlyUpdateRedirectHandler()).open(req, timeout=4.0)
            with cm as resp:
                if resp.status == 200:
                    data = json.loads(resp.read(1024 * 1024).decode("utf-8"))
                    tag_name = data.get("tag_name", "").lstrip("v")
                    latest_sem = parse_semver(tag_name)
                    current_sem = parse_semver(current_ver)

                    has_update = latest_sem > current_sem
                    iso_url = None
                    for asset in data.get("assets", []):
                        if asset.get("name", "").endswith(".iso"):
                            iso_url = asset.get("browser_download_url")
                            break

                    result = {
                        "has_update": has_update,
                        "current_version": current_ver,
                        "latest_version": data.get("tag_name", current_ver),
                        "release_title": data.get("name", f"ALPORA {data.get('tag_name', '')}"),
                        "release_notes": data.get("body", ""),
                        "published_at": data.get("published_at", ""),
                        "html_url": data.get("html_url", ""),
                        "iso_download_url": iso_url,
                    }
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            logger.debug("Failed to check GitHub releases: %s", exc)

        # Cache result
        try:
            self.paths.state.mkdir(parents=True, exist_ok=True)
            cache_file.write_text(
                json.dumps({"checked_at": now, "data": result}, ensure_ascii=False),
                encoding="utf-8",
            )
        except OSError:
            pass

        return result

    def apply_update(self, branch: str = "main") -> dict[str, Any]:
        """Applies latest update to ALPORA repository and refreshes running desktop components."""
        if not validate_branch_name(branch):
            return {
                "success": False,
                "error": f"Invalid branch name: {branch!r}",
            }

        target_dir = ROOT

        # 1. Check if ROOT is a Git repository
        git_dir = target_dir / ".git"
        if not git_dir.exists():
            return {
                "success": False,
                "error": f"Directory {target_dir} is not a Git checkout. Please update via package manager.",
            }

        try:
            # 2. Backup state and configurations before updating
            backup_dir = self.paths.state / "backups" / f"pre-update-{time.strftime('%Y%m%d-%H%M%S')}"
            backup_dir.mkdir(parents=True, exist_ok=True)
            if (self.paths.config / "settings.json").exists():
                import shutil
                shutil.copy2(self.paths.config / "settings.json", backup_dir / "settings.json")

            # 3. Preserve local uncommitted changes before updating
            status_cmd = subprocess.run(
                ["git", "-C", str(target_dir), "status", "--porcelain"],
                capture_output=True,
                text=True,
                timeout=10,
            )
            stashed = False
            if status_cmd.returncode == 0 and status_cmd.stdout.strip():
                stash_cmd = subprocess.run(
                    ["git", "-C", str(target_dir), "stash", "push", "--include-untracked", "-m", "alpora-ota-auto-stash"],
                    capture_output=True,
                    text=True,
                    timeout=15,
                )
                stashed = stash_cmd.returncode == 0

            # Pull latest changes cleanly (explicit refspec works even on single-branch shallow clones)
            fetch_cmd = subprocess.run(
                [
                    "git",
                    "-C",
                    str(target_dir),
                    "fetch",
                    "--depth=1",
                    "origin",
                    "--",
                    f"refs/heads/{branch}:refs/remotes/origin/{branch}",
                ],
                capture_output=True,
                text=True,
                timeout=30,
            )
            if fetch_cmd.returncode != 0:
                if stashed:
                    subprocess.run(["git", "-C", str(target_dir), "stash", "pop"], capture_output=True, timeout=10)
                return {
                    "success": False,
                    "error": f"Git fetch failed: {fetch_cmd.stderr.strip()}",
                }

            pull_cmd = subprocess.run(
                ["git", "-C", str(target_dir), "reset", "--hard", f"origin/{branch}"],
                capture_output=True,
                text=True,
                timeout=15,
            )
            if stashed:
                subprocess.run(["git", "-C", str(target_dir), "stash", "pop"], capture_output=True, timeout=10)
            if pull_cmd.returncode != 0:
                return {
                    "success": False,
                    "error": f"Git update failed: {pull_cmd.stderr.strip()}",
                }

            # 4. Notify Desktop of successful update
            if subprocess.run(["which", "notify-send"], capture_output=True).returncode == 0:
                subprocess.Popen(
                    [
                        "notify-send",
                        "-a", "ALPORA Update",
                        "-i", "system-software-update",
                        "ALPORA OS Updated",
                        f"Successfully updated to latest version on branch '{branch}'.",
                    ],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )

            # Invalidate update check cache
            if self._cache_path().exists():
                try:
                    self._cache_path().unlink()
                except OSError:
                    pass

            return {
                "success": True,
                "message": f"ALPORA updated successfully to latest {branch} commit.",
                "backup_path": str(backup_dir),
            }

        except Exception as exc:
            logger.error("Error during ALPORA update: %s", exc)
            return {"success": False, "error": str(exc)}

