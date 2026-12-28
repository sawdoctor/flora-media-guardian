"""Find exact problem UUID links, then verify current Arr ownership. No media reads."""

from pathlib import Path
from collections import defaultdict
import http.client
import os
import subprocess
import time

from .evidence import EvidenceError, arr_entry, exact_item_id, positive_id, episode_members
from .probe import library_link
from .release_risk import movie_dates, episode_dates

LIMIT = 60000
MAX_TARGETS = 350
ERRORS = (OSError, ValueError, TypeError, KeyError, http.client.HTTPException, subprocess.SubprocessError)


def link_index(root, targets, mount="/media/source"):
    root = Path(root)
    if not root.is_dir() or root.resolve() != root:
        raise EvidenceError("Library root unavailable or redirected")
    found = defaultdict(list)
    visited = 0
    pending = [root]
    while pending:
        directory = pending.pop()
        # Do not traverse links, including links to directories on the FUSE mount.
        if directory.is_symlink():
            raise EvidenceError("Library directory changed during scan")
        with os.scandir(directory) as entries:
            for entry in entries:
                visited += 1
                if visited > LIMIT:
                    raise EvidenceError("Library entry scan limit reached")
                path = Path(entry.path)
                if entry.is_symlink():
                    item = exact_item_id(library_link(path, root), mount)
                    if item is not None and (targets is None or item in targets):
                        found[item].append(str(path))
                elif entry.is_dir(follow_symlinks=False):
                    pending.append(path)
    return found, visited


def scan_instance(config, api, targets):
    # Arr reports paths inside its container; the scanner may see the same
    # entries at a different, explicitly verified host root. Persist the
    # Arr path, never mistake a host path for an Arr owner identity.
    root = Path(config["root"])
    host_root = Path(config.get("host_root", config["root"]))
    for base in (root, host_root):
        if not base.is_absolute() or base == Path("/") or ".." in base.parts:
            raise EvidenceError("Invalid ownership root mapping")
    service, instance = config["service"], config["instance"]
    links, visited = link_index(host_root, targets, config.get("mount", "/media/source"))
    result = {"instance": instance, "entries_examined": visited, "status": "complete", "note": None}
    candidates = []
    for uid, paths in links.items():
        for host_path in paths:
            path = str(root / Path(host_path).relative_to(host_root))
            candidates.append({"virtual_id":uid, "path":path, "instance":instance,
                               "status":"link_only", "title":Path(path).name, "file_id":None,
                               "owner_id":None, "episodes":[]})
    if not candidates:
        return result, candidates
    try:
        catalog = {}
        for owner in api.owner_catalog(service):
            owner_id = positive_id(owner["id"])
            owner_path = Path(owner["path"])
            if not owner_path.is_absolute() or ".." in owner_path.parts:
                raise EvidenceError("Invalid Arr owner path")
            if owner_path.is_relative_to(root):
                if owner_path in catalog:
                    raise EvidenceError("Duplicate Arr owner path")
                catalog[owner_path] = (owner_id, owner["title"], owner.get("monitored"),
                                       movie_dates(owner) if service=="radarr" else {},
                                       owner.get("tmdbId") if service=="radarr" else owner.get("tvdbId"))
        cached = {}
        for row in candidates:
            p = Path(row["path"])
            owners = [a for a in p.parents if a in catalog]
            if not owners:
                continue
            if len(owners) != 1:
                result.update(status="partial", note="Ambiguous Arr owner paths")
                continue
            oid, title, monitored, dates, external_id = catalog[owners[0]]
            try:
                if oid not in cached:
                    entries = [arr_entry(service, instance, r) for r in api.owner_files(service, oid)]
                    if any(r["owner_id"] != oid for r in entries):
                        raise EvidenceError("Unexpected Arr owner in file response")
                    cached[oid] = entries
                exact = [e for e in cached[oid] if e["path"] == str(p)]
                if len(exact) != 1:
                    continue
                entry = exact[0]
                detail = arr_entry(service, instance, api.arr_file(service, entry["file_id"]))
                if detail != entry or exact_item_id(library_link(host_root / p.relative_to(root), host_root), config.get("mount", "/media/source")) != row["virtual_id"]:
                    raise EvidenceError("Arr file or symlink changed during lookup")
                if not isinstance(title, str) or not title:
                    raise EvidenceError("Arr title unavailable")
                episodes = []
                if service == "sonarr":
                    records = api.episodes_for_file(entry["file_id"])
                    episodes = episode_members(entry, records)
                    dates = episode_dates(records)
                    flags = [r.get("monitored") for r in records]
                    monitored = True if any(v is True for v in flags) else (False if flags and all(v is False for v in flags) else None)
                row.update(status="matched", title=title, file_id=entry["file_id"], owner_id=oid,
                           episodes=episodes, monitored=monitored if type(monitored) is bool else None,
                           external_catalog_id=external_id if type(external_id) is int and external_id>0 else None, **dates)
            except ERRORS:
                result.update(status="partial", note="One or more Arr file lookups incomplete")
    except ERRORS:
        result.update(status="partial", note="Arr catalog lookup incomplete")
    return result, candidates


def collect_ownership(instances, targets):
    if len(targets) > MAX_TARGETS:
        raise EvidenceError("Ownership target limit reached")
    report = {"mode":"ownership", "observed_at_ms":time.time_ns() // 1000000,
              "targets":sorted(targets), "instances":[], "owners":[]}
    for config, get_api in instances:
        try:
            summary, rows = scan_instance(config, get_api(), targets)
            report["instances"].append(summary)
            report["owners"].extend(rows)
        except ERRORS:
            report["instances"].append({"instance":config["instance"], "entries_examined":None,
                                        "status":"partial", "note":"Library or Arr unavailable"})
    complete = bool(report["instances"]) and all(r["status"] == "complete" for r in report["instances"])
    return report, "complete" if complete else "partial", None if complete else "Some ownership coverage is incomplete"
