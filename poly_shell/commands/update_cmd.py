"""CLI command handler and TrueColor TUI Update Center for ALPORA OS."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys

from ..services.update_service import UpdateService
from .update_tui import (
    UpdateCenterTUI,
    read_single_key as _read_single_key,
    safe_print as _safe_print,
)

_APPLY_STEPS: tuple[tuple[str, str], ...] = (
    ("Kiểm tra kho lưu trữ & máy chủ phát hành", "Checking release channel"),
    ("Tạo bản sao lưu cấu hình nguyên tử", "Creating atomic backup snapshot"),
    ("Tải & đồng bộ mã nguồn ALPORA OS", "Synchronizing OTA update package"),
    ("Làm mới bộ đệm giao diện & tài nguyên", "Refreshing shell & theme caches"),
    ("Khởi động lại dịch vụ ALPORA Shell", "Restarting poly-shell.service"),
)


def _wait_if_hold(hold: bool) -> None:
    if hold and sys.stdin.isatty():
        try:
            input("\nNhấn Enter để đóng cửa sổ...")
        except (EOFError, KeyboardInterrupt):
            pass


def _run_apply_flow(service: UpdateService, tui: UpdateCenterTUI, branch: str, hold: bool = False) -> int:
    """Execute the 5-step OTA update flow with progress display and atomic single apply_update call."""
    _safe_print(tui.render_apply_header(branch))

    # Step 1 & 2 before invoking service.apply_update once
    for idx in (1, 2):
        vi, en = _APPLY_STEPS[idx - 1]
        _safe_print(tui.render_step(idx, len(_APPLY_STEPS), vi, en))

    # Step 3: Download & synchronize OTA package via single service.apply_update call
    vi3, en3 = _APPLY_STEPS[2]
    _safe_print(tui.render_step(3, len(_APPLY_STEPS), vi3, en3))
    res = service.apply_update(branch=branch)

    if not res.get("success"):
        err_box, _ = tui.render_apply_result(res)
        _safe_print(err_box, file=sys.stderr)
        _wait_if_hold(hold)
        return 1

    # Step 4: Refresh shell & theme caches
    vi4, en4 = _APPLY_STEPS[3]
    _safe_print(tui.render_step(4, len(_APPLY_STEPS), vi4, en4))

    # Step 5: Restart poly-shell.service only after verified success
    vi5, en5 = _APPLY_STEPS[4]
    _safe_print(tui.render_step(5, len(_APPLY_STEPS), vi5, en5))
    try:
        subprocess.run(["systemctl", "--user", "restart", "poly-shell.service"], check=False)
    except Exception:
        pass

    summary_box, _ = tui.render_apply_result(res)
    _safe_print(summary_box)
    _wait_if_hold(hold)
    return 0


def _run_tui_flow(service: UpdateService, tui: UpdateCenterTUI, args: argparse.Namespace) -> int:
    """Display full Update Center TUI and handle auto-apply or interactive shortcuts."""
    branch = getattr(args, "branch", "main") or "main"
    auto_apply = bool(getattr(args, "auto_apply", False))
    interactive = bool(getattr(sys.stdin, "isatty", lambda: False)()) and not auto_apply

    info = service.check_update(force=True)
    _safe_print(tui.render_check(info, show_shortcuts=interactive))

    if auto_apply:
        return _run_apply_flow(service, tui, branch=branch, hold=bool(getattr(args, "hold", False)))

    if not interactive:
        return 0

    while True:
        key = _read_single_key()
        lower = key.lower()
        if lower in ("u", "\r", "\n"):
            return _run_apply_flow(service, tui, branch=branch, hold=True)
        if lower == "c":
            info = service.check_update(force=True)
            _safe_print("")
            _safe_print(tui.render_check(info, show_shortcuts=True))
        elif lower == "d":
            _safe_print("")
            _safe_print(tui.render_diagnostics(service))
            _safe_print("  [C] Quay lại kiểm tra   [U / Enter] Cập nhật ngay   [Q] Thoát")
        elif lower in ("q", "\x1b", "\x03", "\x04", ""):
            return 0


def handle_update(args: argparse.Namespace) -> int:
    """Dispatch `poly-shell update <subcommand>`."""
    service = UpdateService()
    action = getattr(args, "update_action", None)
    tui = UpdateCenterTUI()

    if action == "check" or (action is None and getattr(args, "json", False)):
        info = service.check_update(force=True)
        if getattr(args, "json", False):
            _safe_print(json.dumps(info, ensure_ascii=False))
            return 0
        _safe_print(tui.render_check(info, show_shortcuts=False))
        return 0

    if action == "apply":
        branch = getattr(args, "branch", "main") or "main"
        hold = bool(getattr(args, "hold", False))
        return _run_apply_flow(service, tui, branch=branch, hold=hold)

    if action == "status":
        ver = service.get_current_version()
        if getattr(args, "json", False):
            _safe_print(json.dumps({"version": ver}, ensure_ascii=False))
        else:
            _safe_print(f"ALPORA OS Version: {ver}")
        return 0

    if action == "tui" or action is None:
        return _run_tui_flow(service, tui, args)

    return 0
