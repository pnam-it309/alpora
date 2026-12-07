# Hướng dẫn bảo trì ALPORA

Tài liệu này là "bản đồ" để một người (hoặc agent) mới vẫn bảo trì được dự án.

## 1. Bản đồ kiến trúc

| Lớp | Thư mục | Vai trò | Quy tắc |
|---|---|---|---|
| Core Python | `poly_shell/core/` | state, IPC, daemon, i18n, resilience | Không import từ `commands/` hay `services/` |
| Services | `poly_shell/services/` | logic nghiệp vụ (organizer, update, storage...) | Mỗi service một file, không đụng UI |
| System/Theming | `poly_shell/system/`, `poly_shell/theming/` | desktop, lockscreen, themes, wallpaper | Mọi thay đổi theme phải rollback được |
| CLI | `poly_shell/commands/` + `cli.py` | lệnh `poly-shell ...` | Chỉ parse đối số rồi gọi service |
| Core QML | `shell/core/` | singleton trạng thái (Session, ThemeState...) | Gọi backend qua `Session.controller` |
| UI | `shell/panels/`, `shell/settings/`, `shell/components/` | giao diện | Màu lấy từ `Session`/`PolyTheme`, xem `AGENTS.md` |
| Phân phối | `install/`, `packaging/`, `.github/workflows/` | cài đặt, AUR, ISO, Pages | Sửa xong phải chạy dry-run |

Luồng chính: QML -> `poly-shell <lệnh>` (hoặc `bin/poly-ipc-fast`) -> `commands/` -> `services|system|theming` -> file trong `~/.config/poly-shell` và `~/.local/state`.

## 2. Quy ước bắt buộc
- Mỗi file nguồn dưới 500 dòng (`tests/test_file_budget.py` chặn). Tách theo trách nhiệm, đăng ký QML mới trong `shell/qmldir`.
- Không hardcode màu/đường dẫn người dùng; UI phải chạy với mọi theme (`docs/architecture/theme-design-contract.md`).
- Thêm chuỗi UI thì thêm key vào cả 4 locale `assets/locales/{en,vi,es,ru}.json` (`test_i18n.py` kiểm tra).
- Không `shell=True`; chạy lệnh ngoài qua `SafeRunner`/allowlist.
- Tính năng mới phải có test trong `tests/`.

## 3. Quy trình hằng ngày
1. `./scripts/setup-git-hooks.sh` một lần (pre-commit chạy Ruff + `./scripts/check`).
2. Làm trên nhánh `feat/...` hoặc `fix/...`, mở PR vào `main`.
3. Trước khi push: `python3 -m unittest discover -s tests < /dev/null` và `/usr/lib/qt6/bin/qmllint -I shell <file.qml>`.
4. Merge khi CI (`CI/CD Pipeline`, SonarCloud) xanh hết.

## 4. Lịch bảo trì định kỳ
- **Hằng tuần:** xem Issues/PR, chạy `poly-shell update check`, xem SonarCloud có issue mới.
- **Hằng tháng:** merge PR Dependabot, rà `known-issues.md`, dọn tag/nhánh cũ.
- **Mỗi quý:** chạy audit bảo mật (`poly-shell security audit`), rà file gần ngưỡng 400 dòng.

## 5. Phát hành
1. Cập nhật `CHANGELOG.md` (mục mới trên cùng) và version trong `packaging/`.
2. Đảm bảo `main` xanh, rồi `git tag vX.Y.Z && git push origin vX.Y.Z`.
3. Kiểm tra workflow AUR/ISO/Pages chạy thành công; kiểm tra `poly-shell update check` thấy bản mới.

## 6. Xử lý sự cố nhanh
| Triệu chứng | Kiểm tra |
|---|---|
| CI đỏ | `gh run list -R pnam-it309/alpora`, xem log job fail đầu tiên |
| SonarCloud fail | thường là hash yếu (MD5), regex backtracking, secret lộ |
| Theme không áp dụng | `poly-shell theme list`, xem `~/.local/state/poly-shell/` và `lockscreen.py` |
| Shell không lên | `quickshell -p shell` xem lỗi QML, chạy `qmllint` |
| Test treo | có test gọi `sudo`; chạy với `< /dev/null` |

## 7. Lộ trình gợi ý
- Ngắn hạn: giữ CI xanh, đưa `shell/demos/web/app.js` (771 dòng) xuống dưới 500.
- Trung hạn: thêm ảnh chụp tự động (`scripts/screenshot.sh`) vào CI cho các panel chính; CalDAV remote sync adapter cho iCalendar (`ical_sync.py`).
- Dài hạn: bên thứ hai review mọi PR (cập nhật `CODEOWNERS`), tách `poly_shell` thành package pip phát hành riêng.

## 8. Bộ Quy Tắc Trung Lập & Hướng Điều Hướng Khi Sửa Lỗi (Triage & Fix Routing)

Mọi bản vá phải bám chuẩn upstream (`systemd`, `XDG`, `Wayland`), không hardcode máy cá nhân, theme đơn lẻ, hoặc một compositor duy nhất.

### 6 Trụ cột Trung lập (Neutral Engineering Rules)

| Trụ cột | Nguyên tắc bắt buộc | Kiểm chứng tự động |
|---|---|---|
| **1. Environment & XDG Neutrality** | Dùng `Paths.current()` và `XDG_*` (`XDG_CONFIG_HOME`, `XDG_STATE_HOME`, `XDG_DATA_HOME`, `XDG_CACHE_HOME`, `XDG_RUNTIME_DIR`). Cấm hardcode `~/.config`, `~/.local`, `/tmp` cho file/socket/PID runtime. | `rg` + unit tests dùng env `XDG_*` tạm |
| **2. Process & Slice Neutrality** | App người dùng & Settings/Welcome/Task Manager/PiP chạy trong `app.slice` (`ExitType=cgroup`); core chrome, wallpaper, night light, caffeine & lockscreen chạy trong `session.slice` (`PartOf=graphical-session.target`); timer bảo trì chạy trong `background.slice`. | `test_app_launch.py`, `test_wallpaper.py`, `systemd-analyze --user verify` |
| **3. Theme, Mode & Accessibility Neutrality** | Tách `Work`/`Vibe` khỏi visual theme (`docs/architecture/theme-design-contract.md`); lấy semantic token từ `Session`/`Theme.qml`, tôn trọng `reducedMotion`, đồng bộ đủ 4 locale `en,vi,es,ru`. | `test_i18n.py`, `test_themes.py`, `qmllint` |
| **4. Compositor & Distro Neutrality** | Giao tiếp cửa sổ/workspace đi qua HAL (`CompositorAdapter` / `WindowTracker.qml`), hỗ trợ `Hyprland`, `Sway`, `Niri`, `GenericWlroots`; installer hỗ trợ cả Arch lẫn non-Arch (`--ui-only`). | `test_compositor_adapters.py`, `test_headless_session.py` |
| **5. Trust-Boundary Neutrality** | Validate đầu vào tại biên (IPC `daemon.py`, D-Bus/MPRIS, archive, URL, CLI/QML): chặn tiền tố `-`, NUL/CR/LF, `..`/symlink escape; áp giới hạn dung lượng, mặc định `https://`, containment trong thư mục hợp lệ. | Regression tests negative/injection cho từng handler |
| **6. Upgrade & Reporting Neutrality** | Giữ text unit systemd phát hành cũ trong `previous_*_unit_texts()`, từ chối ghi đè file người dùng tự sửa hoặc symlink gãy; giữ file nguồn `<= 500` dòng; báo cáo đủ 5 mục chuẩn. | `test_installation.py`, `test_file_budget.py`, `.github/PULL_REQUEST_TEMPLATE.md` |

### Bảng Điều Hướng Sửa Lỗi (Triage & Fix Routing)

| Loại lỗi / Ranh giới | File chuẩn / Helper dùng chung | Kiểm tra bắt buộc trước khi push |
|---|---|---|
| Đường dẫn runtime, PID, socket, config | `poly_shell/core/state.py` (`Paths.current()`, `atomic_json`), `XDG_RUNTIME_DIR` | `python3 -m unittest tests/test_state.py tests/test_ipc_daemon.py` |
| Vòng đời tiến trình, slice, unit systemd | `poly_shell/system/systemd.py` (`build_systemd_run_command`, `previous_*_unit_texts`, `_validate_managed_unit`), `shell/logic/AppLaunch.js` | `tests/test_installation.py`, `tests/test_wallpaper.py`, `tests/test_desktop.py` |
| Input ngoài, IPC, CLI args, archive, URL | `SafeRunner`, regex/allowlist tại biên, `resolve().is_relative_to(...)`, size cap | Regression tests theo module + `ruff check poly_shell/ tests/` + `cc -std=c11 -O2 -Wall -Wextra -Werror` |
| Giao diện QML, màu sắc, motion, i18n | `shell/core/Session.qml`, `shell/theme/Theme.qml`, `assets/locales/{en,vi,es,ru}.json` | `tests/test_i18n.py`, `tests/test_themes.py`, `./scripts/check < /dev/null` |
| Compositor & đa môi trường | `poly_shell/adapters/compositor_base.py`, `shell/core/WindowTracker.qml` | `tests/test_compositor_adapters.py`, `tests/test_headless_session.py` |
| Shell scripts & packaging | `install/*.sh`, `scripts/*.sh`, `packaging/aur/PKGBUILD` | `shellcheck -x -S warning ...`, `tests/test_installation.py` |

### Chuẩn Báo Cáo 5 Mục

Mọi PR và báo cáo hoàn tất công việc phải ghi rõ đủ 5 mục:
1. `Problem` — lỗi gốc, phạm vi ảnh hưởng, ranh giới tin cậy.
2. `Resulting behaviour` — hành vi mới sau khi sửa và các giới hạn/chặn được áp dụng.
3. `Open points` — phần chưa xử lý, giả định hoặc rủi ro còn lại.
4. `Configuration migration` — tác động tới cấu hình/unit/state cũ và đường nâng cấp an toàn.
5. `Validation performed` — lệnh kiểm tra thực tế đã chạy và kết quả cụ thể.
