"""Bounded metadata inventory of InfiniDysk /content files and their health states."""

from collections import Counter
from pathlib import PurePosixPath
import time

from .evidence import EvidenceError, STATES
from .health import READ_ERRORS, count, item_id, summary

PAGE_SIZE = 100
MAX_PAGES = 200


def virtual_entry(raw, selection):
    uuid = item_id(raw)
    name, path, state = raw.get("name"), raw.get("path"), raw.get("state")
    if (raw.get("kind") != "file" or not isinstance(name, str) or not name
            or not isinstance(path, str) or not path.startswith("/content/") or ".." in PurePosixPath(path).parts
            or not isinstance(state, str) or state not in STATES):
        raise EvidenceError("Unexpected file entry in InfiniDysk listing")
    if (selection is None and state == "hidden") or (selection is not None and state != selection):
        raise EvidenceError("InfiniDysk returned a file outside the requested state filter")
    size = raw.get("size")
    return {"virtual_id": uuid, "name": name, "state": state, "bytes": count(size) if size is not None else None}


def read_pages(api, selection, max_pages, scan, items, seen):
    offset = 0
    for _ in range(max_pages):
        page = api.virtual_files(selection, PAGE_SIZE, offset)
        total = count(page.get("total"))
        if scan["total"] is None:
            scan["total"] = total
        elif total != scan["total"]:
            raise EvidenceError("File listing total changed between pages")
        rows = page.get("entries")
        if not isinstance(rows, list) or len(rows) != min(PAGE_SIZE, total - offset):
            raise EvidenceError("File listing returned an incomplete page")
        for raw in rows:
            entry = virtual_entry(raw, selection)
            if entry["virtual_id"] in seen:
                raise EvidenceError("File listing repeated a UUID during this observation")
            seen.add(entry["virtual_id"])
            items.append(entry)
            scan["observed"] += 1
        scan["pages"] += 1
        offset += len(rows)
        if offset == total:
            scan["complete"] = True
            return
    raise EvidenceError("File listing reached the configured page limit")


def collect_virtual(api, selected, max_pages):
    if selected != "all" and selected not in STATES:
        raise EvidenceError("Choose an InfiniDysk health state or all")
    if type(max_pages) is not int or not 1 <= max_pages <= MAX_PAGES:
        raise EvidenceError("Choose 1 to 200 pages per listing")
    filters = (None, "hidden") if selected == "all" else (selected,)
    scans = [{"filter": part or "visible", "total": None, "observed": 0, "pages": 0,
              "complete": False, "note": None} for part in filters]
    result = {"mode": "virtual-inventory", "observed_at_ms": time.time_ns() // 1000000,
              "state_filter": selected, "max_pages_per_listing": max_pages, "listings": scans,
              "summary_counts": None, "items": [], "observed_counts": {}, "reconciliation": "unknown"}
    seen = set()
    notes = []
    outcome = "complete"
    try:
        try:
            counts = summary(api.health_summary())
            result["summary_counts"] = counts if selected == "all" else {selected: counts[selected]}
        except READ_ERRORS as exc:
            notes.append(str(exc) if isinstance(exc, EvidenceError) else "Health summary unavailable")
        for selection, scan in zip(filters, scans, strict=True):
            try:
                read_pages(api, selection, max_pages, scan, result["items"], seen)
            except READ_ERRORS as exc:
                scan["note"] = str(exc) if isinstance(exc, EvidenceError) else "File listing unavailable"
                notes.append(f"{scan['filter']}: {scan['note']}")
    except KeyboardInterrupt:
        notes.append("Virtual inventory interrupted")
        outcome = "interrupted"
    observed = Counter(row["state"] for row in result["items"])
    result["observed_counts"] = dict(observed)
    if result["summary_counts"] is not None and all(scan["complete"] for scan in scans):
        agrees = all(observed[state] == n for state, n in result["summary_counts"].items())
        result["reconciliation"] = "agrees" if agrees else "differs"
        if not agrees:
            notes.append("Listed state counts differ from the separately read health summary")
    if notes and outcome == "complete":
        outcome = "partial"
    return result, outcome, "; ".join(notes) or None
