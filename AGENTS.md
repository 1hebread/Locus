# AGENTS.md — Locus

Self-hosted school planner: shared schedule, bell times, collaborative homework tracker with per-user completion statuses, class attendance, duty roster, Web Push, PWA. FastAPI + Jinja2 + HTMX, async SQLAlchemy 2.0 (SQLite in tests, PostgreSQL in prod), Alembic, Package Manager `uv`.

## Commands

```bash
uv sync
uv run locus                      # dev server on :8010
uv run pytest -v
npm run css:build                 # rebuild tailwind.css after adding utility classes
uv run alembic upgrade head
uv run alembic revision --autogenerate -m "description"
uv run locus-vapid                # generate VAPID keys
git diff --check
```

Commits: English, Conventional Commits (`feat:`, `fix:`, `refactor:`, `chore:`). Body only for large changes, one bullet per change.

## Repository map

- `api/` — REST `/api/v1`; reference is `docs/api.md`, update it with endpoint/field changes.
- `web/` — SSR routes and HTMX partials; templates in `templates/<area>/` (base layout in `base.html`).
- `models/` — SQLAlchemy 2.0; `schemas/` — Pydantic v2.
- Non-obvious modules: `homework_rules.py` (one assignment per lesson+date), `homework_status.py` (personal statuses), `instance_settings.py` (DB overrides + school week), `attendance.py`, `duty.py`, `subgroup_helpers.py`, `lesson_suggestion.py`, `crypto.py` (Fernet for names/phones), `push.py`, `homework_cleanup.py` / `attendance_cleanup.py` (retention).
- `tests/` — pytest + httpx; factories in `helpers.py`, fixtures in `conftest.py`. Add tests next to the affected area.
- `docs/api.md`, `docs/privacy.md`, `.env.example` — keep in sync when touching endpoints, stored data or config.

## Backend rules

- Async only: `async def` endpoints, `AsyncSession`. Eager-load relationships (`selectinload`) before rendering templates or building schemas — no lazy loads (`MissingGreenlet`).
- `Subject`, `Lesson`, `Homework` are shared (no `user_id`). Personal completion lives in `homework_completions`; `Homework` has no `status` column — use `attach_statuses` / `attach_status` from `locus.homework_status` (defaults to `TODO`).
- One assignment per lesson + due date. Reject duplicates with `409` via `lesson_homework_exists`; real guarantee is the partial unique index `uq_homeworks_lesson_due_date` (unassigned rows exempt). Dashboard modal reuses the existing row.
- Instance settings: `instance_settings` rows override env vars, env stays the default. Add a setting = add a field to `InstanceSettings`. Snapshot is process-cached, refreshed on startup/save/reset; other workers pick it up only after restart.
- School week: `six_day_week` and `seven_day_week` off → Mon–Fri; six on/seven off → Mon–Sat (default); both on → Mon–Sun; seven without six is invalid (`422` API / `400` web, invalid env falls back to 6-day). Disabled weekdays keep data but are hidden and rejected everywhere (schedule, dashboard, attendance, duty, homework, summaries, suggestions); explicit reads return empty/non-school data. Use `get_school_days`, `is_school_weekday`, `is_school_date`, `next_school_date`, `previous_school_date`.
- Access dependencies in `api/deps.py`: `get_current_user*` (auth), `get_current_admin*` (`is_admin`), `get_current_headman*` (`is_headman` or `is_admin`; attendance marks, roster, duty roster). Admin cannot delete their own account. Auth checks `Authorization: Bearer` first, then the `locus_session` cookie. Passwords are bcrypt; API keys are hashed.
- Schema changes need an Alembic migration; never edit an applied migration.
- Push is disabled without `VAPID_PUBLIC_KEY` / `VAPID_PRIVATE_KEY`.

## Frontend rules

### Themes

- Use semantic tokens only: `surface-*`, `edge-*`, `fg-*`, `accent-*`, `danger-*`, `warning-ink`, `info-*`, `on-accent`, shadows `shadow-card` / `shadow-glow`. Never `zinc-*`, `emerald-*` or raw hex in templates (exceptions: theme preview swatches in settings, inline colors in `base.html`). Fixed `brand-*` is only for the week ribbon, gradient headers and subject/homework dots/badges.
- Palettes live in `app.css`: `:root` (dark, pure black), `html[data-theme="light"]`, `html[data-theme="pixel-dark"]`, `html[data-theme="pixel-light"]`. Pixel chrome via `html[data-theme^="pixel-"]`: square corners, chunky borders, stepped 4px `border-image`, hard offset shadows.
- Preference (`dark`, `light`, `system`, `pixel-dark`, `pixel-light`) is stored in `users.theme`; `base.html` renders it server-side into `data-theme` and `data-theme-pref`, and an inline script resolves `system` to `light`/`dark` and updates `theme-color` before `app.css` loads. `/settings` radios call `applyThemePreference()` (250 ms transition, no reload) and persist with `POST /settings/theme` (JSON `{"theme": "..."}`, `204`); roll back on failure.

### Dashboard and HTMX

Desktop (`hidden md:block`, one day) and mobile (`md:hidden`, all days in one scroll with sticky header and scroll-spy) trees coexist on the page. Therefore:

1. Target only with `closest`; never `hx-target="#hw-card-..."` — a global selector hits the desktop copy.
2. Status toggle `view` param: `?view=compact` → `dashboard/hw_compact_item.html`, `?view=unassigned` → `dashboard/hw_unassigned_item.html`, none → `homework/hw_item.html`.
3. Toggling buttons need `hx-disabled-elt="this"`.
4. Desktop ids use `desktop-`, mobile `mobile-...-{{ day.day_num }}`.

### Page navigation

Navigation from the dock/sidebar/mobile menu fades between pages client-side instead of reloading. A new top-level page reachable from those menus must be added to `SECTION_PATHS` in `src/locus/static/js/app.js`, otherwise it falls back to a full page reload.

### iOS PWA

- Use `apple-mobile-web-app-status-bar-style: default` with `theme-color="#000000"`; `black`/`black-translucent` widen the OS blur over the header. These meta tags are cached when the app is added to the home screen — changes require reinstalling.
- Sticky/fixed headers: opaque theme surface (`rgb(var(--c-surface))`, no `bg-black/95` + `backdrop-blur`, WebKit flickers), padding-top `calc(env(safe-area-inset-top, 0px) + 1.35rem)` (`.sticky-mobile-days-bar`, `.ios-safe-pt`).
- `.mobile-day-section` uses `.scroll-mt-safe`: `scroll-margin-top: calc(env(safe-area-inset-top, 0px) + 7.5rem)`.

## Documentation sync

Keep AGENTS.md to rules and invariants that cannot be read from the code; behavior catalogs belong in `docs/api.md` / `docs/privacy.md` / code. Update affected docs in the same change: endpoints and limits in `docs/api.md`, stored/encrypted data in `docs/privacy.md`, new settings in `.env.example`.
