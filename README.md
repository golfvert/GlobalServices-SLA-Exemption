# Global Services SLA Exemption

Two pages on GitHub Pages for recording SLA exemptions for WIS2 Global Services. Entries are stored as JSON Lines, one file per year, which a separate workflow can turn into monthly numbers.

- `index.html`: the form to add an exemption (also used to edit one).
- `manage.html`: the list of exemptions for a year, with a pen icon to edit and a bin icon to delete each entry.

## How it works

1. **Add:** the user fills the form at `https://<owner>.github.io/<repo>/`: Global Service, description, start and end (UTC), and the exemption duration in whole hours. The page checks the fields (end after start, end in the past, whole number, text length).
2. **Edit:** on `manage.html`, the pen opens the same form, prefilled, at `index.html?edit=<id>&year=<year>`.
3. **Delete:** on `manage.html`, the bin asks for confirmation.
4. Each action opens a **prefilled GitHub issue** titled `[SLA Exemption] ...` (or `[SLA Exemption] update #id ...` / `delete #id ...`) whose body holds a JSON block with `"action": "create" | "update" | "delete"`. The user presses *Create*. No token ever lives in the pages.
5. `.github/workflows/ingest-sla-exemption.yml` runs on the issue. `scripts/ingest_issue.py` checks the request against `config/global-services.json`, updates the yearly files, commits, comments on the issue and closes it. If the request is invalid, it comments with the reasons and leaves the issue open; editing the issue re-runs the check.

The issue trail doubles as an audit log: who added, changed or deleted what, and when.

## Files

| Path | Purpose |
|---|---|
| `index.html` | Add or edit form (plain HTML/JS, no build step) |
| `manage.html` | List, edit and delete page |
| `assets/` | Shared script and stylesheet |
| `config/global-services.json` | List of Global Services and form settings. Edit this to add or retire a service |
| `data/<year>-sla-exemptions.jsonl` | The data: one JSON object per line, in the file of the year the exemption **started** |
| `data/index.json` | List of yearly files (kept up to date by the workflow) |
| `scripts/ingest_issue.py` | Validation and update (Python standard library only) |
| `.github/workflows/ingest-sla-exemption.yml` | Runs the script on new or edited `[SLA Exemption]` issues |

## Record format (`data/2026-sla-exemptions.jsonl`)

```json
{"schema_version":1,"issue":12,"global_service":"fr-meteofrance-global-broker","service_type":"Global Broker","start":"2026-11-04T08:00:00Z","end":"2026-11-04T10:00:00Z","duration_minutes":120,"exemption_hours":2,"comment":"...","submitted_by":"login","submitted_at":"2026-11-03T16:02:11Z"}
```

- All times are UTC (ISO 8601 with `Z`).
- `issue` is the exemption's id: the number of the issue that created it. It never changes, even after edits.
- `exemption_hours` is what the user typed; `duration_minutes` is computed from `start` and `end`.
- After an edit the record also has `updated_by`, `updated_at` and `change_issues` (the issues that changed it). If an edit moves the start into another year, the record moves to that year's file.
- Each file is sorted by start time.
- An exemption that crosses into the next month (or year) is stored once, in the file of its start year; the monthly workflow should split it by `start`/`end`.

Reading it in the monthly workflow:

```python
import glob
import pandas as pd
df = pd.concat(pd.read_json(f, lines=True) for f in glob.glob("data/*-sla-exemptions.jsonl"))
```

## Setup

1. Copy these files to the root of the repository's default branch.
2. **Settings → Pages**: deploy from branch, default branch, `/ (root)`.
3. **Settings → Actions → General → Workflow permissions**: *Read and write permissions*.
4. If the site is on a custom domain, set `"repository": "owner/name"` in `config/global-services.json` (otherwise it is detected from `<owner>.github.io/<repo>`).
5. **Settings → General → Features**: keep *Issues* turned on.

If the default branch is protected against direct pushes, allow `github-actions[bot]` to bypass, or change the workflow to open a pull request instead.

## Settings in `config/global-services.json`

- `require_collaborator` (default `true`): only the repository owner, organisation members and collaborators are accepted; anyone else gets a rejection comment. Set to `false` to accept any GitHub user; people who are not collaborators can then only edit or delete their own entries.
- `duration_field`: label, help text and allowed range (default 0 to 8784 hours) of the exemption duration.
- `comment_max_length`: maximum length of the description (default 2000).

## Global Service list

Taken from the WMO page "WIS 2.0 Global Services" (last update 28 October 2025), checked 3 December 2026: 4 Global Brokers, 6 Global Caches, 3 Global Discovery Catalogues, 2 Global Monitors. Check the identifiers against the WIS2 centre-ids you already use before going live.

## Monthly Global Cache SLA breaches

`.github/workflows/global-cache-sla.yml` runs `scripts/global_cache_sla.py`, which computes, for each Global Cache and each month:

```
sla_breaches = max(0, prometheus_breach_hours - exempted_hours)
```

- `prometheus_breach_hours` comes from the Global Broker Prometheus (`https://globalbroker.meteo.fr/prometheus`):
  `count_over_time(wmo_wis2:scgc_cache_sla_met_combined_broad:1h[R]) - sum_over_time(...[R])`.
  For a full month, the query is made at 00:00 UTC on the 1st of the next month with `R` = the month's length.
  For the current month, it is made "now" with `R` = time since the 1st at 00:00 UTC.
- `exempted_hours` is the sum of `exemption_hours` of Global Cache exemptions that **start** in that month.
- The window is the 6 previous full months plus the current month so far. Older months are never rewritten.

**Authentication:** the Prometheus requests use HTTP basic authentication with the repository secrets `USERNAME` and `PASSWORD` (*Settings → Secrets and variables → Actions*).

**When it runs:** automatically after an exemption is created, edited or deleted, if it is a Global Cache exemption whose start (before or after an edit) is on or after the 1st of the month six months ago. It can also be run by hand from the Actions tab (*Compute Global Cache monthly SLA breaches → Run workflow*).

**Output:** `results/global-cache/<YYYY-MM>.json`, one file per month:

```json
{
  "month": "2026-11", "complete": true,
  "period_start": "2026-11-01T00:00:00Z", "period_end": "2026-12-01T00:00:00Z",
  "computed_at": "2026-12-03T20:49:37Z", "query": "...", "query_time": "2026-12-01T00:00:00Z",
  "metric": "wmo_wis2:scgc_cache_sla_met_combined_broad:1h",
  "caches": {
    "jp-jma-global-cache": {"prometheus_breach_hours": 4, "exempted_hours": 3, "exemption_ids": [20], "sla_breaches": 1}
  }
}
```

`complete` is `false` for the current month. A full month's file is only rewritten when its numbers change.
