"""Unified, read-only dashboard over independently timestamped saved observations."""

import time
from . import state, protection, __version__
from .preservation import plan, fresh, HEALTH_MAX_AGE_MS
from .review_panel import identity, matches, owner_label, size_text, review_panel, sample_panel
from .web import h, utc, page, run_link, table, state_text, verdict


def latest_scope(db, scopes, mode, selection=None, *, instance="nas-infinidysk"):
    candidates = [s for s in scopes if s["scope"]["mode"] == mode and
                  s["scope"].get("instance") == instance and
                  (selection is None or s["scope"].get("state") == selection)]
    if not candidates:
        return None, None
    latest = candidates[0]
    saved = state.get_run(db, latest["last_complete_id"]) if latest["last_complete_id"] else None
    return latest, saved


def provenance(latest, saved):
    if latest is None:
        return '<p class="notice">Not collected yet.</p>'
    if saved is None:
        return '<p class="notice">No complete observation. Latest attempt: ' + run_link(latest["id"], latest["status"]) + '.</p>'
    report = saved["report"]
    text = '<p class="source">Observed ' + utc(report["observed_at_ms"]) + ' · ' + run_link(saved["id"], "Full report") + '</p>'
    if latest["id"] != saved["id"]:
        text += '<p class="notice">Latest attempt ' + run_link(latest["id"], latest["status"]) + '; showing last complete report, not current live status.</p>'
    return text


def ownership_report(report):
    return table(("Library","Coverage","Entries examined","Note"), [
        (h(r["instance"]), h(r["status"]), h(r["entries_examined"] if r["entries_examined"] is not None else "Unknown"), h(r["note"] or "—")) for r in report["instances"]]) + table(
        ("Virtual UUID","Library","Title","Mapping"), [(h(r["virtual_id"]),h(r["instance"]),h(owner_label(r)),h(r["status"])) for r in report["owners"]])


def owner_text(rows, scanned, covered):
    if not rows:
        return "No matching library link observed" if scanned and covered else "Not yet mapped"
    return "<br>".join(h(o["instance"]) + (" · confirmed" if o["status"] == "matched" else " · link only") for o in rows)


def triage(rows):
    if any(o["status"] == "matched" for o in rows):
        return "Review for preservation"
    return "Verify ownership first"


def dashboard(db, query="", *, copies=(), preferences=()):
    overview = state.overview(db)
    scopes = overview["scopes"]
    demo = overview["dataset"] == "demo"
    instance = "demo" if demo else "nas-infinidysk"
    hl, hs = latest_scope(db, scopes, "health", instance=instance)
    dl, ds = latest_scope(db, scopes, "virtual-inventory", "degraded", instance=instance)
    ol, _ = latest_scope(db, scopes, "ownership", instance=instance)
    now = time.time_ns() // 1000000
    if hl and hl["status"] != "complete":
        hs = None
    if dl and dl["status"] != "complete":
        ds = None
    ocurrent = state.get_run(db, ol["id"]) if ol else None
    oreport = (ocurrent["report"] if ocurrent else None) or {}
    if (not ocurrent or ocurrent["status"] != "complete" or
            not fresh(oreport.get("observed_at_ms"), now, 75 * 60 * 1000)):
        oreport = {}
    if "link_snapshot" in oreport and not protection.matches(
            oreport, hs and hs["report"], ds and ds["report"], now):
        oreport = {}
    owner_map = {}
    for owner in oreport.get("owners", []):
        owner_map.setdefault(owner["virtual_id"], []).append(owner)
    def owners(row):
        return owner_map.get(row["virtual_id"], [])
    def coverage(row):
        uid = row["virtual_id"]
        if uid in oreport.get("ambiguous", []):
            return "Multiple direct links · check ownership"
        if not owners(row) and uid in oreport.get("link_snapshot", {}) and any(oreport["link_snapshot"][uid]):
            return "Direct link · ownership unconfirmed"
        return owner_text(owners(row), uid in oreport.get("targets", []),
                          ocurrent is not None and ocurrent["status"] == "complete")
    ul, us = latest_scope(db, scopes, "uu-reputation", instance=instance)
    health = hs["report"] if hs else {}
    degraded = ds["report"] if ds else {}
    counts = health.get("counts") or {}
    attention = health.get("attention")
    label = "Demo · fictional data" if demo else "Read-only metadata monitor"
    sections = '<p class="eyebrow">' + h(label + " · v" + __version__) + '</p><p>Saved observations cannot verify playback. Guardian leaves media and Arr settings unchanged.</p>'
    sections += ('<details class="local-help"><summary>Login and review preferences</summary>'
                 '<p>For a standard configured installation, open a private terminal in the project folder. '
                 'Run <code>python3 -I -B manage.py password</code> on the host and restart Guardian. '
                 'Managed installations use their own password tool. Temporary demo passwords expire on exit.</p>'
                 '<p>Set personal rules in <code>review-rules.json</code> in the private records folder. '
                 'Pin a file or series, or group test and naming entries for separate review. '
                 'Search and All files still include them. The demo uses fictional rules.</p></details>')
    sections += '<section class="panel"><div class="section-title"><h2>Library health</h2><span class="version">InfiniDysk ' + h(health.get("version") or "unknown") + '</span></div>'
    sections += provenance(hl, hs)
    metrics = [("Healthy", "healthy", "good"), ("Degraded", "degraded", "warn"), ("Needs action", "action_needed", "warn"), ("Ignored", "ignored", "neutral")]
    sections += '<div class="metrics">' + "".join(
        '<div class="metric"><span>' + h(label) + '</span><strong class="' + tone + '">' + (f"{counts[key]:,}" if key in counts else "—") + '</strong></div>' for label,key,tone in metrics) + '</div>'
    if counts:
        sections += '<p class="source">All upstream states: ' + f'{sum(counts.values()):,}' + ' files. Includes ignored and other nonhealthy states; not a count of Arr-owned media.</p>'
        sections += '<details><summary>All health states</summary>' + table(("State", "Files"), [(state_text(k), f"{v:,}") for k,v in counts.items()]) + '</details>'
    sections += '</section>'
    sections += '<p><a href="/dashboard">Refresh saved view</a> · <a href="#preservation">Preservation</a> · <a href="#degraded">Degraded</a> · <a href="#attention">Needs action</a></p>'
    sections += '<form id="preservation" class="search" method="get" action="/dashboard#preservation"><label for="q">Find a title or file</label><div><input id="q" name="q" maxlength="200" value="' + h(query) + '" placeholder="Title, filename or UUID"><button type="submit">Search</button><a href="/dashboard">Clear</a></div></form>'
    now = time.time_ns() // 1000000
    from . import copy_history
    if demo:
        preferences = [{"group":"pin", "instance":"Radarr HD", "owner_id":1},
                       {"group":"test", "filename_prefix":"Tidewatch"}]
        copies = copy_history.example(health.get("observed_at_ms") or now)["copies"]
    sections += copy_history.panel(copies, query)
    queue = plan(health, degraded, oreport, lambda uid: state.get_checks(db, uid),
                 now_ms=now,
                 current_health=bool(hl and hs and hl["id"] == hs["id"]),
                 current_degraded=bool(dl and ds and dl["id"] == ds["id"]),
                 current_ownership=bool(oreport))
    for row in queue:
        if row["virtual_id"] in oreport.get("targets", []) and not row["owners"]:
            row["unresolved"] = True
    if not (attention and attention.get("complete")) and counts.get("action_needed"):
        sections += ('<p class="notice">InfiniDysk reports ' + h(counts["action_needed"])
                     + ' files needing action. The saved report has no complete title list for them. '
                       'Check InfiniDysk for the individual files.</p>')
    if not (ds and hs
            and hl["id"] == hs["id"] and dl["id"] == ds["id"]
            and fresh(health.get("observed_at_ms"), now, HEALTH_MAX_AGE_MS)
            and fresh(degraded.get("observed_at_ms"), now, HEALTH_MAX_AGE_MS)
            and degraded.get("reconciliation") == "agrees"
            and counts.get("degraded") == len(degraded.get("items", []))):
        sections += '<p class="notice">Check the saved health and inventory reports. The queue may be incomplete or out of date.</p>'
    links, par2 = protection.display(oreport, now)
    notice = {
        "limit": "More than three linked degraded files. PAR2 checks skipped for this scan.",
        "version": "PAR2 checks unavailable for this InfiniDysk version.",
        "incomplete": "PAR2 checks skipped because the needs-action list is incomplete.",
        "unavailable": "PAR2 metadata unavailable or file identity changed. Check InfiniDysk.",
    }.get(oreport.get("par2_note"))
    if notice:
        sections += '<p class="notice">' + h(notice) + '</p>'
    sections += review_panel(queue, query, {}, {}, None, links=links, par2=par2, preferences=preferences)
    if any(s["scope"]["mode"] == "passive-cycle" for s in scopes):
        latest = {mode: latest_scope(db, scopes, mode, instance=instance)[0]
                  for mode in ("passive-cycle", "healthy-sample", "longitudinal-review")}
        sections += sample_panel(db, latest, query, now)
    sections += '<section class="panel"><h2>Arr ownership</h2>'
    if oreport:
        sections += '<p class="source">Observed ' + utc(oreport["observed_at_ms"]) + ' · ' + run_link(ocurrent["id"], ocurrent["status"] + " scan") + '</p>'
        sections += '<p>' + str(len({r["virtual_id"] for r in oreport["owners"] if r["status"] == "matched"})) + ' target UUIDs confirmed against Arr file records. Unmatched links do not establish that a file is unused.</p>'
        if ocurrent["status"] != "complete":
            sections += '<p class="notice">Incomplete coverage. Missing matches are not proof of an unused file.</p>'
    else:
        sections += '<p>No recent complete ownership scan. Ownership requires optional library connections.</p>'
    sections += '</section>'
    sections += '<section class="panel" id="degraded"><h2>Degraded files</h2>' + provenance(dl, ds)
    if ds:
        rows = degraded["items"]
        sections += '<p>' + str(len(rows)) + ' distinct files observed · reconciliation: ' + h(degraded["reconciliation"]) + '</p>'
        if counts and counts.get("degraded") != len(rows):
            sections += '<p class="notice">The separately collected health count differs from this inventory. Refresh both before drawing conclusions.</p>'
        found = [r for r in rows if matches(r, query, owners(r))]
        sections += table(("Virtual file", "Size", "Arr ownership", "Review", "Local backup"),
                          [(identity(r, owners(r)), size_text(r["bytes"]), coverage(r), triage(owners(r)), "Not assessed") for r in found], "files") if found else '<p>No matching files in this saved inventory.</p>'
    sections += '</section><section class="panel" id="attention"><h2>Needs action</h2>' + provenance(hl, hs)
    if attention is not None and attention.get("complete"):
        sections += '<p>' + h(attention["total"]) + ' files · ' + h(attention["in_progress"]) + ' operator requests in progress</p>'
        found = [r for r in attention["files"] if matches(r, query, owners(r))]
        sections += table(("Virtual file", "Reason", "Arr ownership", "Review", "Last request"), [
            (identity(r, owners(r)), h(r["reason"].replace("_", " ")), coverage(r), triage(owners(r)),
             h(r["last_request"]["action"]) + " · " + utc(r["last_request"]["at_ms"]) if r["last_request"] else "—")
            for r in found], "files") if found else '<p>No matching files in this saved list.</p>'
    elif health.get("attention_status") == "over_limit":
        sections += '<p class="notice">More than 50 files need action. Open InfiniDysk for the full list.</p>'
    elif health.get("attention_status") == "unavailable":
        sections += '<p class="notice">The file list was unavailable or inconsistent. Only the summary count is shown.</p>'
    elif counts.get("action_needed") == 0:
        sections += '<p>No files needed action at the last observation.</p>'
    else:
        sections += '<p class="notice">No complete version-aware needs-action list available.</p>'
    sections += '</section><section class="panel"><h2>Recent health checks</h2>' + provenance(hl, hs)
    recent = health.get("recent_checks", [])
    if recent:
        sections += table(("Recorded", "Virtual file", "Result", "Replacement"), [
            (utc(r["at_ms"]), '<a href="/checks/' + h(r["virtual_id"]) + '">' + h(" / ".join(dict.fromkeys(owner_label(o) for o in owners(r) if o["status"] == "matched")) or (owners(r)[0]["title"] if owners(r) else r["virtual_id"])) + '</a>',
             state_text(r["result"]), h(verdict(r))) for r in recent[:10]], "files")
        sections += '<p>' + run_link(hs["id"], "View full saved history window") + '</p>'
    else:
        sections += '<p>No recent check records available.</p>'
    sections += '</section>'
    if us:
        from .web import uu_reputation
        sections += '<section class="panel"><h2>Usenet Ultimate evidence</h2>' + provenance(ul, us)
        sections += uu_reputation(us["report"]) + "</section>"
    sections += '<p><a href="/">Collection runs and history</a></p>'
    return page("Guardian dashboard", sections)
