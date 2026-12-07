# Poly Shell UI requirements

The user requires every UI change to work with all visual themes and future themes.
Use the live semantic palette from Session / theme/Theme.qml for surfaces, text,
icons, strokes and accents, including Timeline's intermediate palettes. Never bake
Alpine's sage colors or a reference image's purple colors into components. Preserve
Work/Vibe mode independence, configured geometry, reduced motion and real device
states. Follow docs/theme-design-contract.md.

The approved hover design is assets/reference/hover-faceted-approved.png. Keep the
hover menu compact and separate from the full control center. Open and begin closing
without timed hover delays; preserve pointer access across the gap to the bar.

Latest hover refinement: show Wi-Fi strength only through its status icon, keep
the three status cards compact, and use the shared configured panelRadius for
rounded surfaces. The user rejected bevelled/sharp hover corners.

The user subsequently requested matching the actual full quick-control panel.
Reuse its QuickSwitchTile, ControlRow and QuickActionButton components in the
hover view; do not introduce separate visual styling for these controls.

## Engineering Neutrality & Upstream Specs Rules

Every code change, bugfix, and PR MUST follow these 6 neutrality pillars (never encode machine-specific paths, single-theme colors, or single-compositor assumptions):

1. **Environment & XDG Neutrality**: Always resolve paths via `Paths.current()` and `XDG_*` (`XDG_CONFIG_HOME`, `XDG_STATE_HOME`, `XDG_DATA_HOME`, `XDG_CACHE_HOME`, `XDG_RUNTIME_DIR`). Never hardcode `~/.config`, `~/.local`, or shared `/tmp` paths for runtime sockets, PIDs, or caches.
2. **Process & Slice Neutrality**: Launch user apps and auxiliary windows (Settings, Welcome, Task Manager, PiP) in `app.slice` (`ExitType=cgroup`); launch core chrome, wallpaper, night light, caffeine, and lockscreen helpers in `session.slice` (`PartOf=graphical-session.target`, `OOMPolicy=continue` for shell); run housekeeping timers in `background.slice`.
3. **Theme, Mode & Accessibility Neutrality**: Keep `Work`/`Vibe` behavior modes independent from visual themes (`docs/architecture/theme-design-contract.md`); consume semantic tokens from `Session`/`Theme.qml`, honour `reducedMotion`, and keep all 4 locales (`en`, `vi`, `es`, `ru`) synchronized.
4. **Compositor & Distro Neutrality**: Route window/workspace actions through `CompositorAdapter` / `WindowTracker.qml` (`Hyprland`, `Sway`, `Niri`, `GenericWlroots`); preserve both Arch and non-Arch (`--ui-only`) installer paths.
5. **Trust-Boundary Neutrality**: Validate untrusted inputs at boundaries (IPC `daemon.py`, D-Bus/MPRIS, archives, URLs, CLI/QML): reject leading `-`, `NUL`/CR/LF, `..`/symlink escapes; enforce size caps, `https://` by default, and containment inside allowed directories.
6. **Upgrade & Reporting Neutrality**: Preserve legacy unit text in `previous_*_unit_texts()` for systemd upgrades and refuse user-modified/broken symlinks. Keep every source file `<= 500` lines and format every fix report/PR with the 5-part standard: `Problem`, `Resulting behaviour`, `Open points`, `Configuration migration`, `Validation performed`.
