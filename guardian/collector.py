"""One serial polling loop. All upstream clients implement metadata GETs only."""
import json
import time
from pathlib import Path
from . import state, protection
from .evidence import EvidenceError
from .health import collect_health, read_attention_page
from .healthy_sample import collect
from .nas_passive_cycle import INSTANCE, run_cycle
from .nas_uu import refresh as refresh_uu, SCOPE as UU_SCOPE
from .ownership import collect_ownership, link_index
from .virtual_inventory import collect_virtual

HEALTH = dict(instance=INSTANCE, mode="health", attention="auto")
DEGRADED = dict(instance=INSTANCE, mode="virtual-inventory", state="degraded")
OWNERS = dict(instance=INSTANCE, mode="ownership")
HOUR = 3600 * 10**9


def due(directory, scope, delay):
    if not state.state_path(directory).exists():
        return True
    with state.reader(directory) as db:
        stamp = db.execute("SELECT max(started_ns) FROM runs WHERE scope=?",
                           (json.dumps(scope, sort_keys=True),)).fetchone()[0]
    return stamp is None or time.time_ns() - stamp >= delay


def read_health(api):
    result, status, note = collect_health(api, None)
    if status == "complete":
        read_attention_page(api, result)
    return result, status, note


def link_map(libraries, targets):
    found = {uid: [] for uid in targets}
    for cfg, _ in libraries:
        links, _ = link_index(Path(cfg["host_root"]), None, cfg["mount"])
        if not links:
            raise EvidenceError("No compatible links in configured library")
        for uid in targets.intersection(links):
            found[uid].extend((cfg["instance"], name) for name in sorted(links[uid]))
    return found


def ownership(libraries, health, inventory, *, par2_api=None):
    """Match exact direct links only. Exclude ambiguous IDs before any Arr read."""
    action = health.get("attention") or {}
    if (inventory["reconciliation"] != "agrees"
            or len(inventory["items"]) != health["counts"]["degraded"]
            or abs(health["observed_at_ms"] - inventory["observed_at_ms"]) > 120000):
        raise EvidenceError("Inventories disagree")
    flagged = action.get("files", []) if action.get("complete") else []
    rows = flagged + inventory["items"]
    targets = {row["virtual_id"] for row in rows}
    if len(targets) != len(rows) or len(targets) > 250:
        raise EvidenceError("Overlapping or excessive targets")
    before = link_map(libraries, targets)
    unique = {uid for uid, paths in before.items() if len(paths) == 1}
    if len(unique) > 30:
        raise EvidenceError("Ownership budget exceeded")
    report, status, note = collect_ownership(libraries, unique)
    if status == "complete":
        protection.attach(report, health, inventory, before, par2_api)
    if before != link_map(libraries, targets):
        raise EvidenceError("Library changed during observation")
    report["targets"] = sorted(targets)
    report["ambiguous"] = sorted(uid for uid, paths in before.items() if len(paths) > 1)
    report["unlinked"] = sorted(uid for uid, paths in before.items() if not paths)
    return report, status, note


def attempt(path, scope, operation):
    started = time.time_ns()
    try:
        report, status, note = operation()
    except Exception as exc:
        report, status, note = None, "failed", "Metadata unavailable (" + type(exc).__name__ + ")"
    state.save_run(path, scope, started, status, report, note)
    print(scope["mode"], status, flush=True)
    return report if status == "complete" else None


def poll(directory, api, libraries=(), sample=False, uu=None, *, par2=False):
    path = state.state_path(directory)
    health = attempt(path, HEALTH, lambda: read_health(api))
    inventory = attempt(path, DEGRADED, lambda: collect_virtual(api, "degraded", 2))
    if libraries and health and inventory:
        budget = [96]
        for _, factory in libraries:
            factory().begin_window(budget)
        if due(directory, OWNERS, HOUR):
            state.save_run(path, OWNERS, time.time_ns(), "started", None)
            attempt(path, OWNERS, lambda: ownership(
                libraries, health, inventory, par2_api=api if par2 else None))
        if sample:
            run_cycle(directory, lambda offset: collect(api, libraries, offset), quiet_skip=True)
    if uu and due(directory, UU_SCOPE, 6 * HOUR):
        refresh_uu(uu, path)
