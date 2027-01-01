"""Present saved review evidence without granting permission for any operation."""
from .preferences import classify, LABELS as PERSONAL
from .availability import single_owner
from .nas_passive_cycle import attempted_next_offset
from .preservation import fresh, HEALTH_MAX_AGE_MS
from .state import get_run
from .web import h, utc, run_link, table


def owner_label(row):
    episodes = ", ".join(f"S{e['season_number']:02d}E{e['episode_number']:02d}" for e in row["episodes"])
    return row["title"] + (" · " + episodes if episodes else "")


def matches(row, query, owners=()):
    text = row["name"] + " " + row["virtual_id"] + " " + " ".join(owner_label(o) + " " + o["instance"] for o in owners)
    return not query or query.casefold() in text.casefold()


def identity(row, owners=()):
    uid = h(row["virtual_id"])
    names = list(dict.fromkeys(owner_label(o) for o in owners if o["status"] == "matched"))
    label = " / ".join(names) if names else row["name"]
    return '<strong>' + h(label) + '</strong><details class="file-detail"><summary>File details</summary><small>' + h(row["name"]) + '</small><small><code>' + uid + '</code></small></details><small><a href="/checks/' + uid + '">Check history</a></small>'


def size_text(n):
    if n is None:
        return "Unknown"
    return f"{n / 1_000_000_000:.2f} GB" if n >= 1_000_000_000 else f"{n / 1_000_000:.1f} MB"


LEVELS = {"urgent": "Urgent review", "high": "High review",
          "review": "Review", "hold": "Evidence needed"}
FILTERS = (("focus", "My review"), ("all", "All files"), *PERSONAL.items(), ("par2", "PAR2 checks"), ("linked", "Library links"), ("unlinked", "No direct link"),
           ("action", "Needs action"), ("repeated", "Repeat failures"),
           ("first", "Urgent or high"), ("few", "0–2 alternatives"),
           ("unknown", "Alternatives unknown"), ("held", "Evidence needed"))


def groups(row):
    # A prior count must not suggest scarcity while the underlying file is on hold.
    tags = set()
    if "action_needed" in row["states"]:
        tags.add("action")
    if row["observed_bad_checks"] >= 2:
        tags.add("repeated")
    if row["priority"] == "hold":
        return tags | {"held", "unknown"}
    if row["priority"] in ("urgent", "high"):
        tags.add("first")
    if row["rarity"] == "unknown":
        tags.add("unknown")
    elif row["rarity"] in ("none_observed", "limited_observed"):
        tags.add("few")
    return tags


def copy_status(row, record):
    if not record:
        return "No current copy check", "Verify the file before use"
    report = record["report"]
    owner = single_owner(row["owners"])
    if owner is None or report.get("owner") != owner:
        return "Unconfirmed copy", "Check the Arr file identity"
    if report.get("checksum_matches") is False:
        return "Checksum mismatch", "Do not use this copy"
    if report.get("checksum_matches") is not True:
        return "Unconfirmed copy", "No usable checksum result"
    return "Checksum only", "Playback and identity unverified"


def next_step(row, tags):
    if row.get("unresolved"):
        return "No confirmed match in the scanned libraries. Check the links before taking action."
    if "held" in tags:
        if not row["owners"] and len(row["states"]) == 1:
            return "Confirm the current file in Sonarr or Radarr and refresh health before prioritising."
        return row["reasons"][0]
    if "few" in tags:
        return "Review for preservation. Confirm a playable copy before replacing anything."
    if "action_needed" in row["states"]:
        return "Inspect the InfiniDysk request and confirm the current file in Arr."
    if row["observed_bad_checks"] >= 2:
        return "Compare the repeated failures in check history."
    if "unknown" in tags:
        return "Review replacement evidence before judging rarity."
    return "Check whether the saved alternatives are still usable."


def par2_card(info):
    if not info:
        return ""
    details = "".join("<li>" + h(line) + "</li>" for line in info["details"])
    return ('<div class="par2-status"><span>PAR2</span><strong>' + h(info["status"]) + '</strong>'
            '<small>NZB repair · ' + h(info["repair"]) + '</small>'
            '<details><summary>PAR2 details</summary>'
            '<small>Repair enabled · ' + h(info["enabled"]) + '</small>'
            '<small>File verification · ' + h(info["verification"]) + '</small>'
            + ("<ul>" + details + "</ul>" if details else "")
            + '<small>Job history cannot confirm current playback or recovery.</small></details></div>')


def review_card(row, tags, availability, record, counts=None, info=None):
    level = row["priority"]
    state = " / ".join(s.replace("_", " ") for s in row["states"])
    libraries = list(dict.fromkeys(o["instance"] for o in row["owners"]))
    source = " · ".join(libraries + [state.capitalize(), size_text(row["bytes"])])
    alternatives, detail = "Unknown", "No current review"
    if "held" in tags:
        detail = "Evidence on hold"
    elif "unknown" not in tags:
        count = availability["alternatives"]
        alternatives = f"{count} observed"
        detail = f'Indexers checked · {availability["indexers_checked"]} · {utc(availability["observed_at_ms"])}'
    elif availability:
        detail = "Review incomplete, expired or for a different file"
    copy, note = copy_status(row, record)
    step = next_step(row, tags)
    badge = ""
    if counts is not None:
        roots = [label for label, count in zip(("Radarr HD", "Radarr 4K", "Sonarr"), counts) if count]
        total = sum(counts)
        if total:
            label = ("Direct link" if total == 1 else f"{total} direct links") + " · " + ", ".join(roots)
            badge = '<small class="library-yes">' + h(label) + '</small>'
        else:
            badge = '<small class="library-none">No direct link observed</small>'
        if "held" in tags and not row["owners"] and len(row["states"]) == 1:
            if total == 0:
                step = "Check import history and other library paths. Keep this file under review."
            elif total == 1:
                step = "Confirm which file Sonarr or Radarr currently lists before prioritising this link."
            else:
                step = "Check each library link and confirm which Arr records use this file."
    if copy == "Checksum mismatch":
        step = "Set the mismatched copy aside for investigation. " + step
    for key, label in PERSONAL.items():
        if key in tags:
            badge += '<small>' + label + (' · filename clue' if "clue" in tags else ' · personal rule') + '</small>'
    checks = row["observed_bad_checks"]
    why = "".join("<li>" + h(reason) + "</li>" for reason in row["reasons"])
    if record:
        why += '<li>' + run_link(record["id"], "Physical check") + " · " + utc(record["report"]["observed_at_ms"]) + "</li>"
    return (
        f'<article class="candidate {level} {" ".join(sorted(tags))}">'
        f'<div><span class="rank">{LEVELS[level]}</span>{identity(row, row["owners"])}'
        f'<small>{h(source)}</small>{badge}</div>'
        f'<div><span>Alternatives</span><strong>{h(alternatives)}</strong><small>{h(detail)}</small></div>'
        f'<div><span>Local protection</span><strong>{h(copy)}</strong><small>{h(note)}</small>{par2_card(info)}</div>'
        f'<div><span>Next step</span>{h(step)}'
        f'<details><summary>Evidence · {checks} adverse checks in 14 days</summary>'
        f'<ul>{why}</ul></details></div></article>')


def review_panel(queue, query, availability, copies, prun, *, links=None, par2=None, preferences=()):
    found = [(r, groups(r)) for r in queue if matches(r, query, r["owners"])]
    panel = ('<section class="panel review-panel" id="review-queue">'
             '<div class="section-title"><h2>Preservation review queue</h2>'
             '<span class="eyebrow">Read only</span></div>'
             '<p>Check these files first. Guardian does not search for replacements. '
             'An unknown alternative count says nothing about rarity.</p>')
    if preferences is None:
        panel += '<p class="notice">Review preferences unavailable. Showing all matching files.</p>'
    focused = False
    if preferences:
        for row, tags in found:
            label = classify(row, preferences)
            if label:
                tags.add(label.split("-")[0])
                if label.endswith("-clue"):
                    tags.add("clue")
            if not tags.intersection({"test", "naming"}):
                tags.add("focus")
        found.sort(key=lambda pair: "pin" not in pair[1])
        focused = any("focus" not in tags for _, tags in found)
        if focused:
            panel += ('<p class="source">My review leaves out test and naming entries. '
                      'All files includes every match. Personal rules leave health and holds unchanged.</p>')
    observations = links[1] if links else {}
    checks = {}
    if par2 and links:
        for row, tags in found:
            uid = row["virtual_id"]
            if (uid in par2["files"] and sum(observations.get(uid, ())) == 1
                    and set(row["states"]) == {"degraded"}):
                checks[uid] = par2["files"][uid]
                tags.add("par2")
        if checks:
            panel += ('<div class="par2-note"><strong>PAR2 status · ' + utc(par2["observed_at_ms"]) + '</strong>'
                      '<small>' + h(par2["bucket"]) + '</small>'
                      '<small>An NZB repair can cover several files. Missing coverage leaves repairability unknown. '
                      'PAR2 records do not confirm a playable backup.</small></div>')
    if links and found:
        for row, tags in found:
            counts = observations.get(row["virtual_id"])
            if counts is not None:
                tags.add("linked" if sum(counts) else "unlinked")
        panel += ('<p class="link-note">Direct library links checked ' + utc(links[0])
                  + ' in the configured libraries. A link does not confirm Arr ownership. '
                  'Files without a direct link may still be in use.</p>')
    if found:
        panel += '<fieldset class="choices"><legend>Filter the review queue</legend>'
        for key, label in FILTERS:
            if key == "focus" and not focused:
                continue
            n = sum(key == "all" or key in tags for _, tags in found)
            if not n and key != "focus":
                continue
            default = "focus" if focused and not query and any("focus" in t for _, t in found) else "all"
            checked = ' checked' if key == default else ''
            panel += (f'<input type="radio" name="view" id="view-{key}"{checked}>'
                      f'<label for="view-{key}">{label} <b>{n}</b></label>')
        for row, tags in found:
            uid = row["virtual_id"]
            panel += review_card(row, tags, availability.get(uid), copies.get(uid), observations.get(uid), checks.get(uid))
        panel += "</fieldset>"
    else:
        panel += '<p>No matching observed preservation candidates. This is not a full-library backup audit.</p>'
    eligible = [r for r, tags in found if not tags.intersection({"held", "test", "naming"})]
    if eligible:
        known = sum(r["bytes"] for r in eligible if r["bytes"] is not None)
        unknown = sum(r["bytes"] is None for r in eligible)
        panel += (f'<p class="source">Review matches outside holds, test and naming groups · {size_text(known)} known source size'
                  f' · {unknown} unknown sizes. Not a physical storage estimate.</p>')
    if prun:
        observed = utc((prun["report"] or {}).get("observed_at_ms"))
        panel += '<p class="source">Per-file evidence · ' + observed + ' · ' + run_link(prun["id"], prun["status"]) + '</p>'
    qualifier = '' if checks else 'PAR2 coverage unknown · '
    return panel + ('<p class="source">' + qualifier + 'Postie is not connected to this monitor. '
                    'No searches, copies, posting or repairs run from this page.</p></section>')


def valid_member(owner):
    if not (isinstance(owner, dict) and isinstance(owner.get("virtual_id"), str)
            and isinstance(owner.get("title"), str) and owner["title"]
            and isinstance(owner.get("instance"), str) and isinstance(owner.get("episodes"), list)):
        return False
    return all(isinstance(ep, dict) and type(ep.get("season_number")) is int
               and type(ep.get("episode_number")) is int for ep in owner["episodes"])


def sample_panel(db, latest, query, now):
    """Show the last rotating page separately. Never promote it to full ownership."""
    cycle, sample, review = (latest[k] for k in ("passive-cycle", "healthy-sample", "longitudinal-review"))
    start = '<section class="panel" id="sample"><h2>Latest library sample</h2>'
    unavailable = start + '<p>No complete matching review for the latest sample cycle.</p></section>'
    if cycle and cycle["status"] == "failed":
        saved = ""
        if review and review["status"] == "complete":
            saved = " Last completed review saved " + utc(review["saved_ms"]) + "."
        return (start + '<p class="notice">The latest passive cycle failed. '
                'No current review is available.' + saved + '</p></section>')
    if not all(r and r["status"] == "complete" for r in (cycle, sample, review)):
        return unavailable
    page = get_run(db, sample["id"])["report"] or {}
    report = get_run(db, review["id"])["report"] or {}
    if not (isinstance(page, dict) and isinstance(report, dict)
            and page.get("mode") == "healthy-sample" and report.get("mode") == "longitudinal-review"
            and sample["id"] < review["id"] < cycle["id"]
            and page.get("complete_sample") is True and attempted_next_offset(page) is not None
            and report.get("sample_run") == sample["id"] and isinstance(report.get("items"), list)
            and type(page.get("observed_at_ms")) is int and 0 < page["observed_at_ms"] <= now):
        return unavailable
    stamp = page["observed_at_ms"]
    start += (f'<p>{page["sampled"]} of {page["total_at_listing"]:,} linked files sampled · {utc(stamp)}'
              ' · ' + run_link(sample["id"], "Sample") + ' · ' + run_link(review["id"], "History") + '</p>')
    if not fresh(stamp, now, HEALTH_MAX_AGE_MS):
        start += '<p class="notice">Historical sample only. Refresh file health before acting.</p>'
    start += ('<p>Monitored titles at sampling time. Adverse checks include matched earlier versions '
              'and may be incomplete. Release age alone cannot establish rarity.</p>')
    by_id = {i["virtual_id"]: i for i in page["items"]}
    if not isinstance(page.get("ownership"), dict) or not isinstance(page["ownership"].get("owners"), list):
        return unavailable
    if not all(valid_member(owner) for owner in page["ownership"]["owners"]):
        return unavailable
    rows = []
    seen = set()
    for item in report["items"]:
        if not isinstance(item, dict) or not isinstance(item.get("virtual_id"), str):
            return unavailable
        uid = item["virtual_id"]
        saved = by_id.get(uid)
        if (uid in seen or not saved or saved.get("monitored") is not True
                or saved.get("owner_confirmed") is not True or not isinstance(saved.get("name"), str)
                or ("state" in saved and saved["state"] != item.get("state"))):
            return unavailable
        seen.add(uid)
        owners = [o for o in page["ownership"]["owners"] if o["virtual_id"] == uid]
        if (single_owner(owners) is None or any(o.get("status") != "matched" for o in owners)
                or not matches(saved, query, owners)):
            continue
        history = item.get("health_history")
        if not (isinstance(history, dict) and type(history.get("adverse_checks")) is int
                and history["adverse_checks"] >= 0 and type(history.get("revisions_examined")) is int
                and history["revisions_examined"] > 0
                and isinstance(item.get("state"), str) and "age_band" in item):
            return unavailable
        rows.append((identity(saved, owners), h(owners[0]["instance"]),
                     h(item["state"].replace("_", " ")), h(item["age_band"]),
                     h(history["adverse_checks"]), h(history["revisions_examined"])))
    if not rows:
        return start + '<p>No matching monitored titles in this sample.</p></section>'
    return start + table(("File", "Library", "State then", "Release age", "Adverse checks", "Versions"),
                         rows, "files") + '</section>'
