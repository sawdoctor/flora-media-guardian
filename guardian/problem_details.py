"""Bounded GET-only per-UUID health detail enrichment for preservation review."""
import http.client
import time
from uuid import UUID
from .evidence import EvidenceError, STATES, check_event

MAX_TARGETS = 40
MAX_CHECKS = 100


def collect_details(api, targets):
    report = {"mode":"problem-details","observed_at_ms":time.time_ns()//1000000,
              "requested":len(targets),"items":[],"recent_checks":[]}
    errors = 0
    for uid in sorted(targets)[:MAX_TARGETS]:
        try:
            if str(UUID(uid)) != uid:
                raise EvidenceError("Invalid target UUID")
            raw = api.virtual_file(uid)
            entry = raw.get("entry")
            if not isinstance(entry,dict) or entry.get("item_id") != uid or entry.get("kind") != "file" or entry.get("state") not in STATES:
                raise EvidenceError("Unexpected virtual file identity")
            now = time.time_ns()//1000000
            size = entry.get("size")
            last = entry.get("last_check")
            row = {"virtual_id":uid,"state":entry["state"],"bytes":size if type(size) is int and size >= 0 else None,
                   "last_check_ms":last if type(last) is int and 0 < last <= now else None,"observed_at_ms":now,
                   "history_complete":False}
            report["items"].append(row)
            checks = raw.get("checks")
            if not isinstance(checks,list):
                errors += 1
                continue
            valid = True
            for check in checks[:MAX_CHECKS]:
                try:
                    if not isinstance(check,dict) or check.get("item_id") != uid:
                        raise EvidenceError("Check identity mismatch")
                    report["recent_checks"].append(dict(check_event(check,now),virtual_id=uid))
                except (ValueError,TypeError):
                    valid = False
            row["history_complete"] = valid and len(checks) <= MAX_CHECKS
            if not row["history_complete"]:
                errors += 1
        except (OSError,ValueError,TypeError,KeyError,http.client.HTTPException):
            errors += 1
    complete = not errors and len(targets) <= MAX_TARGETS
    return report, "complete" if complete else "partial", None if complete else "One or more detail reads incomplete or scan limit reached"
