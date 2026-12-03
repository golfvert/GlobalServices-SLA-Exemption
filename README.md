# Global Services SLA Exemption

A one-page form (GitHub Pages) for recording SLA exemptions for WIS2 Global Services. Each accepted entry becomes one line in `data/sla-exemptions.jsonl`, which a separate workflow can turn into monthly numbers.

## How it works

1. The user fills the form at `https://<owner>.github.io/<repo>/`: Global Service, description, start and end (UTC), and the exemption duration in whole hours. The page checks the fields (end after start, end in the past, whole number, text length).
2. Submitting opens a **prefilled GitHub issue** titled `[SLA Exemption] ...` whose body holds the entry as a JSON block. The user presses *Create*. No token ever lives in the page.
3. `.github/workflows/ingest-sla-exemption.yml` runs on the new issue. `scripts/ingest_issue.py` checks the entry again against `config/global-services.json`, appends one line to `data/sla-exemptions.jsonl`, commits, comments on the issue and closes it. If the entry is invalid, it comments with the reasons and leaves the issue open; editing the issue re-runs the check.

The issue trail doubles as an audit log: who submitted what, and when.

## Files

| Path | Purpose |
|---|---|
| `index.html` | The form (plain HTML/JS, no build step) |
| `config/global-services.json` | List of Global Services and form settings. Edit this to add or retire a service |
| `data/sla-exemptions.jsonl` | The data: one JSON object per line |
| `scripts/ingest_issue.py` | Validation and append (Python standard library only) |
| `.github/workflows/ingest-sla-exemption.yml` | Runs the script on new or edited `[SLA Exemption]` issues |

## Record format (`data/sla-exemptions.jsonl`)

```json
{"schema_version":1,"issue":12,"global_service":"fr-meteofrance-global-broker","service_type":"Global Broker","start":"2026-11-04T08:00:00Z","end":"2026-11-04T10:00:00Z","duration_minutes":120,"exemption_hours":2,"comment":"...","submitted_by":"login","submitted_at":"2026-11-03T16:02:11Z"}
```

- All times are UTC (ISO 8601 with `Z`).
- `exemption_hours` is what the user typed; `duration_minutes` is computed from `start` and `end`.
- `issue` is the GitHub issue number and is unique, so re-running the workflow never adds a duplicate.
- An exemption that spans two months is stored once; the monthly workflow should split it by `start`/`end`.

Reading it in the monthly workflow:

```python
import pandas as pd
df = pd.read_json("data/sla-exemptions.jsonl", lines=True)
```

## Setup

1. Copy these files to the root of the repository's default branch.
2. **Settings → Pages**: deploy from branch, default branch, `/ (root)`.
3. **Settings → Actions → General → Workflow permissions**: *Read and write permissions*.
4. If the site is on a custom domain, set `"repository": "owner/name"` in `config/global-services.json` (otherwise it is detected from `<owner>.github.io/<repo>`).
5. **Settings → General → Features**: keep *Issues* turned on.

If the default branch is protected against direct pushes, allow `github-actions[bot]` to bypass, or change the workflow to open a pull request instead.

## Settings in `config/global-services.json`

- `require_collaborator` (default `true`): only the repository owner, organisation members and collaborators are accepted; anyone else gets a rejection comment. Set to `false` to accept any GitHub user.
- `duration_field`: label, help text and allowed range (default 0 to 8784 hours) of the exemption duration.
- `comment_max_length`: maximum length of the description (default 2000).

## Global Service list

Taken from the WMO page "WIS 2.0 Global Services" (last update 28 October 2025), checked 3 December 2026: 4 Global Brokers, 6 Global Caches, 3 Global Discovery Catalogues, 2 Global Monitors. Check the identifiers against the WIS2 centre-ids you already use before going live.
