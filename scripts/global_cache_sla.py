#!/usr/bin/env python3
"""Compute monthly SLA breaches per Global Cache.

For each month in the window (the 6 previous full months plus the current month so far):
  prometheus_breach_hours = count_over_time(METRIC[month]) - sum_over_time(METRIC[month])
  exempted_hours          = sum of exemption_hours of Global Cache exemptions that START in that month
                            (an exemption with global_service "all" counts for every Global Cache)
  sla_breaches            = max(0, prometheus_breach_hours - exempted_hours)

Full months are queried at the first second of the next month with a range equal to the month's length.
The current month is queried at "now" with a range from the 1st of the month 00:00 UTC.

Results go to results/global-cache/<YYYY-MM>.json (one file per month), and every run also rebuilds
results/global-cache/sla.json and sla.csv (one row per month and cache, for Grafana) and index.json
(every month, for the results page).
Run with --export-only to rebuild those two files without querying Prometheus. Months outside the window are
never touched, so closed history stays as it was last computed.

Environment (all optional):
  PROMETHEUS_URL  default https://globalbroker.meteo.fr/prometheus
  SLA_METRIC      default wmo_wis2:scgc_cache_sla_met_combined_broad:1h
  SLA_MONTHS      number of full months before the current one, default 6
  DATA_DIR        default data
  RESULTS_DIR     default results/global-cache
  PROMETHEUS_USERNAME, PROMETHEUS_PASSWORD
                  HTTP basic authentication (the workflow passes the USERNAME and PASSWORD secrets)
  NOW             override "now" (ISO 8601 UTC, e.g. 2026-12-03T20:00:00Z), for tests
Standard library only.
"""
import base64
import csv
import glob
import json
import os
import sys
import urllib.parse
import urllib.request
from datetime import datetime, timezone

PROMETHEUS_URL = os.environ.get("PROMETHEUS_URL", "https://globalbroker.meteo.fr/prometheus").rstrip("/")
METRIC = os.environ.get("SLA_METRIC", "wmo_wis2:scgc_cache_sla_met_combined_broad:1h")
MONTHS = int(os.environ.get("SLA_MONTHS", "6"))
DATA_DIR = os.environ.get("DATA_DIR", "data")
CONFIG_PATH = os.environ.get("CONFIG_PATH", "config/global-services.json")
RESULTS_DIR = os.environ.get("RESULTS_DIR", "results/global-cache")
SERVICE_TYPE = "Global Cache"
ALL = "all"  # global_service value of an exemption covering every Global Cache


def utc(dt_str):
    return datetime.strptime(dt_str, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


def iso(dt):
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def month_start(year, month):
    return datetime(year, month, 1, tzinfo=timezone.utc)


def add_months(dt, n):
    y, m = divmod(dt.year * 12 + (dt.month - 1) + n, 12)
    return month_start(y, m + 1)


def get_now():
    v = os.environ.get("NOW")
    return utc(v) if v else datetime.now(timezone.utc).replace(microsecond=0)


def window_start(now, months=MONTHS):
    """1st of the month, `months` months before the current one (00:00 UTC)."""
    return add_months(month_start(now.year, now.month), -months)


def periods(now, months=MONTHS):
    """[(label, start, end, query_time, complete)] oldest first."""
    out = []
    current = month_start(now.year, now.month)
    for i in range(months, 0, -1):
        s = add_months(current, -i)
        e = add_months(s, 1)
        out.append((s.strftime("%Y-%m"), s, e, e, True))
    out.append((current.strftime("%Y-%m"), current, now, now, False))
    return out


def query(range_seconds, at):
    q = f"count_over_time({METRIC}[{range_seconds}s]) - sum_over_time({METRIC}[{range_seconds}s])"
    url = f"{PROMETHEUS_URL}/api/v1/query?" + urllib.parse.urlencode({"query": q, "time": int(at.timestamp())})
    headers = {"Accept": "application/json", "User-Agent": "sla-exemption-action"}
    user, password = os.environ.get("PROMETHEUS_USERNAME", ""), os.environ.get("PROMETHEUS_PASSWORD", "")
    if user or password:
        token = base64.b64encode(f"{user}:{password}".encode()).decode()
        headers["Authorization"] = f"Basic {token}"
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=60) as r:
        payload = json.load(r)
    if payload.get("status") != "success":
        raise RuntimeError(f"Prometheus error: {payload.get('error', payload)}")
    result = {}
    for item in payload["data"]["result"]:
        cache = item["metric"].get("global_cache")
        if cache:
            result[cache] = float(item["value"][1])
    return result, q


def load_exemptions():
    recs = []
    for path in sorted(glob.glob(os.path.join(DATA_DIR, "*-sla-exemptions.jsonl"))):
        with open(path, encoding="utf-8") as fh:
            recs += [json.loads(l) for l in fh if l.strip()]
    return [r for r in recs if r.get("service_type") == SERVICE_TYPE]


def same_as_existing(path, doc):
    """True when only computed_at differs, so unchanged full months are not rewritten."""
    if not os.path.exists(path):
        return False
    with open(path, encoding="utf-8") as fh:
        old = json.load(fh)
    volatile = ("computed_at",)
    strip = lambda d: {k: v for k, v in d.items() if k not in volatile}
    return strip(old) == strip(doc)


def as_number(x):
    return int(x) if float(x).is_integer() else round(x, 3)


def configured_caches():
    """Global Cache ids listed in the service list. Only these are reported; anything else
    Prometheus returns (e.g. a retired cache) is ignored."""
    with open(CONFIG_PATH, encoding="utf-8") as fh:
        cfg = json.load(fh)
    return {s["id"] for g in cfg["service_types"] if g["type"] == SERVICE_TYPE for s in g["services"]}


def main():
    now = get_now()
    allowed = configured_caches()
    exemptions = [r for r in load_exemptions() if r["global_service"] in allowed or r["global_service"] == ALL]
    os.makedirs(RESULTS_DIR, exist_ok=True)
    summary = []

    for label, start, end, at, complete in periods(now):
        rng = int((end - start).total_seconds())
        if rng <= 0:
            continue
        raw, q = query(rng, at)
        raw = {c: v for c, v in raw.items() if c in allowed}

        exempt, ids = {}, {}
        for r in exemptions:
            s = utc(r["start"])
            if start <= s < add_months(start, 1):
                for c in (sorted(allowed) if r["global_service"] == ALL else [r["global_service"]]):
                    exempt[c] = exempt.get(c, 0) + r["exemption_hours"]
                    ids.setdefault(c, []).append(r["issue"])

        caches = {}
        for cache in sorted(set(raw) | set(exempt)):
            b = raw.get(cache)
            e = exempt.get(cache, 0)
            caches[cache] = {
                "prometheus_breach_hours": None if b is None else as_number(b),
                "exempted_hours": e,
                "exemption_ids": sorted(ids.get(cache, [])),
                "sla_breaches": None if b is None else as_number(max(0.0, b - e)),
            }

        doc = {
            "month": label,
            "complete": complete,
            "period_start": iso(start),
            "period_end": iso(end),
            "computed_at": iso(now),
            "query": q,
            "query_time": iso(at),
            "metric": METRIC,
            "caches": caches,
        }
        path = os.path.join(RESULTS_DIR, f"{label}.json")
        if not complete or not same_as_existing(path, doc):
            with open(path, "w", encoding="utf-8") as fh:
                json.dump(doc, fh, indent=2, ensure_ascii=False)
                fh.write("\n")
        summary.append((label, caches))

    for label, caches in summary:
        line = ", ".join(f"{c}={v['sla_breaches']}" for c, v in caches.items())
        print(f"{label}: {line}")
    export_flat()
    return 0


# ---------- flat export for Grafana (Infinity data source) and the results page ----------

EXPORT_FIELDS = ["month", "month_start", "global_cache", "prometheus_breach_hours", "exempted_hours",
                 "sla_breaches", "complete", "query_time"]


def export_flat():
    """Write sla.json, sla.csv (one row per month and Global Cache) and index.json (all months) in RESULTS_DIR."""
    rows, months = [], []
    allowed = configured_caches()
    for path in sorted(glob.glob(os.path.join(RESULTS_DIR, "[0-9][0-9][0-9][0-9]-[0-9][0-9].json"))):
        with open(path, encoding="utf-8") as fh:
            doc = json.load(fh)
        doc["caches"] = {c: v for c, v in doc["caches"].items() if c in allowed}
        months.append({k: doc.get(k) for k in ("month", "complete", "period_start", "period_end", "query_time")} |
                      {"caches": {c: {k: v[k] for k in ("prometheus_breach_hours", "exempted_hours", "sla_breaches")}
                                  for c, v in sorted(doc["caches"].items())}})
        for cache, v in sorted(doc["caches"].items()):
            rows.append({
                "month": doc["month"],
                "month_start": doc["period_start"],
                "global_cache": cache,
                "prometheus_breach_hours": v["prometheus_breach_hours"],
                "exempted_hours": v["exempted_hours"],
                "sla_breaches": v["sla_breaches"],
                "complete": doc["complete"],
                "query_time": doc.get("query_time"),
            })
    with open(os.path.join(RESULTS_DIR, "sla.json"), "w", encoding="utf-8") as fh:
        json.dump(rows, fh, indent=1, ensure_ascii=False)
        fh.write("\n")
    with open(os.path.join(RESULTS_DIR, "sla.csv"), "w", encoding="utf-8", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=EXPORT_FIELDS, lineterminator="\n")
        w.writeheader()
        for r in rows:
            w.writerow({k: ("" if r[k] is None else str(r[k]).lower() if isinstance(r[k], bool) else r[k])
                        for k in EXPORT_FIELDS})
    # Every month, including months Prometheus returned nothing for, for the results page.
    with open(os.path.join(RESULTS_DIR, "index.json"), "w", encoding="utf-8") as fh:
        json.dump({"months": months}, fh, indent=1, ensure_ascii=False)
        fh.write("\n")
    print(f"Exported {len(rows)} rows to {RESULTS_DIR}/sla.json and sla.csv, {len(months)} months to index.json")


if __name__ == "__main__":
    if "--export-only" in sys.argv:
        export_flat()
        sys.exit(0)
    sys.exit(main())
