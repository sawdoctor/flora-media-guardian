"""Release age and comparable longitudinal availability evidence."""
from datetime import date,datetime,timezone
import re
from .availability import single_owner,MAX_AGE_MS,MAX_RESULTS

DAY=86400000
NEW_DAYS=30
MATURE_DAYS=90
TREND_DAYS=90
MIN_SPAN_DAYS=7
SCOPE=re.compile(r"[a-zA-Z0-9][a-zA-Z0-9._-]{0,63}")

def date_value(value):
    if not isinstance(value,str):
        return None
    try:
        result=date.fromisoformat(value) if len(value)==10 else datetime.fromisoformat(value.replace("Z","+00:00")).date()
        return result.isoformat() if result.year>=1880 else None
    except (ValueError,OverflowError):
        return None

def movie_dates(movie):
    values=[date_value(movie.get(k)) for k in ("inCinemas","digitalRelease","physicalRelease")]
    known=[v for v in values if v]
    home=[v for v in values[1:] if v]
    return {"release_date":min(known) if known else None,
            "home_release_date":min(home) if home else None,
            "release_date_source":"arr-movie-release-metadata"}

def episode_dates(records):
    dates=[date_value(r.get("airDate")) or date_value(r.get("airDateUtc")) for r in records]
    return {"release_date":max(dates) if dates and all(dates) else None,
            "home_release_date":None,"release_date_source":"arr-episode-air-date"}

def release_age(owners,now_ms):
    unknown={"release_date":None,"age_days":None,"age_band":"unknown"}
    if not owners:
        return unknown
    observed=[(o.get("release_date"),o.get("home_release_date")) for o in owners]
    raw,home=observed[0]
    if any(v!=observed[0] for v in observed) or not date_value(raw):
        return unknown
    today=datetime.fromtimestamp(now_ms/1000,timezone.utc).date()
    age=(today-date.fromisoformat(date_value(raw))).days
    since_home=(today-date.fromisoformat(date_value(home))).days if date_value(home) else None
    if age<0:
        band="upcoming"
    elif age<NEW_DAYS or (since_home is not None and 0<=since_home<NEW_DAYS):
        band="new"
    elif age>=MATURE_DAYS:
        band="mature"
    else:
        band="established"
    return {"release_date":date_value(raw),"age_days":age,"age_band":band}

def trend(records,owners,uid,now_ms):
    """Three separate days of comparable reviews, never raw UU counts."""
    unknown={"trend":"unknown","counts":[],"span_days":None}
    signature=single_owner(owners)
    if signature is None or not records:
        return unknown
    if any(not isinstance(r,dict) or type(r.get("observed_at_ms")) is not int for r in records):
        return unknown
    recent=sorted(records,key=lambda r:r["observed_at_ms"],reverse=True)
    latest=recent[0]
    scope=latest.get("comparison_scope")
    if not isinstance(scope,str) or not SCOPE.fullmatch(scope):
        return unknown
    if not 0<=now_ms-latest["observed_at_ms"]<=MAX_AGE_MS:
        return unknown
    cohort=latest.get("indexers_checked")
    selected=[]
    days=set()
    for r in recent:
        ts=r["observed_at_ms"]
        count=r.get("alternatives")
        if (r.get("virtual_id")!=uid or r.get("owner")!=signature or r.get("comparison_scope")!=scope
                or r.get("method")!="operator-reviewed" or r.get("coverage")!="complete"
                or type(cohort) is not int or not 1<=cohort<=100 or r.get("indexers_checked")!=cohort
                or type(count) is not int or not 0<=count<=MAX_RESULTS or not 0<=now_ms-ts<=TREND_DAYS*DAY):
            break
        day=ts//DAY
        if day in days:
            continue
        days.add(day)
        selected.append((ts,count))
        if len(selected)==3:
            break
    if len(selected)<3:
        return unknown
    selected.reverse()
    span=(selected[-1][0]-selected[0][0])//DAY
    counts=[v for _,v in selected]
    if span<MIN_SPAN_DAYS:
        return unknown
    a,b,c=counts
    if a>b>c and c*2<=a:
        direction="declining"
    elif a<b<c:
        direction="increasing"
    elif a==b==c:
        direction="stable"
    else:
        direction="mixed"
    return {"trend":direction,"counts":counts,"span_days":span}

def rarity_risk(age,trend_result,rarity):
    if age["age_band"]!="mature":
        return False
    return (rarity in ("none_observed","limited_observed")
            or (trend_result["trend"]=="declining" and trend_result["counts"][-1]<=5))
