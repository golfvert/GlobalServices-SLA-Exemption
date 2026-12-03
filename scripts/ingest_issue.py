#!/usr/bin/env python3
"""Validate an SLA exemption submitted through a GitHub issue and append it to the JSON Lines file.

Inputs (environment variables, set by the workflow):
  ISSUE_BODY, ISSUE_NUMBER, ISSUE_AUTHOR, ISSUE_AUTHOR_ASSOCIATION, ISSUE_CREATED_AT
Optional:
  CONFIG_PATH (default config/global-services.json)
  DATA_PATH   (default data/sla-exemptions.jsonl)
  RESULT_PATH (default ingest-result.md) - a Markdown message the workflow posts back on the issue.

Exit code 0 = appended, 1 = rejected (message in RESULT_PATH).
Standard library only.
"""
import json
import os
import re
import sys
from datetime import datetime, timezone

CONFIG_PATH = os.environ.get("CONFIG_PATH", "config/global-services.json")
DATA_PATH = os.environ.get("DATA_PATH", "data/sla-exemptions.jsonl")
RESULT_PATH = os.environ.get("RESULT_PATH", "ingest-result.md")

ISO_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
ALLOWED_ASSOCIATIONS = {"OWNER", "MEMBER", "COLLABORATOR"}
ALLOWED_KEYS = {"schema_version", "global_service", "service_type", "start", "end", "exemption_hours", "comment"}


def write_result(text):
    with open(RESULT_PATH, "w", encoding="utf-8") as fh:
        fh.write(text)


def parse_time(value, name, errors):
    if not isinstance(value, str) or not ISO_RE.match(value):
        errors.append(f"`{name}` must be a UTC time like 2026-12-01T10:00:00Z.")
        return None
    return datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


def extract_record(body):
    if "<!-- wis2-sla-exemption -->" not in body:
        raise ValueError("The issue does not contain the form marker. Please submit through the web form.")
    m = re.search(r"```json\s*(\{.*?\})\s*```", body, re.S)
    if not m:
        raise ValueError("No JSON block found in the issue.")
    try:
        rec = json.loads(m.group(1))
    except json.JSONDecodeError as exc:
        raise ValueError(f"The JSON block is not valid JSON: {exc}") from exc
    if not isinstance(rec, dict):
        raise ValueError("The JSON block must be an object.")
    return rec


def validate(rec, cfg):
    errors = []
    services = {s["id"]: g["type"] for g in cfg["service_types"] for s in g["services"]}

    extra = set(rec) - ALLOWED_KEYS
    if extra:
        errors.append(f"Unexpected fields: {', '.join(sorted(extra))}.")
    if rec.get("schema_version") != 1:
        errors.append("`schema_version` must be 1.")

    svc = rec.get("global_service")
    if svc not in services:
        errors.append(f"`global_service` `{svc}` is not in the configured list.")
    elif rec.get("service_type") != services[svc]:
        errors.append(f"`service_type` must be `{services[svc]}` for `{svc}`.")

    start = parse_time(rec.get("start"), "start", errors)
    end = parse_time(rec.get("end"), "end", errors)
    if start and end:
        if end <= start:
            errors.append("`end` must be after `start`.")
        if end > datetime.now(timezone.utc):
            errors.append("`end` must be in the past.")

    vf = cfg["duration_field"]
    val = rec.get("exemption_hours")
    if not isinstance(val, int) or isinstance(val, bool):
        errors.append("`exemption_hours` must be an integer.")
    elif not (vf["min"] <= val <= vf["max"]):
        errors.append(f"`exemption_hours` must be between {vf['min']} and {vf['max']}.")

    comment = rec.get("comment")
    if not isinstance(comment, str) or not comment.strip():
        errors.append("`comment` must be a non-empty text.")
    elif len(comment) > cfg["comment_max_length"]:
        errors.append(f"`comment` must be at most {cfg['comment_max_length']} characters.")

    return errors, start, end


def already_ingested(issue_number):
    if not os.path.exists(DATA_PATH):
        return False
    with open(DATA_PATH, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line and json.loads(line).get("issue") == issue_number:
                return True
    return False


def main():
    with open(CONFIG_PATH, encoding="utf-8") as fh:
        cfg = json.load(fh)

    issue_number = int(os.environ["ISSUE_NUMBER"])
    author = os.environ.get("ISSUE_AUTHOR", "")
    association = os.environ.get("ISSUE_AUTHOR_ASSOCIATION", "NONE")

    if cfg.get("require_collaborator", True) and association not in ALLOWED_ASSOCIATIONS:
        write_result(f"Sorry @{author}, only repository collaborators can submit SLA exemptions. "
                     "Ask a maintainer to add you, then reopen this issue.")
        return 1

    if already_ingested(issue_number):
        write_result(f"Issue #{issue_number} is already in `{DATA_PATH}`. Nothing to do.")
        return 0

    try:
        rec = extract_record(os.environ.get("ISSUE_BODY", ""))
    except ValueError as exc:
        write_result(f"Could not read the submission: {exc}")
        return 1

    errors, start, end = validate(rec, cfg)
    if errors:
        write_result("The submission was rejected:\n\n" + "\n".join(f"- {e}" for e in errors) +
                     "\n\nFix the JSON block (edit the issue) or submit a new entry through the form.")
        return 1

    out = {
        "schema_version": 1,
        "issue": issue_number,
        "global_service": rec["global_service"],
        "service_type": rec["service_type"],
        "start": rec["start"],
        "end": rec["end"],
        "duration_minutes": int((end - start).total_seconds() // 60),
        "exemption_hours": rec["exemption_hours"],
        "comment": rec["comment"].strip(),
        "submitted_by": author,
        "submitted_at": os.environ.get("ISSUE_CREATED_AT", ""),
    }

    os.makedirs(os.path.dirname(DATA_PATH) or ".", exist_ok=True)
    # Make sure the file ends with a newline before appending.
    if os.path.exists(DATA_PATH) and os.path.getsize(DATA_PATH) > 0:
        with open(DATA_PATH, "rb") as fh:
            fh.seek(-1, os.SEEK_END)
            needs_nl = fh.read(1) != b"\n"
        if needs_nl:
            with open(DATA_PATH, "a", encoding="utf-8") as fh:
                fh.write("\n")
    with open(DATA_PATH, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(out, ensure_ascii=False, separators=(",", ":")) + "\n")

    write_result(f"Added to `{DATA_PATH}`:\n\n```json\n{json.dumps(out, ensure_ascii=False, indent=2)}\n```")
    return 0


if __name__ == "__main__":
    sys.exit(main())
