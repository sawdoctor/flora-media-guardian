"""NAS passive cycle shared by manual and least-privilege container runners."""
import json
import os
import time
from contextlib import contextmanager
import fcntl

from .evidence import EvidenceError
from .healthy_sample import LIMIT
from .media_history import historical, review
from .state import DATABASE, check_files, get_checks, get_run, overview, reader, save_run, state_path

INSTANCE = "nas-infinidysk"
SCOPE = {"mode": "passive-cycle", "instance": INSTANCE}
SAMPLE = {"mode": "healthy-sample", "instance": INSTANCE}
REVIEW = {"mode": "longitudinal-review", "instance": INSTANCE}
INTERVAL_NS = 3600 * 10**9


@contextmanager
def lock(directory):
    fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
        else:
            yield True
    finally:
        os.close(fd)


def attempted_next_offset(sample):
    """Advance a structurally valid attempted page, not a claim of coverage."""
    if not isinstance(sample, dict) or sample.get("sampling_basis") != "library-links-v1":
        return None
    offset, total, sampled, next_offset = (
        sample.get(k) for k in ("offset", "total_at_listing", "sampled", "next_offset"))
    if any(type(v) is not int for v in (offset, total, sampled, next_offset)):
        return None
    if not (0 <= offset < total and 0 < sampled <= LIMIT and sampled == min(LIMIT, total - offset)):
        return None
    items = sample.get("items")
    if not isinstance(items, list) or len(items) != sampled:
        return None
    ids = [item.get("virtual_id") if isinstance(item, dict) else None for item in items]
    if any(not isinstance(uid, str) or not uid for uid in ids) or len(set(ids)) != sampled:
        return None
    expected = offset + sampled if offset + sampled < total else 0
    return next_offset if next_offset == expected else None


def cursor(directory, now):
    if not (directory / DATABASE).exists():
        return False, 0
    with reader(directory) as db:
        if overview(db)["dataset"] != "nas":
            raise EvidenceError("Expected NAS dataset")
        scopes = [json.dumps(s, sort_keys=True) for s in (SCOPE, SAMPLE)]
        last = db.execute("SELECT max(started_ns) FROM runs WHERE scope IN (?, ?)", scopes).fetchone()[0]
        if last is not None and now - last < INTERVAL_NS:
            return True, 0
        # The sampling cursor is independent of the last successful report.
        # Partial pages retain their incomplete status and cannot feed review.
        # A failed cycle with no persisted page does not advance the cursor.
        sample_scope = json.dumps(SAMPLE, sort_keys=True)
        for row in db.execute(
                "SELECT id FROM runs WHERE scope=? AND status IN ('complete','partial') "
                "ORDER BY started_ns DESC,id DESC LIMIT 100", (sample_scope,)):
            sample = get_run(db, row["id"])["report"]
            next_offset = attempted_next_offset(sample)
            if next_offset is not None:
                return False, next_offset
    return False, 0


def run_cycle(directory, sample_fn, *, quiet_skip=False):
    path = state_path(directory)
    with lock(path.parent) as locked:
        if not locked:
            if not quiet_skip:
                print("NAS passive pilot skipped: another cycle is running")
            return 0
        check_files(path)
        started = time.time_ns()
        skip, offset = cursor(path.parent, started)
        if skip:
            if not quiet_skip:
                print("NAS passive pilot skipped: one-hour metadata cooldown")
            return 0
        reservation = save_run(path, SCOPE, started, "started", None,
                               "NAS passive cycle; no searches authorized")
        status, note = "failed", "Incomplete NAS passive pilot"
        try:
            sample = sample_fn(offset)
            complete = sample["complete_sample"] is True and sample["sampled"] > 0
            sid = save_run(path, SAMPLE, time.time_ns(), "complete" if complete else "partial", sample)
            print(f"NAS sample {sid}: {sample['sampled']} of {sample['total_at_listing']} linked UUIDs; next offset {sample['next_offset']}")
            if not complete:
                status, note = "partial", f"Sample {sid} incomplete; attempted page recorded; no review"
                return 2
            now = time.time_ns() // 1000000
            with reader(path.parent) as db:
                reports, bounded = historical(db, now, instance=INSTANCE)
                items = review(sample, reports, lambda uid: get_checks(db, uid), now)
            rid = save_run(path, REVIEW, time.time_ns(), "complete", {
                "mode": "longitudinal-review", "sample_run": sid, "observed_at_ms": now,
                "items": items, "history_within_run_bound": bounded,
                "active_search_budget": 0, "searches_submitted": 0, "rarity": "unknown",
            })
            status, note = "complete", f"Sample {sid}; review {rid}; no searches authorized"
            print("Confirmed monitored: " + str(len(items)) +
                  " | unconfirmed ownership: " + str(sum(not i["owner_confirmed"] for i in sample["items"])))
            print("High: " + str(sum(i["priority"] == "high" for i in items)) +
                  " | review: " + str(sum(i["priority"] == "review" for i in items)) +
                  " | defer: " + str(sum(i["priority"] == "defer" for i in items)))
            print("PASS | " + note)
            return 0
        except Exception as exc:
            note = "NAS passive pilot failed (" + type(exc).__name__ + ")"
            print(note)
            return 2
        finally:
            save_run(path, SCOPE, max(time.time_ns(), started + 1), status, None,
                     f"Reservation {reservation}: {note}")
