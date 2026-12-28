"""Observe InfiniDysk's service counts, bounded history and optional needs-action list."""

import http.client
import re
import time
from uuid import UUID

from .evidence import EvidenceError, STATES, check_event

PAGE = 50
MAX_PAGES = 5
CAP = re.compile(r"3 automatic replacements in 14 days; the next automatic one is allowed after "
                 r"[0-9]{4}-[0-9]{2}-[0-9]{2} [0-9]{2}:[0-9]{2} UTC\. Try another replacement allows one more now")
READ_ERRORS = (OSError, ValueError, http.client.HTTPException)


def count(value):
    if type(value) is not int or value < 0:
        raise EvidenceError("Invalid InfiniDysk count")
    return value


def item_id(row):
    if not isinstance(row, dict) or not isinstance(row.get("item_id"), str):
        raise EvidenceError("Invalid InfiniDysk item")
    try:
        return str(UUID(row["item_id"]))
    except ValueError as exc:
        raise EvidenceError("Invalid InfiniDysk item ID") from exc


def summary(rows):
    counts = {}
    for row in rows:
        if not isinstance(row, dict):
            raise EvidenceError("Invalid InfiniDysk health summary")
        name = row.get("state")
        if not isinstance(name, str) or name not in STATES or name in counts:
            raise EvidenceError("Unknown or duplicate health state in summary")
        counts[name] = count(row.get("files"))
    return {name: counts.get(name, 0) for name in sorted(STATES)}


def attention_file(row):
    uuid = item_id(row)
    name, reason = row.get("name"), row.get("reason")
    if not isinstance(name, str) or not name or (reason is not None and not isinstance(reason, str)):
        raise EvidenceError("Invalid needs-action record")
    request = row.get("requested")
    if request is not None:
        if not isinstance(request, dict) or request.get("action") not in ("check", "repair"):
            raise EvidenceError("Invalid operator request in needs-action record")
        at = count(request.get("at"))
        if not 0 < at <= time.time_ns() // 1000000:
            raise EvidenceError("Invalid operator request time")
        request = {"action": request["action"], "at_ms": at}
    return {"virtual_id": uuid, "name": name, "last_request": request,
            "reason": "replacement_limit" if reason and CAP.fullmatch(reason) else
                      ("other_upstream_reason" if reason else "unknown")}


def attention(api, out, expected):
    seen = set()
    offset = 0
    for _ in range(MAX_PAGES):
        page = api.needs_action(offset)
        total, active = count(page.get("total")), count(page.get("in_progress"))
        if offset == 0:
            out.update(total=total, in_progress=active)
        elif (out["total"], out["in_progress"]) != (total, active):
            raise EvidenceError("Needs-action counts changed between pages")
        rows = page.get("files")
        if not isinstance(rows, list) or len(rows) != min(PAGE, max(0, total - offset)):
            raise EvidenceError("Incomplete needs-action page")
        for raw in rows:
            row = attention_file(raw)
            if row["virtual_id"] in seen:
                raise EvidenceError("Needs-action pages overlapped")
            seen.add(row["virtual_id"])
            out["files"].append(row)
        offset += len(rows)
        if offset == total:
            if expected is not None and total != expected:
                raise EvidenceError("Service summary and needs-action list counts differ")
            return
    raise EvidenceError("Needs-action page limit reached")


def collect_health(api, include_attention):
    now = time.time_ns() // 1000000
    result = {"mode": "infinidysk-health", "observed_at_ms": now, "counts": None,
              "recent_checks": [], "history_complete": False, "attention": None}
    notes = []
    result["version"] = None
    try:
        result["version"] = api.server_version()
    except READ_ERRORS:
        notes.append("InfiniDysk version unavailable")
    if include_attention is None:
        include_attention = bool(re.fullmatch(r"v?2\.1\.[0-9]+(?:\+[a-zA-Z0-9.+-]+)?", result["version"] or ""))
    try:
        result["counts"] = summary(api.health_summary())
    except READ_ERRORS as exc:
        notes.append(str(exc) if isinstance(exc, EvidenceError) else "Health summary unavailable")
    try:
        rows = api.recent_health()
        if len(rows) > PAGE:
            raise EvidenceError("Recent health history exceeded the requested window")
        for raw in rows:
            uuid = item_id(raw)
            if type(raw.get("in_library")) is not bool:
                raise EvidenceError("Missing library status in health history")
            event = check_event(raw, time.time_ns() // 1000000)
            result["recent_checks"].append({**event, "virtual_id": uuid, "in_library": raw["in_library"]})
        result["history_complete"] = True  # Complete only for this single recent window.
    except READ_ERRORS as exc:
        notes.append(str(exc) if isinstance(exc, EvidenceError) else "Recent health history unavailable")
    if include_attention and not notes:
        out = {"total": None, "in_progress": None, "files": [], "complete": False}
        result["attention"] = out
        try:
            attention(api, out, result["counts"]["action_needed"] if result["counts"] is not None else None)
            out["complete"] = True
        except READ_ERRORS as exc:
            result["attention"] = None
            why = "request failed"
            notes.append("Needs-action page unavailable or incomplete: " + why)
    return result, ("partial" if notes else "complete"), ("; ".join(notes) or None)


def read_attention_page(api, result):
    """Optional one-page enrichment after a successful NAS core health read."""
    version = re.fullmatch(r"v?(\d+)\.(\d+)\.\d+(?:\+[a-zA-Z0-9.-]+)?", result.get("version") or "")
    if version is None or tuple(map(int, version.groups())) < (2, 4):
        return
    total = result["counts"]["action_needed"]
    if not total:
        return
    if total > PAGE:
        result["attention_status"] = "over_limit"
        return
    try:
        page = api.needs_action(0)
        if not isinstance(page, dict) or count(page.get("total")) != total:
            raise EvidenceError("Needs-action count changed")
        active = count(page.get("in_progress"))
        files = page.get("files")
        if not isinstance(files, list) or len(files) != total:
            raise EvidenceError("Incomplete needs-action page")
        rows = []
        seen = set()
        for raw in files:
            row = attention_file(raw)
            uid, name = row["virtual_id"], row["name"]
            if (uid in seen or raw["item_id"] != uid or not name.strip()
                    or "/" in name or "\\" in name or len(name.encode("utf-8")) > 1024
                    or any(ord(ch) < 32 for ch in name)):
                raise EvidenceError("Invalid needs-action identity")
            seen.add(uid)
            # InfiniDysk 2.4.0 uses zero when the upstream size is unknown.
            size = count(raw.get("size_bytes"))
            if size > 2**64 - 1:
                raise EvidenceError("Invalid size")
            rows.append(dict(row, bytes=size or None))
    except READ_ERRORS + (RecursionError, KeyError, TypeError, OverflowError):
        result["attention_status"] = "unavailable"
        return
    result["attention"] = {"complete": True, "total": total, "in_progress": active, "files": rows}
    result["attention_status"] = "complete"
