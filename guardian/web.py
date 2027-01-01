"""Loopback-first, read-only views of already committed Guardian observations."""

from datetime import datetime, timezone
from functools import partial
from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import base64
import hmac
from pathlib import Path
import re
import sqlite3

from urllib.parse import urlsplit, parse_qs

from . import state
from .evidence import EvidenceError


def h(value):
    return escape(str(value), quote=True)


def utc(ms):
    if ms is None:
        return "Unknown"
    return datetime.fromtimestamp(ms / 1000, tz=timezone.utc).strftime("%d %b %Y %H:%M UTC")


def uu_reputation(report):
    content = '<p>' + h(report["release_count"]) + ' historical releases · ' + h(report["pending_outcomes"]) + ' pending outcomes · ' + h(report["source"]) + '</p>'
    content += '<p>Historical evidence only. Neither an indexer/group score nor a recorded success establishes current article availability. No scarcity score is derived.</p>'
    for key,label in (("groups","Release groups"),("indexers","Indexers")):
        records = report[key]
        content += '<details><summary>' + h(label) + ' (' + str(len(records)) + ')</summary>'
        content += table(("Name","Successes","Failures","UU score","Confidence"), [
            (h(r["name"]),h(r["counts"]["successes"] if r["counts"]["successes"] is not None else "Unknown"),
             h(r["counts"]["failures"] if r["counts"]["failures"] is not None else "Unknown"),
             h(r["reputation"]["score"] if r["reputation"] else "Not supplied"),
             h(r["reputation"]["confidence"] if r["reputation"] else "Unknown")) for r in records[:100]])
        if len(records)>100:
            content += '<p>First 100 labels only; full sanitized report in collection evidence.</p>'
        content += '</details>'
    return content


def scope_name(scope):
    return scope["mode"].replace("-", " ").capitalize()


def run_link(run_id, label):
    return f'<a href="/runs/{run_id}">{h(label)}</a>'


def table(headings, rows, css_class=""):
    head = "".join(f'<th scope="col">{h(name)}</th>' for name in headings)
    body = "".join("<tr>" + "".join(f'<td data-label="{h(label)}">{cell}</td>'
                   for label, cell in zip(headings, row, strict=True)) + "</tr>" for row in rows)
    return f'<div class="scroll"><table class="{css_class}"><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>'


def page(title, content):
    return (f'<!doctype html><html lang="en"><head><meta charset="utf-8">'
            f'<meta name="viewport" content="width=device-width, initial-scale=1">'
            f'<title>{h(title)} · Flora Media Guardian</title><link rel="stylesheet" href="/style.css">'
            '</head><body><header><nav><a href="/dashboard">Flora Media Guardian</a><span class="navlinks"><a href="/dashboard">Dashboard</a><a href="/">Runs</a><a href="/api/runs">JSON</a>'
            '<label class="theme-control"><input type="checkbox" id="light-mode" autocomplete="off">Light mode</label></span>'
            f'</nav></header><main><h1>{h(title)}</h1>{content}</main></body></html>')


def state_text(value):
    tone = {"healthy": "good", "matched": "good", "degraded": "warn", "action_needed": "warn",
            "different": "warn", "stale": "warn"}.get(value, "neutral")
    return f'<span class="{tone}">{h(value)}</span>'


VERDICTS = {"sample_passed": "Passed sampled check", "playable_damage": "Passed with playable damage",
            "failed": "Failed replacement check"}


def verdict(event):
    return VERDICTS.get(event.get("replacement_check"), "Outcome unknown" if event["repair"] == "replaced" else "—")


def service_health(result):
    content = f'<p>Collected {utc(result["observed_at_ms"])}</p>'
    content += f'<p>InfiniDysk {h(result.get("version") or "version unknown")}</p>'
    counts = result["counts"]
    if counts is not None:
        content += "<h3>Files by upstream state</h3><dl>" + "".join(
            f"<div><dt>{h(k.replace('_',' '))}</dt><dd>{v}</dd></div>" for k, v in counts.items()) + "</dl>"
    else:
        content += "<p>Service counts unavailable.</p>"
    if result.get("attention_status") == "over_limit":
        content += "<p>The needs-action count exceeded the 50-file limit. Only the total was collected.</p>"
    elif result.get("attention_status") == "unavailable":
        content += "<p>The needs-action list was unavailable or inconsistent. Only the total was saved.</p>"
    attention = result["attention"]
    if attention is not None:
        total, active = attention["total"], attention["in_progress"]
        content += (f"<h3>Needs action</h3><p>Listed {len(attention['files'])} · "
                    f"upstream total {total if total is not None else 'unknown'} · "
                    f"operator requests in progress {active if active is not None else 'unknown'}</p>")
        if attention["files"]:
            cells = []
            for row in attention["files"]:
                request = row["last_request"]
                cells.append((h(row["name"]), h(row["reason"].replace("_", " ")),
                              h(request["action"]) + " · " + utc(request["at_ms"]) if request else "—"))
            content += table(("File", "Reason", "Last operator request"), cells)
    recent = result["recent_checks"]
    content += "<h3>Recent health history</h3><p>Latest upstream window, up to 50 records.</p>"
    if recent:
        return content + table(("Recorded", "Virtual item", "In library", "Result", "Repair", "Replacement check"),
            [(utc(r["at_ms"]), f'<a href="/checks/{h(r["virtual_id"])}">{h(r["virtual_id"])}</a>',
              "Yes" if r["in_library"] else "No", h(r["result"]), h(r["repair"] or "unknown"),
              h(verdict(r))) for r in recent])
    return content + ("<p>No recent records returned.</p>" if result["history_complete"]
                      else "<p>Recent history unavailable.</p>")


def virtual_inventory(result):
    items = result["items"]
    out = (f'<p>{len(items)} distinct files observed · health summary comparison: '
           f'{h(result["reconciliation"])} · {utc(result["observed_at_ms"])}</p>')
    out += table(("Listing", "Upstream total", "Observed", "Pages read", "Coverage"),
                 [(h(s["filter"]), h(s["total"]) if s["total"] is not None else "unknown",
                   h(s["observed"]), h(s["pages"]), "complete" if s["complete"] else "partial")
                  for s in result["listings"]])
    if items:
        out += "<h3>Virtual files</h3>"
        if len(items) > 50:
            out += "<p>First 50 files shown. The saved JSON contains all observed rows.</p>"
        out += table(("File", "Virtual UUID", "Reported state"), [
            (h(row["name"]), h(row["virtual_id"]), state_text(row["state"])) for row in items[:50]])
    return out


def run_section(run):
    result = run["report"]
    title = h(scope_name(run["scope"]))
    heading = f'<h2>{title}</h2><p>Run {run["id"]} · {h(run["status"])} · saved {utc(run["saved_ms"])}</p>'
    if run["note"]:
        heading += f'<p class="notice">{h(run["note"])}</p>'
    if result is None:
        return heading
    if result["mode"] == "longitudinal-review":
        return heading + "<p>Observed health history is a lower bound. Passive review only; active search budget zero.</p>" + table(
            ("File","Age","State","Priority","Adverse checks","Revisions"),
            [(h(row["name"]),h(row["age_band"]),h(row["state"]),h(row["priority"]),
              h(row["health_history"]["adverse_checks"]),h(row["health_history"]["revisions_examined"])) for row in result["items"]])
    if result["mode"] == "healthy-sample":
        return heading + "<p>Bounded metadata sample; not full-library coverage or rarity proof.</p>" + table(
            ("Sampled","Confirmed wanted healthy","Repeated failures","Next offset"),
            [tuple(h(result[k]) for k in ("sampled","confirmed_wanted_healthy","repeated_failures","next_offset"))]) + table(
            ("File","Current state","Release date","Age band","Adverse checks"),
            [(h(row["name"]),h(row["state"]),h(row["release_age"]["release_date"] or "Unknown"),
              h(row["release_age"]["age_band"]),h(row["observed_bad_checks"])) for row in result["items"]])
    if result["mode"] == "uu-reputation":
        return heading + uu_reputation(result)
    if result["mode"] == "ownership":
        from .dashboard import ownership_report
        return heading + ownership_report(result)
    if result["mode"] == "virtual-inventory":
        return heading + virtual_inventory(result)
    if result["mode"] == "infinidysk-health":
        return heading + service_health(result)
    return heading


def home(db):
    summary = state.overview(db)
    scopes = summary["scopes"]
    content = ('<p class="notice">Demo · fictional files</p>' if summary["dataset"] == "demo"
               else '<p>Saved metadata observations · read only</p>')
    if not scopes:
        return page("Library monitor", content + "<p>No observations saved yet.</p>")
    scope_rows = []
    for item in scopes:
        good = item["last_complete_id"]
        scope_rows.append((h(scope_name(item["scope"])), run_link(item["id"], item["status"]),
                           run_link(good, f"Run {good}") if good else "None yet"))
    content += table(("Collection scope", "Latest attempt", "Last complete"), scope_rows)
    latest = scopes[0]
    selected = latest["last_complete_id"] or latest["id"]
    if selected != latest["id"]:
        content += '<p class="notice">Latest attempt ' + run_link(latest["id"], latest["status"]) +                    '. Showing the last complete report for this scope.</p>'
    content += run_section(state.get_run(db, selected))
    audit = [(run_link(r["id"], f'Run {r["id"]}'), h(scope_name(r["scope"])), h(r["status"]), utc(r["saved_ms"]))
             for r in summary["recent"]]
    content += "<h2>Recent runs</h2>" + table(("Run", "Scope", "Outcome", "Saved"), audit)
    return page("Library monitor", content)


class MonitorHandler(BaseHTTPRequestHandler):
    def __init__(self, *args, directory, credentials, copies=(), records=None, **kwargs):
        self.records = records
        self.copies = copies
        self.credentials = credentials
        args[0].settimeout(10)
        self.directory = directory
        super().__init__(*args, **kwargs)

    def log_message(self, *_):
        pass  # Request targets may contain private information.

    def do_GET(self):
        self.respond(True)

    def do_HEAD(self):
        self.respond(False)

    def respond(self, send_body):
        supplied = self.headers.get("Authorization", "").encode("latin-1")
        if len(self.headers.get_all("Authorization", [])) != 1 or not hmac.compare_digest(supplied, self.credentials):
            self.send_response(401)
            self.send_header("WWW-Authenticate", 'Basic realm="Guardian"')
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            return
        try:
            status, kind, payload = self.route()
        except (sqlite3.Error, OSError, EvidenceError, ValueError):
            status, kind, payload = 503, "text/plain", "Guardian state is unavailable."
        body = payload.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", kind + "; charset=utf-8")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'none'; style-src 'self'; frame-ancestors 'none'; base-uri 'none'")
        self.end_headers()
        if send_body:
            self.wfile.write(body)

    def route(self):
        if self.path == "/style.css":
            return 200, "text/css", Path(__file__).with_name("monitor.css").read_text()
        with state.reader(self.directory) as db:
            target = urlsplit(self.path)
            if target.path == "/dashboard":
                from .dashboard import dashboard
                query = parse_qs(target.query, max_num_fields=8) if target.query else {}
                copies, rules = self.copies, ()
                if self.records is not None:
                    from . import copy_history
                    copies = copy_history.load(self.records/"copy-history.json")
                    rules = copy_history.preferences(self.records/"review-rules.json")
                return 200, "text/html", dashboard(db, query.get("q", [""])[0][:200],
                                                   copies=copies, preferences=rules)
            if self.path == "/":
                return 200, "text/html", home(db)
            if self.path == "/api/runs":
                return 200, "application/json", json.dumps(state.overview(db))
            run = re.fullmatch(r"/(api/)?runs/([1-9][0-9]{0,17})", self.path)
            if run:
                item = state.get_run(db, int(run[2]))
                if item and run[1]:
                    return 200, "application/json", json.dumps(item)
                if item:
                    return 200, "text/html", page(f"Observation {item['id']}", run_section(item))
            checks = re.fullmatch(r"/checks/([0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})", self.path)
            if checks:
                rows = state.get_checks(db, checks[1])
                content = f'<p>Virtual file <code>{h(checks[1])}</code></p>'
                if rows:
                    content += "<p>Up to 100 most recent distinct upstream records. Repair decisions can share a check result.</p>"
                    content += table(("Recorded", "Result", "Repair outcome", "Replacement check"),
                                     [(utc(r["at_ms"]), h(r["result"]), h(r["repair"] or "unknown"), h(verdict(r))) for r in rows])
                else:
                    content += "<p>No check records saved for this file.</p>"
                return 200, "text/html", page("Check history", content)
        return 404, "text/plain", "Unknown monitor resource."



def server(directory, port, password, *, access=None, copies=(), records=None):
    if not re.fullmatch(r"[A-Za-z0-9_-]{24,100}", password):
        raise ValueError("Invalid dashboard password file")
    credentials = b"Basic " + base64.b64encode(b"guardian:" + password.encode("ascii"))
    handler = partial(MonitorHandler, directory=directory, credentials=credentials, copies=copies, records=records)
    if access is not None:
        from .lan import LocalHTTPS
        return LocalHTTPS(access, port, handler)
    return ThreadingHTTPServer(("127.0.0.1", port), handler)
