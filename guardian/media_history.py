"""Conservative cross-revision health history and passive review prioritisation.

No network calls. Catalogue IDs alone never establish a cross-revision match.
"""
from collections import defaultdict
import json
from uuid import UUID
from .availability import single_owner
from .media_identity import media_key
from .evidence import EvidenceError
from .preservation import BAD,WINDOW_MS,HEALTH_MAX_AGE_MS,fresh
from .state import run_record,get_checks

MAX_RUNS=256
MAX_REVISIONS=32

def anchored(owners):
    if not owners or any(o.get("status")!="matched" for o in owners):
        return None
    signature=single_owner(owners)
    if signature is None:
        return None
    ids={o.get("external_catalog_id") for o in owners if type(o.get("external_catalog_id")) is int and o["external_catalog_id"]>0}
    if len(ids)!=1 or any(o.get("external_catalog_id") not in ids for o in owners):
        return None
    try:
        local=media_key(signature)
    except EvidenceError:
        return None
    episodes=tuple(sorted((e["season_number"],e["episode_number"]) for e in owners[0].get("episodes",[])))
    if any(tuple(sorted((e["season_number"],e["episode_number"]) for e in o.get("episodes",[])))!=episodes for o in owners):
        return None
    return (local,next(iter(ids)),episodes)

def groups(ownership):
    result=defaultdict(list)
    for o in ownership.get("owners",[]):
        result[o["virtual_id"]].append(o)
    return result

def historical(db,now,*,instance="nas-infinidysk"):
    datasets={"nas-infinidysk":"nas"}
    if instance not in datasets or db.execute("SELECT name FROM dataset").fetchone()[0]!=datasets[instance]:
        raise EvidenceError("Historical review requires matching host dataset")
    scopes=[json.dumps({"mode":mode,"instance":instance},sort_keys=True)
            for mode in ("ownership","healthy-sample")]
    # id is the INTEGER PRIMARY KEY. Walk the table backwards in id order.
    # A scope-index scan would sort full JSON reports into a temporary B-tree
    # that can spill to disk on a read-only container root.
    rows = db.execute(
        "SELECT id,scope,started_ns,saved_ms,status,note,report FROM runs NOT INDEXED "
        "WHERE scope IN (?,?) AND saved_ms>=? ORDER BY id DESC LIMIT ?",
        (*scopes, now-WINDOW_MS, MAX_RUNS+1))
    reports=[]
    for index, row in enumerate(rows):
        # Count incomplete runs too. The extra row only signals truncation.
        if index == MAX_RUNS:
            return reports, False
        if row["status"]!="complete":
            continue
        r=run_record(row)
        report=r["report"] or {}
        own=report if r["scope"]["mode"]=="ownership" else report.get("ownership",{})
        ts=own.get("observed_at_ms")
        if fresh(ts,now,WINDOW_MS):
            reports.append(own)
    return reports, True

def history_for(uid,owners,reports,checks,now):
    target=anchored(owners)
    # The current UUID is usable independently of historical identity anchors.
    revisions={uid:now}
    matches=defaultdict(set)
    last={}
    for report in reports:
        for old,rows in groups(report).items():
            try:
                if str(UUID(old))!=old:
                    continue
            except (TypeError,ValueError,AttributeError):
                continue
            key=anchored(rows)
            # Missing/ambiguous anchors are not a match and cannot override
            # explicit contradictory anchored ownership for a UUID.
            if key is not None:
                matches[old].add(key)
                last[(old,key)]=max(last.get((old,key),0),report["observed_at_ms"])
    if target is not None:
        for old,keys in matches.items():
            if old!=uid and keys=={target}:
                revisions[old]=last[(old,target)]
    truncated=len(revisions)>MAX_REVISIONS
    chosen=[uid]+sorted((x for x in revisions if x!=uid),key=lambda x:(-revisions[x],x))[:MAX_REVISIONS-1]
    events=set()
    bad_revisions=set()
    for old in chosen:
        for e in checks(old):
            ts=e.get("at_ms")
            if (e.get("result") in BAD and not e.get("replacement_check")
                    and type(ts) is int and now-WINDOW_MS<=ts<=revisions[old]):
                events.add((old,ts))
                bad_revisions.add(old)
    return {"anchored_identity":target is not None,"revisions_examined":len(chosen),
            "adverse_checks":len(events),"affected_revisions":len(bad_revisions),
            "revision_bound_hit":truncated,"history_is_lower_bound":True}

def review(sample,reports,checks,now):
    if (sample.get("complete_sample") is not True or sample.get("sampling_basis")!="library-links-v1"
            or not fresh(sample.get("observed_at_ms"),now,HEALTH_MAX_AGE_MS)):
        raise EvidenceError("Refresh a complete library-first sample")
    owners=groups(sample["ownership"])
    rows=[]
    for item in sample["items"]:
        if not item["owner_confirmed"] or not item["monitored"]:
            continue
        uid=item["virtual_id"]
        risk=history_for(uid,owners.get(uid,[]),reports,checks,now)
        age=item["release_age"]["age_band"]
        state=item["state"]
        priority=("high" if risk["adverse_checks"]>=2 or state=="action_needed" else
                  "review" if state=="degraded" or age=="mature" else "defer")
        rows.append({"virtual_id":uid,"name":item["name"],"state":state,"age_band":age,
                     "priority":priority,"health_history":risk,"rarity":"unknown",
                     "search_authorized":False})
    order={"high":0,"review":1,"defer":2}
    return sorted(rows,key=lambda x:(order[x["priority"]],-x["health_history"]["adverse_checks"],x["name"]))
