# MetOcean

A web dashboard for tracking offshore drilling vessels, working out which wells they drilled (and when) from their AIS positions, attaching weather / sea-state data to each well, and syncing the results into Merit.

Built with Python, [NiceGUI](https://nicegui.io) and SQLite.

## What it does

1. **Tracks vessels.** You add vessels by IMO number. The app pulls their position history from the Datalastic AIS API and keeps it up to date in the background.
2. **Detects wells.** When a vessel sits still in one spot for long enough, that's almost always a well. The detection step finds those stationary periods and turns them into well candidates with a start date, end date and location.
3. **Lets an analyst review them.** Candidates show up as pending wells. You confirm, edit, ignore or merge them on the vessel page. If a vessel goes back to a well it already drilled, the app raises an extension/reopen proposal instead of creating a duplicate.
4. **Adds weather.** For confirmed wells it fetches hourly data from Stormglass (wave height, wave period, current speed) and boils it down to daily summaries, so you can see how many days were over the operating limits.
5. **Syncs with Merit.** Users log in with their Merit account. Each vessel can be linked to a Merit rig, and the app compares its wells with Merit's operations, flags mismatches, and can create operations and push daily weather reports into Merit.
6. **Keeps an audit trail.** Every user action and background job is written to an audit log that admins can search and export.

## Pages

| Route | What's there |
|---|---|
| `/` | Dashboard: pending actions, weather exceedance across the fleet, system health |
| `/vessels` | Fleet list + map, add/remove vessels, live monitoring toggle |
| `/vessels/{id}` | Vessel timeline: wells list, map, daily ribbon, detection controls, Excel export |
| `/wells` | All confirmed wells grouped by vessel, with Merit sync status and weather sparklines |
| `/wells/{id}` | Single well detail |
| `/review` | Analysis overview |
| `/settings` | API key status, detection parameters, weather thresholds |
| `/admin/audit` | Audit log (admins only) |
| `/admin/scheduler` | Background jobs and per-vessel sync status (admins only) |
| `/healthz` | Plain `ok` health check for load balancers / uptime monitors (no login needed) |
| `/login`, `/logout` | Merit sign-in |

## Getting started

You need Python 3.11 or newer (developed on 3.13).

```bash
git clone https://github.com/diabdimash/metocean.git
cd metocean

python -m venv .venv
# Windows
.venv\Scripts\activate
# macOS / Linux
source .venv/bin/activate

pip install -r requirements.txt
```

Copy the example env file and fill in your keys:

```bash
cp .env.example .env      # Windows: copy .env.example .env
```

At minimum you need `DATALASTIC_API_KEY` and `STORMGLASS_API_KEY`. Without them the app still runs, but position syncing and weather fetching won't work (the Settings page shows which keys are missing and has a Test button for each).

Run it:

```bash
python main.py
```

Then open http://localhost:8040 and sign in with your Merit email and password.

On first start the app creates `metocean.db` next to `main.py` and runs all the database migrations automatically. There's nothing to set up by hand.

## Configuration

Everything is read from environment variables (or the `.env` file). See [.env.example](.env.example) for the full list.

| Variable | Required | Notes |
|---|---|---|
| `DATALASTIC_API_KEY` | yes | AIS positions |
| `STORMGLASS_API_KEY` | yes | Weather data |
| `NICEGUI_STORAGE_SECRET` | in production | Signs session cookies. Use a long random string |
| `METOCEAN_ENV` | no | `development` (default) or `production` |
| `METOCEAN_PORT` | no | Defaults to `8040` |
| `ADMIN_EMAILS` | no | Comma-separated emails that always get admin access |
| `DETECTION_SPEED_THRESHOLD`, `DETECTION_RADIUS_NM`, `DETECTION_MIN_DAYS`, `DETECTION_GAP_DAYS` | no | Override the detection settings from the Settings page |
| `AUDIT_RETENTION_DISABLED` | no | Set to `1` to keep audit rows forever |

Config is resolved in this order: environment variable, then the value saved in the database from the Settings page, then the built-in default.

### Admin access

A user is an admin if their Merit role is Admin or Riser Manager, **or** their email is listed in `ADMIN_EMAILS`. Admins see the audit log and scheduler pages.

### Running in production

Set `METOCEAN_ENV=production` and a proper `NICEGUI_STORAGE_SECRET` (at least 32 characters):

```bash
python -c "import secrets; print(secrets.token_urlsafe(64))"
```

In production mode the app turns off auto-reload and refuses to start if the secret is missing, too short, or still the dev placeholder. Point your load balancer's health check at `/healthz`.

## How well detection works

The logic lives in [services/well_detection.py](services/well_detection.py). Roughly:

1. Load the vessel's AIS positions for the date range.
2. Keep only the points where the vessel is basically stopped (speed at or below `speed_threshold`, default 0.5 kn).
3. Cluster those points by distance: anything within `radius_nm` (default 0.3 nm) of the cluster belongs to the same location.
4. Split each cluster wherever there's a gap in the data longer than `gap_days` (default 5 days), so leaving and coming back months later counts as a separate visit.
5. Drop anything shorter than `min_days` (default 7 days). What's left becomes a well candidate.
6. If the latest candidate runs up to today, it's marked as ongoing.
7. Candidates that overlap an already confirmed well are turned into extension/reopen proposals instead of new wells.

The defaults can be changed globally on the Settings page or per vessel from the vessel page.

## Background jobs

The scheduler ([core/scheduler.py](core/scheduler.py)) runs inside the app process using APScheduler:

- **Sync and detect**: every 12 hours (02:00 and 14:00 UTC). For every vessel with live monitoring on, it pulls new AIS positions, re-runs detection, and fetches any missing weather days for confirmed wells (capped per run to spread out the Stormglass quota).
- **Startup catch-up**: a few seconds after startup, it syncs any vessel that hasn't been synced in the last 12 hours, so restarts don't cause gaps.
- **Audit retention**: prunes old audit rows by tier (short-lived UI events go after 90 days, config changes, weather fetches and job runs after 2 years, and well edits / Merit pushes are never deleted).

Admins can see the job status and trigger runs by hand from `/admin/scheduler`.

## Merit integration

Merit is the system the rig team uses to record well operations. The code is under [services/merit/](services/merit/):

- `transport.py` handles login and raw HTTP calls (cookie based, same as the Merit web app).
- `client.py` wraps the endpoints MetOcean uses (rigs, operators, operations, daily reports).
- [services/merit_sync.py](services/merit_sync.py) compares MetOcean wells with Merit operations and gives each well a status:
  - `unpushed`: Merit has no matching operation
  - `synced_current`: dates match and Merit is up to date
  - `synced_new_data`: dates match but MetOcean has weather days Merit doesn't
  - `conflict`: something close exists in Merit but the dates don't line up
- [services/merit_push.py](services/merit_push.py) creates operations and pushes daily reports, with validation and audit logging. Pushes are always started by a user, never by the scheduler.

There's also a small standalone script for checking the Merit API by hand:

```bash
set MERIT_EMAIL=you@example.com
set MERIT_PASSWORD=yourpassword
python -m scripts.merit_probe
```

## Project layout

```
main.py                 entry point: env checks, page registration, starts NiceGUI
core/                   config, scheduler, admin rules, audit retention, weather thresholds
database/
  connection.py         SQLite connection helpers + settings table
  migrations/           numbered schema migrations, applied automatically on startup
repositories/           all SQL lives here (one module per table / area)
services/               business logic and external APIs
  datalastic.py         AIS positions
  stormglass.py         weather data
  well_detection.py     the detection algorithm
  merit/                Merit API client
  merit_sync.py         MetOcean vs Merit comparison
  merit_push.py         writing to Merit
  well_export.py        Excel export for rig date verification
ui/
  pages/                one module per route
  components/           reusable UI pieces, grouped by page
  middleware/auth.py    login check on every request
  styles.py, tokens.py  colours and shared CSS
scripts/                small command line tools (Merit probe, audit inspection)
```

The general rule is: pages call services or repositories, services call repositories and external APIs, and only repositories touch SQL.

### Adding a database change

Add a new file in `database/migrations/` named with the next number (e.g. `m013_something.py`). It needs a `VERSION` (the next integer), a short `NAME`, an `up(cursor)` function that applies the change, and a `detect(cursor)` function that returns `True` if the change is already there. It runs automatically on the next start and is recorded so it never runs twice. Don't edit migrations that have already shipped.

## Notes

- The database file, `.env` and the `.nicegui/` session folder are git-ignored. Don't commit them, the database has real fleet data in it.
- The app is single-process. SQLite is fine for this, but don't run several instances against the same database file.
