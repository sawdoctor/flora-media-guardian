"""Conservative, read-only preservation review; not a download or repair scheduler."""
from .availability import assess
from .release_risk import release_age,trend,rarity_risk

DAY_MS = 86400000
HEALTH_MAX_AGE_MS = 30 * 60 * 1000
OWNERSHIP_MAX_AGE_MS = 75 * 60 * 1000
WINDOW_MS = 14 * DAY_MS
BAD = {"missing", "damaged", "degraded"}
RANK = {"urgent": 0, "high": 1, "review": 2, "hold": 3}


def fresh(timestamp, now, limit):
    return type(timestamp) is int and 0 <= now - timestamp <= limit


def plan(health, degraded, ownership, history, *, now_ms, current_health=True,
         current_degraded=True, current_ownership=True, details=None, availability=None,
         availability_history=None):
    """Rank observed problem UUIDs. Missing evidence never means safe or disposable."""
    rows = {}
    attention = health.get("attention") or {}
    if attention.get("complete"):
        for item in attention.get("files", []):
            rows.setdefault(item["virtual_id"], []).append(("action_needed", item))
    for item in degraded.get("items", []):
        rows.setdefault(item["virtual_id"], []).append(("degraded", item))
    owners = {}
    for owner in ownership.get("owners", []):
        if owner.get("status") == "matched":
            owners.setdefault(owner["virtual_id"], []).append(owner)
    ownership_fresh = current_ownership and fresh(ownership.get("observed_at_ms"), now_ms, OWNERSHIP_MAX_AGE_MS)
    health_fresh = current_health and fresh(health.get("observed_at_ms"), now_ms, HEALTH_MAX_AGE_MS)
    degraded_fresh = current_degraded and fresh(degraded.get("observed_at_ms"), now_ms, HEALTH_MAX_AGE_MS)
    counts = health.get("counts") or {}
    detail_map = {r['virtual_id']:r for r in (details or {}).get('items', [])}
    # A healthy file is eligible for preventive review only with a fresh,
    # explicit per-file state and current known ownership. Never infer health
    # from absence in a problem list.
    for uid,detail in detail_map.items():
        if uid not in rows and detail.get("state")=="healthy" and fresh(detail.get("observed_at_ms"),now_ms,HEALTH_MAX_AGE_MS) and owners.get(uid):
            rows[uid]=[("healthy",{"name":owners[uid][0].get("title") or uid,"bytes":detail.get("bytes")})]
    result = []
    for uid, evidence in rows.items():
        states = {s for s, _ in evidence}
        item = evidence[0][1]
        size = next((r.get("bytes") for _, r in evidence if type(r.get("bytes")) is int and r["bytes"] >= 0), None)
        current_owners = owners.get(uid, [])
        detail = detail_map.get(uid, {})
        detail_fresh = fresh(detail.get('observed_at_ms'),now_ms,HEALTH_MAX_AGE_MS)
        if size is None and detail_fresh:
            size = detail.get('bytes')
        # Count distinct bad check timestamps, not repeated polling or multiple messages
        # on one check. Successor verdicts belong to the replacement, not this source.
        bad_times = {e["at_ms"] for e in history(uid)
                     if e.get("result") in BAD and not e.get("replacement_check")
                     and type(e.get("at_ms")) is int and now_ms - WINDOW_MS <= e["at_ms"] <= now_ms}
        cap = any(s == "action_needed" and r.get("reason") == "replacement_limit" for s,r in evidence)
        reasons = []
        level = "hold"
        if len(states) != 1:
            reasons.append("Saved inventories disagree on current state; refresh both")
        elif not health_fresh or (states == {"degraded"} and (not degraded_fresh or degraded.get("reconciliation") != "agrees"
                           or counts.get("degraded") != len(degraded.get("items", [])))):
            reasons.append("Current health evidence is stale, incomplete or inconsistent")
        elif detail_fresh and detail.get('state') not in states:
            reasons.append('Recent per-file state disagrees with saved inventory; refresh both')
        elif not ownership_fresh:
            reasons.append("Refresh ownership evidence before prioritising")
        elif len(current_owners) != 1 or sum(o["virtual_id"] == uid for o in ownership.get("owners", [])) != 1:
            reasons.append("Ownership missing or ambiguous. Keep the file for review.")
        elif current_owners[0].get("monitored") is not True:
            reasons.append("No confirmed monitoring preference. Check the Arr entry.")
        else:
            if "action_needed" in states:
                level = "urgent"
                reasons.append("Current Arr file needs upstream action")
            elif len(bad_times) >= 2:
                level = "high"
                reasons.append("Current Arr file degraded with repeated recorded failures" if "degraded" in states else "Currently healthy Arr file has repeated recorded failures")
            elif "degraded" in states:
                level = "review"
                reasons.append("Current Arr file reported degraded")
            else:
                level = "review"
                reasons.append("Explicit healthy state; preventive review only")
        if detail_fresh:
            if detail.get('last_check_ms'):
                age = (now_ms - detail['last_check_ms']) // 3600000
                reasons.append(f'Last upstream check: {age} hours ago')
            if not detail.get('history_complete'):
                reasons.append('Per-file check history incomplete')
        if cap:
            reasons.append("Automatic replacement limit reported; not proof of rarity")
        if bad_times:
            reasons.append(f"{len(bad_times)} distinct adverse check times observed in 14 days (bounded history)")
        monitored = [o.get("monitored") for o in current_owners]
        if monitored and all(v is False for v in monitored):
            reasons.append("Arr monitoring disabled for matched owner(s); retention preference unknown")
        elif any(v is True for v in monitored):
            reasons.append("At least one matched owner is monitored")
        rarity, availability_note = assess((availability or {}).get(uid),current_owners,now_ms)
        reasons.append(availability_note)
        age=release_age(current_owners,now_ms)
        movement=trend(availability_history(uid) if availability_history and (availability or {}).get(uid) else [],current_owners,uid,now_ms)
        risk=rarity_risk(age,movement,rarity)
        if age["release_date"]:
            reasons.append(f"Release/episode date {age['release_date']} ({age['age_band']})")
        if movement["trend"]!="unknown":
            reasons.append("Comparable reviewed alternatives: "+" -> ".join(map(str,movement["counts"]))+f" over {movement['span_days']} days ({movement['trend']})")
        if age["age_band"] in ("new","upcoming") and rarity in ("none_observed","limited_observed"):
            reasons.append("New release: low availability alone does not raise priority")
        if level == "review" and (risk or (states!={"healthy"} and age["age_band"] not in ("new","upcoming") and rarity in ("none_observed","limited_observed"))):
            level = "high"
            reasons.append("Scarcity or comparable declining availability raises preservation priority")
        if states=={"healthy"} and level=="review" and not risk:
            continue
        result.append({"virtual_id":uid, "name":item["name"], "states":sorted(states),
                       "owners":current_owners, "priority":level, "reasons":reasons,
                       "bytes":size, "observed_bad_checks":len(bad_times),
                       "rarity":rarity, "release_age":age, "availability_trend":movement, "backup":"not_verified"})
    return sorted(result, key=lambda r:(RANK[r["priority"]], {"none_observed":0,"limited_observed":1,"unknown":2,"alternatives_observed":3}[r["rarity"]], -r["observed_bad_checks"],
                                       r["name"].casefold(), r["virtual_id"]))
