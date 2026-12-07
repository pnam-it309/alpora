## Problem

Describe the root cause, affected trust boundary or component, and user/system impact.

## Resulting behaviour

Describe the updated behaviour, constraints enforced, and fallback/error paths.

## Open points

List any remaining limitations, follow-ups, or unverified device/compositor environments.

## Configuration migration

Describe any changes to `settings.json`, `XDG_*` state/runtime paths, systemd units (including `previous_*_unit_texts()`), or `None` if no migration is required.

## Validation performed

- [ ] `./scripts/check < /dev/null`
- [ ] `ruff check poly_shell/ tests/`
- [ ] `shellcheck -x -S warning install/*.sh scripts/*.sh scripts/check scripts/format scripts/pre-push` (if shell files changed)
- [ ] `cc -std=c11 -O2 -Wall -Wextra -Werror -fsyntax-only poly_shell/core/fast_ipc_client.c` (if C client changed)

### Neutrality Checklist

- [ ] Uses `Paths.current()` / `XDG_*` (no hardcoded `~/.config`, `~/.local`, or `/tmp` runtime paths)
- [ ] Respects `app.slice` / `session.slice` / `background.slice` and preserves upgrade compatibility
- [ ] Works across all themes, honours `reducedMotion`, and keeps `en/vi/es/ru` i18n keys synchronized
- [ ] Keeps compositor/distro handling neutral via adapters/fallbacks
- [ ] Validates untrusted inputs at boundaries (no option injection, traversal, symlink escape, or unbounded reads)
- [ ] Every `.py`, `.qml`, and `.js` source file remains `<= 500` lines
