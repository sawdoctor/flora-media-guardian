"""Bind optional link and PAR2 observations to the exact reviewed inventory."""

from collections import Counter
import hashlib
import http.client
import json

from . import par2_evidence
from .preservation import HEALTH_MAX_AGE_MS, OWNERSHIP_MAX_AGE_MS, fresh

LABELS = ("Radarr HD", "Radarr 4K", "Sonarr")


def identity(health, inventory):
    action = health.get("attention") or {}
    rows = [(r["virtual_id"], "degraded", r["name"], r.get("bytes")) for r in inventory["items"]]
    if action.get("complete"):
        rows.extend((r["virtual_id"], "action", r["name"], r.get("bytes"))
                    for r in action["files"])
    ids = {row[0] for row in rows}
    if len(ids) != len(rows):
        raise ValueError("Duplicate observation")
    data = [health.get("version"), health["counts"]["action_needed"], sorted(rows)]
    return ids, hashlib.sha256(json.dumps(data).encode()).hexdigest()


def attach(report, health, inventory, before, api):
    """Reuse the direct-link scan. Persist only counts per library for this feature."""
    ids, fingerprint = identity(health, inventory)
    if ids != set(before):
        raise ValueError("Link targets changed")
    counts = {}
    for uid, paths in before.items():
        seen = Counter(label for label, _ in paths)
        if set(seen).difference(LABELS):
            raise ValueError("Unknown library")
        counts[uid] = [seen[label] for label in LABELS]
    report.update(link_snapshot=counts, inventory_key=fingerprint)
    if api is None:
        return
    selected = [r for r in inventory["items"] if sum(counts[r["virtual_id"]]) == 1
                and par2_evidence.positive(r.get("bytes"))]
    if not selected:
        return
    if len(selected) > 3:
        report["par2_note"] = "limit"
        return
    if not par2_evidence.supported(health.get("version")):
        report["par2_note"] = "version"
        return
    if health["counts"]["action_needed"] and not (health.get("attention") or {}).get("complete"):
        report["par2_note"] = "incomplete"
        return
    try:
        info = par2_evidence.observe(api, selected, health["version"])
    except (ValueError, KeyError, TypeError, OSError, http.client.HTTPException, RecursionError):
        info = None
    if info is None:
        report["par2_note"] = "unavailable"
    else:
        report["par2_evidence"] = info


def matches(report, health, inventory, now):
    if not health or not inventory:
        return False
    try:
        if (not fresh(health["observed_at_ms"], now, HEALTH_MAX_AGE_MS)
                or not fresh(inventory["observed_at_ms"], now, HEALTH_MAX_AGE_MS)
                or abs(health["observed_at_ms"] - inventory["observed_at_ms"]) > 120000
                or inventory["reconciliation"] != "agrees"
                or len(inventory["items"]) != health["counts"]["degraded"]):
            return False
        ids, fingerprint = identity(health, inventory)
        counts = report["link_snapshot"]
        return (report["inventory_key"] == fingerprint and isinstance(counts, dict)
                and ids == set(counts) == set(report["targets"])
                and all(isinstance(row, list) and len(row) == len(LABELS)
                        and all(type(n) is int and 0 <= n <= 60000 for n in row)
                        for row in counts.values()))
    except (ValueError, KeyError, TypeError):
        return False


def display(report, now):
    if "link_snapshot" not in report:
        return None, None
    links = report["observed_at_ms"], report["link_snapshot"]
    data = report.get("par2_evidence")
    if not isinstance(data, dict) or data.get("version") != 1:
        return links, None
    stamp = data.get("observed_at_ms")
    files = data.get("files")
    if (not fresh(stamp, now, OWNERSHIP_MAX_AGE_MS) or not fresh(links[0], stamp, 300000)
            or not isinstance(files, dict) or not 1 <= len(files) <= 3
            or not isinstance(data.get("bucket"), str)):
        return links, None
    for uid, item in files.items():
        if (sum(links[1].get(uid, ())) != 1 or not isinstance(item, dict)
                or not all(isinstance(item.get(k), str) for k in ("status", "repair", "verification", "enabled"))
                or not isinstance(item.get("details"), list)
                or not all(isinstance(line, str) for line in item["details"])):
            return links, None
    return links, data
