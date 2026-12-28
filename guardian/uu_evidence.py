"""Import existing UU reputation observations without search/grab or credentials.

The persisted snapshot and the authenticated inspection response have different
shapes. Never persist raw release objects, download URLs, user agents or error
messages. Scores are used only when supplied by UU itself.
"""
import math
import re
from .evidence import EvidenceError

MAX_BODY=16*1024*1024
MAX_SUBJECTS=10000
COUNTERS=("grabs","successes","failures","streamSuccesses","streamFailures",
          "healthAlive","healthDead","passworded")
WEIGHTINGS={"off","0","low","medium","high"}

def number(value, *, maximum=10**12):
    if type(value) not in (int,float) or not math.isfinite(value) or not 0<=value<=maximum:
        raise EvidenceError("Invalid UU numeric evidence")
    return value

def label(value):
    # Reject URLs, tokens with punctuation and arbitrary control text. Labels
    # are only display names; no lookup or network use.
    return isinstance(value,str) and bool(re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9 ._+()-]{0,79}",value))

def aggregate(raw):
    if not isinstance(raw,dict) or len(raw)>MAX_SUBJECTS:
        raise EvidenceError("Unsupported UU aggregate shape")
    result=[]
    skipped=0
    for name,row in raw.items():
        if not label(name):
            skipped+=1
            continue
        if not isinstance(row,dict):
            raise EvidenceError("Invalid UU aggregate row")
        counts={k:number(row[k]) if k in row and row[k] is not None else None for k in COUNTERS}
        score=None
        if "reputation" in row:
            r=row["reputation"]
            if not isinstance(r,dict):
                raise EvidenceError("Invalid UU score")
            value=r.get("score")
            if type(value) not in (int,float) or not math.isfinite(value) or not -100<=value<=60:
                raise EvidenceError("Invalid UU reputation score")
            score={"score":value,"samples":number(r.get("samples")),
                   "confidence":number(r.get("confidence"),maximum=1)}
        result.append({"name":name,"counts":counts,"reputation":score})
    return sorted(result,key=lambda r:r["name"].casefold()),skipped

def snapshot(raw, now_ms):
    if not isinstance(raw,dict):
        raise EvidenceError("Expected UU reputation JSON object")
    groups,gs=aggregate(raw.get("groups"))
    indexers,ix=aggregate(raw.get("indexers"))
    summary=raw.get("summary")
    if summary is None:
        releases=raw.get("releases")
        if not isinstance(releases,dict) or len(releases)>MAX_SUBJECTS:
            raise EvidenceError("Invalid persisted UU release evidence")
        source="persisted-file"
        recent=list(releases.values())
        total=len(recent)
        pending=sum(1 for r in recent if isinstance(r,dict) and isinstance(r.get("outcome"),dict) and r["outcome"].get("status")=="pending")
        weighting=None
    else:
        if not isinstance(summary,dict):
            raise EvidenceError("Invalid UU summary")
        source="inspection-api"
        total=number(summary.get("releases"))
        pending=number(summary.get("pendingOutcomes"))
        if type(total) is not int or type(pending) is not int or pending>total:
            raise EvidenceError("Invalid UU summary counts")
        weighting=summary.get("weighting")
        weighting=weighting if isinstance(weighting,str) and weighting in WEIGHTINGS else None
        recent=raw.get("recentReleases")
        if not isinstance(recent,list) or len(recent)>50:
            raise EvidenceError("Invalid UU recent window")
    outcomes={k:0 for k in ("success","failed","pending","lost","unknown")}
    health={k:0 for k in ("alive","dead","unknown")}
    for row in recent:
        if not isinstance(row,dict):
            raise EvidenceError("Invalid UU release record")
        outcome=row.get("outcome") or {}
        evidence=row.get("health") or {}
        if not isinstance(outcome,dict) or not isinstance(evidence,dict):
            raise EvidenceError("Invalid UU release evidence")
        status=outcome.get("status")
        verdict=evidence.get("lastResult")
        outcomes[status if isinstance(status,str) and status in outcomes else "unknown"]+=1
        health[verdict if isinstance(verdict,str) and verdict in health else "unknown"]+=1
    return {"mode":"uu-reputation","observed_at_ms":now_ms,"source":source,
            "release_count":total,"pending_outcomes":pending,"weighting":weighting,
            "window_records":len(recent),"window_outcomes":outcomes,"window_health":health,
            "groups":groups,"indexers":indexers,"skipped_labels":gs+ix,
            "current_availability":"unknown","scores_are_historical":True}

