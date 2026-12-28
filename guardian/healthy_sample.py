"""Bounded rotating library-linked metadata sample, never a full-library audit."""
import time
from collections import Counter
from .evidence import EvidenceError
from .availability import single_owner
from .release_risk import release_age
from .ownership import collect_ownership, link_index
from .problem_details import collect_details
from .preservation import BAD,WINDOW_MS

LIMIT=12

def library_page(instances,offset):
    """Rotate over distinct exact library UUIDs, interleaving the three roots."""
    if type(offset) is not int or offset<0:
        raise EvidenceError("Invalid healthy sample offset")
    groups=[]
    names={}
    for config,_ in instances:
        links,_=link_index(config.get("host_root", config["root"]),None,config.get("mount", "/media/source"))
        groups.append(sorted(links))
        for uid,paths in links.items():
            names.setdefault(uid,sorted(paths)[0].rsplit("/",1)[-1])
    ordered=[]
    seen=set()
    for i in range(max(map(len,groups),default=0)):
        for group in groups:
            if i<len(group) and group[i] not in seen:
                uid=group[i]
                seen.add(uid)
                ordered.append(uid)
    total=len(ordered)
    if offset>=total:
        offset=0
    return [{"virtual_id":uid,"name":names[uid]} for uid in ordered[offset:offset+LIMIT]],total,offset

def collect(api,instances,offset):
    instances=list(instances)
    items,total,offset=library_page(instances,offset)
    ids={row["virtual_id"] for row in items}
    ownership,owner_status,_=collect_ownership(instances,ids)
    details,detail_status,_=collect_details(api,ids)
    by_id={row["virtual_id"]:row for row in details["items"]}
    now=time.time_ns()//1000000
    results=[]
    for item in items:
        uid=item["virtual_id"]
        all_owners=[o for o in ownership["owners"] if o["virtual_id"]==uid]
        owners=[o for o in all_owners if o["status"]=="matched"]
        confirmed=(owner_status=="complete" and bool(owners) and len(owners)==len(all_owners)
                   and single_owner(owners) is not None)
        current=by_id.get(uid,{})
        healthy=current.get("state")=="healthy"
        age=release_age(owners,now) if confirmed else release_age([],now)
        failures={e["at_ms"] for e in details["recent_checks"]
                  if e["virtual_id"]==uid and e["result"] in BAD and not e.get("replacement_check")
                  and now-WINDOW_MS<=e["at_ms"]<=now}
        results.append({**item,"bytes":current.get("bytes"),"state":current.get("state","unknown"),"owner_confirmed":confirmed,
                        "monitored":confirmed and all(o.get("monitored") is True for o in owners),
                        "release_age":age,"observed_bad_checks":len(failures),
                        "history_complete":current.get("history_complete") is True,
                        "currently_healthy":healthy,"rarity":"unknown"})
    complete=owner_status=="complete" and detail_status=="complete" and len(by_id)==len(ids)
    eligible=[r for r in results if r["owner_confirmed"] and r["monitored"] and r["currently_healthy"]]
    return {"mode":"healthy-sample","observed_at_ms":now,"sampling_basis":"library-links-v1","offset":offset,"total_at_listing":total,
            "next_offset":(offset+len(items)) if offset+len(items)<total else 0,
            "sample_limit":LIMIT,"sampled":len(items),"items":results,
            "owner_status":owner_status,"detail_status":detail_status,
            "confirmed_wanted_healthy":len(eligible),
            "age_bands":dict(Counter(r["release_age"]["age_band"] for r in eligible)),
            "repeated_failures":sum(r["observed_bad_checks"]>=2 for r in eligible),
            "complete_sample":complete,"full_library_coverage":False,
            "searches_submitted":False,"health_checks_requested":False,
            "ownership":ownership,"details":details,"recent_checks":details["recent_checks"]}
