"""Explicit operator observations of alternatives; never queries an indexer or grabs media."""
from .evidence import EvidenceError, positive_id
from uuid import UUID

MAX_AGE_MS = 7 * 86400000
MAX_RESULTS = 10000

def owner_signature(owner):
    if owner.get("status") != "matched" or not isinstance(owner.get("instance"),str):
        raise EvidenceError("Confirmed Arr ownership required")
    episodes = sorted({positive_id(e["episode_id"]) for e in owner.get("episodes",[])})
    return {"instance":owner["instance"],"owner_id":positive_id(owner.get("owner_id")),
            "file_id":positive_id(owner.get("file_id")),"episode_ids":episodes}

def single_owner(owners):
    try:
        signatures = [owner_signature(o) for o in owners if o.get("status") == "matched"]
    except (ValueError,TypeError,KeyError):
        return None
    if not signatures or any(s != signatures[0] for s in signatures):
        return None
    return signatures[0]

def observation(uid, owners, alternatives, indexers, coverage, now_ms):
    if str(UUID(uid)) != uid:
        raise EvidenceError("Canonical UUID required")
    signature = single_owner(owners)
    if signature is None:
        raise EvidenceError("Exactly one unambiguous Arr owner required")
    if type(alternatives) is not int or not 0 <= alternatives <= MAX_RESULTS:
        raise EvidenceError("Invalid reviewed alternative count")
    if type(indexers) is not int or not 1 <= indexers <= 100:
        raise EvidenceError("Invalid checked indexer count")
    if coverage not in ("complete","partial"):
        raise EvidenceError("Select complete or partial review coverage")
    return {"mode":"availability-review","observed_at_ms":now_ms,"virtual_id":uid,
            "owner":signature,"alternatives":alternatives,"indexers_checked":indexers,
            "coverage":coverage,"method":"operator-reviewed"}

def assess(record, owners, now_ms):
    if not record:
        return "unknown", "Replacement availability not assessed"
    signature = single_owner(owners)
    if signature is None or signature != record.get("owner"):
        return "unknown", "Availability evidence belongs to a different or ambiguous Arr file"
    observed = record.get("observed_at_ms")
    if type(observed) is not int or not 0 <= now_ms-observed <= MAX_AGE_MS:
        return "unknown", "Availability review expired; refresh before relying on it"
    count = record["alternatives"]
    context = f"{count} distinct acceptable alternative(s) reported across {record['indexers_checked']} checked indexer(s)"
    if record["coverage"] != "complete":
        return "unknown", context + "; partial review cannot establish scarcity"
    if count == 0:
        return "none_observed", context + "; none observed, not proof none exist"
    if count <= 2:
        return "limited_observed", context + "; limited observed alternatives"
    return "alternatives_observed", context + "; availability/playability not verified"


def review_history(db,instance,uid):
    """Latest bounded reviews for this exact UUID, including partial coverage."""
    import json
    from .state import run_record
    scope=json.dumps({"mode":"availability-review","instance":instance,"uuid":uid},sort_keys=True)
    rows=db.execute("SELECT id,scope,started_ns,saved_ms,status,note,report FROM runs WHERE scope=? ORDER BY started_ns DESC,id DESC LIMIT 30",(scope,))
    return [run_record(r)["report"] if r["status"]=="complete" else None for r in rows]
