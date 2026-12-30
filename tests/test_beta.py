"""Loopback integration tests use generated IDs, titles and fake credentials only."""
import base64
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import tempfile
from threading import Thread
import unittest
from unittest.mock import Mock, patch
from uuid import UUID

from guardian import demo, web, state
from guardian.collector import read_health, due, HEALTH, HOUR, ownership
from guardian.dashboard import dashboard
from guardian.probe import local_origin, MetadataClient, ArrClient
from guardian.runtime import sources

ID, OTHER = (str(UUID(int=n)) for n in (1, 2))
ROW = dict(item_id=ID, name="<Fictional>.mkv", size_bytes=123, reason="omit-private-message")


def api(version="2.4.0", count=1):
    m = Mock()
    m.server_version.return_value = version
    m.health_summary.return_value = [dict(state="action_needed", files=count)]
    m.recent_health.return_value = []
    m.needs_action.return_value = dict(total=count, in_progress=0, files=[ROW.copy()])
    return m


class Compatibility(unittest.TestCase):
    def test_stable_versions_accept_valid_page_and_ignore_extra_data(self):
        for v in ("2.4.0", "v2.4.0", "2.4.1", "2.5.0+build.2", "3.0.0"):
            with self.subTest(version=v):
                m = api(v)
                r, status, _ = read_health(m)
                self.assertEqual(status, "complete")
                self.assertEqual(r["attention"]["files"][0]["bytes"], 123)
                self.assertNotIn("omit-private", json.dumps(r))
                m.needs_action.assert_called_once_with(0)

    def test_versions_without_optional_read(self):
        for v in ("2.2.0", "2.3.0", "2.5.0-rc.1", "3.0.0-beta", "unknown"):
            m = api(v)
            self.assertIsNone(read_health(m)[0]["attention"])
            m.needs_action.assert_not_called()

    def test_legacy(self):
        m = api("2.1.0")
        del m.needs_action.return_value["files"][0]["size_bytes"]
        self.assertTrue(read_health(m)[0]["attention"]["complete"])

    def test_optional_failure_retains_counts(self):
        for bad in (None, {}, dict(total=1, files=[]), dict(total=1, in_progress=0,files=[None]),
                    dict(total=2, in_progress=0, files=[ROW, ROW])):
            m = api(count=2 if bad and bad.get("total")==2 else 1)
            m.needs_action.return_value = bad
            r, status, _ = read_health(m)
            self.assertEqual(status, "complete")
            self.assertTrue(r["counts"]["action_needed"])
            self.assertIsNone(r["attention"])

    def test_bad_field_withholds_entire_page(self):
        for change in (dict(name="../bad"),dict(size_bytes=True),dict(size_bytes=-1),
                       dict(item_id="bad"),dict(name=""),dict(requested={"action":"bad"})):
            m = api()
            m.needs_action.return_value["files"][0].update(change)
            self.assertIsNone(read_health(m)[0]["attention"])

    def test_known_limits(self):
        for count in (0, 51):
            m = api(count=count)
            self.assertEqual(read_health(m)[0]["counts"]["action_needed"], count)
            m.needs_action.assert_not_called()
        m = api(count=50)
        m.needs_action.return_value["files"] = [dict(ROW, item_id=str(UUID(int=i))) for i in range(50)]
        self.assertEqual(len(read_health(m)[0]["attention"]["files"]), 50)

    def test_unknown_health_state_holds(self):
        m = api()
        m.health_summary.return_value.append(dict(state="future",files=3))
        self.assertEqual(read_health(m)[1],"partial")
        m.needs_action.assert_not_called()

    def test_explicit_local_origin(self):
        for s in ("https://example.invalid:8000", "http://127.0.0.1:8000/path", "http://127.0.0.1",
                  "http://10.0.0.1:80?", "http://user@127.0.0.1:8000", "http://169.254.1.1:80"):
            with self.assertRaises(ValueError):
                local_origin(s)


class Monitor(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        base = Path(temporary.name)
        self.directory = base/"data"
        self.directory.mkdir()
        self.library = base/"links"
        (self.library/"Film").mkdir(parents=True)
        self.link = self.library/"Film"/"film.mkv"
        self.link.symlink_to("/source/.ids/" + "/".join(OTHER[:5]) + "/" + OTHER)
        self.requests = []
        self.failure = None
        self.monitored = True
        fixture = self

        class Local(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def do_GET(self):
                fixture.requests.append(self.path)
                code, data = fixture.response(self.path)
                self.send_response(code)
                if code == 302:
                    self.send_header("Location", "/should-never-run")
                self.end_headers()
                self.wfile.write(json.dumps(data).encode())

        self.http = ThreadingHTTPServer(("127.0.0.1", 0), Local)
        self.start(self.http)
        self.origin = "http://127.0.0.1:" + str(self.http.server_port)
        self.cfg = dict(infinidysk=dict(origin=self.origin,key="mock-service-key"),
                        libraries=[dict(instance="Radarr HD",root="/films",mount="/source",
                                        host_root=str(self.library),origin=self.origin,key="fake-arr-key")])

    def start(self, server):
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        Thread(target=server.serve_forever,args=(0.01,),daemon=True).start()

    def response(self, path):
        if path.startswith("/api/v1/health/action-needed"):
            if self.failure:
                return self.failure, {}
            return 200, dict(total=1, in_progress=0, files=[ROW])
        item = dict(kind="file", item_id=OTHER, name="film.mkv", path="/content/film.mkv",
                    state="degraded", size=125)
        if path.startswith("/api/v1/files?"):
            return 200, dict(total=1, entries=[item])
        movie = dict(movieId=1, path="/films/Film/film.mkv", id=2)
        routes = {
            "/api/v1/status":dict(version="2.5.0"),
            "/api/v1/health/summary":[dict(state="degraded",files=1),dict(state="action_needed",files=1)],
            "/api/v1/health?limit=50&offset=0":[],
            "/api/v1/files/"+OTHER:dict(entry=item,checks=[]),
            "/api/v3/movie":[dict(id=1, title="Example film", path="/films/Film", monitored=self.monitored)],
            "/api/v3/moviefile?movieId=1":[movie],
            "/api/v3/moviefile/2":movie}
        if path in routes:
            return 200,routes[path]
        return 404, {}

    def page(self, query=""):
        with state.reader(self.directory) as db:
            return dashboard(db, query)

    def with_par2(self, *, code=200, change=False):
        original = self.response

        def response(path):
            if path == "/api/v1/health/par2/bucket":
                return 200, dict(connection=dict(state="disabled"), read_problem=None,
                                 needs_write_test=False, secret="hidden-marker")
            if path == "/api/v1/files/" + OTHER + "/par2":
                return code, dict(enabled=True, refresh_pending=False, coverage=None,
                                  verification=None, repair=dict(state="failed", attempts=3,
                                  reason="Retry limit reached: source provider read failed: hidden-marker",
                                  verify_only=False, file_path="hidden-marker"))
            status, data = original(path)
            if change and path == "/api/v1/files/" + OTHER:
                data["entry"]["size"] += 1
            return status, data

        self.response = response
        return sources(dict(self.cfg, par2=True), self.directory)[0]

    def test_links_without_extra_requests(self):
        sources(self.cfg, self.directory)[0]()
        page = self.page()
        self.assertIn("Library links <b>1", page)
        self.assertIn("No direct link <b>1", page)
        self.assertNotIn("view-par2", page)
        self.assertFalse(any("par2" in path for path in self.requests))

    def test_par2_optional_and_hourly(self):
        poll = self.with_par2()
        poll()
        page = self.page()
        self.assertIn("PAR2 checks <b>1", page)
        self.assertIn("Optional S3 storage disabled", page)
        self.assertIn("No coverage reported", page)
        self.assertIn("provider read failure", page)
        self.assertNotIn(b"hidden-marker", state.state_path(self.directory).read_bytes())
        self.assertNotIn("view-par2", self.page("Fictional"))
        self.assertNotIn("view-unlinked", self.page("Example film"))
        self.assertEqual(self.requests.count("/api/v3/movie"), 1)
        self.assertEqual([x for x in self.requests if "par2" in x],
                         ["/api/v1/health/par2/bucket", "/api/v1/files/" + OTHER + "/par2"])
        self.requests.clear()
        poll()
        self.assertFalse(any("par2" in path for path in self.requests))
        self.assertIn("view-par2", self.page())

    def test_par2_invalid_config(self):
        for config in [dict(self.cfg, par2=1), dict(self.cfg, par2=True, libraries=[])]:
            with self.assertRaises(ValueError):
                sources(config, self.directory)
        self.assertFalse(self.requests)

    def test_optional_par2_retains_ownership_on_error(self):
        self.with_par2(code=302)()
        self.assertNotIn("/should-never-run", self.requests)
        self.assertNotIn("view-par2", self.page())
        self.assertIn("PAR2 metadata unavailable", self.page())
        self.assertIn("1 target UUIDs confirmed", self.page())

    def test_absent_endpoint_does_not_mean_no_coverage(self):
        self.with_par2(code=404)()
        self.assertIn("Status unavailable (HTTP 404)", self.page())
        self.assertNotIn("No coverage reported", self.page())

    def test_optional_rate_limit_blocks_further_network_reads(self):
        poll = self.with_par2(code=429)
        poll()
        self.assertIn("PAR2 metadata unavailable", self.page())
        self.assertIn("Library links <b>1", self.page())
        self.assertEqual(self.requests[-1], "/api/v1/files/" + OTHER + "/par2")
        self.requests.clear()
        poll()
        self.assertFalse(self.requests)
        self.assertNotIn("view-linked", self.page())

    def test_demo_filters_and_search(self):
        demo.seed(self.directory)
        page = self.page()
        self.assertIn("Library links <b>3", page)
        self.assertIn("No direct link <b>1", page)
        self.assertIn("PAR2 checks <b>1", page)
        self.assertIn("2 direct links", page)
        self.assertIn("No coverage reported", self.page("Copper"))
        self.assertNotIn("view-par2", self.page("Orchard"))
        self.assertNotIn("view-unlinked", self.page("Copper"))

    def test_mismatch_and_duplicate_hold(self):
        self.with_par2(change=True)()
        self.assertFalse(any("par2" in path for path in self.requests))
        self.assertIn("1 target UUIDs confirmed", self.page())
        self.assertNotIn("view-par2", self.page())

    def test_ambiguous_link_not_queried(self):
        (self.library/"extra.mkv").symlink_to(self.link.readlink())
        self.with_par2()()
        self.assertFalse(any("par2" in path for path in self.requests))
        self.assertIn("2 direct links", self.page())
        self.assertIn("Multiple direct links", self.page())

    def test_stale_and_changed_targets_clear_badges(self):
        self.with_par2()()
        import time
        with patch("guardian.dashboard.time.time_ns", return_value=time.time_ns() + 76*60*10**9):
            self.assertNotIn("view-linked", self.page())
            self.assertNotIn("view-par2", self.page())
        from guardian.collector import DEGRADED
        with state.reader(self.directory) as db:
            scope = next(s for s in state.overview(db)["scopes"] if s["scope"] == DEGRADED)
            data = state.get_run(db, scope["id"])["report"]
        data["items"][0]["bytes"] += 1
        state.save_run(state.state_path(self.directory), DEGRADED, time.time_ns(), "complete", data)
        self.assertNotIn("view-linked", self.page())
        self.assertNotIn("view-par2", self.page())
        self.assertNotIn("Example film", self.page())

    def test_live_scan_and_rotation(self):
        self.cfg["sample"] = True
        poll, _ = sources(self.cfg, self.directory)
        poll()
        self.assertIn("Example film", self.page())
        self.assertIn("1 target UUIDs confirmed", self.page())
        self.assertIn("1 of 1 linked files", self.page())
        self.assertIn("&lt;Fictional&gt;", self.page())
        self.assertNotIn("Example film", self.page("Fictional"))
        self.assertEqual(self.requests.count("/api/v3/movie"), 1)
        self.assertFalse(due(self.directory, HEALTH, HOUR))
        with state.reader(self.directory) as db:
            for row in state.overview(db)["recent"]:
                run = state.get_run(db, row["id"])
                web.run_section(run)
                if row["scope"]["mode"] == "longitudinal-review":
                    self.assertEqual(run["report"]["searches_submitted"],0)
        self.assertNotIn(b"fake-arr-key",state.state_path(self.directory).read_bytes())
        self.assertFalse(any("search" in r or "grab" in r for r in self.requests))
        self.requests.clear()
        poll()
        self.assertFalse(any("/api/v3" in p for p in self.requests))

    def test_duplicate_links_do_not_request_arr(self):
        (self.library/"other.mkv").symlink_to(self.link.readlink())
        sources(self.cfg,self.directory)[0]()
        self.assertFalse(any("/api/v3" in p for p in self.requests))
        self.assertIn("0 target UUIDs confirmed",self.page())
        self.assertNotIn("Example film",self.page())

    def test_changed_links_withhold_result(self):
        with patch("guardian.collector.link_map",side_effect=[{ID:[1]},{ID:[]}]):
            with self.assertRaises(ValueError):
                ownership([],dict(counts={"degraded":1},observed_at_ms=1),
                          dict(reconciliation="agrees",items=[{"virtual_id":ID}],observed_at_ms=1))

    def test_unmonitored_is_held(self):
        self.monitored=False
        sources(self.cfg,self.directory)[0]()
        self.assertIn("No confirmed monitoring preference",self.page())

    def test_optional_endpoint_unavailable_never_reuses_old_list(self):
        poll,_ = sources(dict(infinidysk=self.cfg["infinidysk"]),self.directory)
        poll()
        self.assertIn("&lt;Fictional&gt;",self.page())
        for self.failure in (503,404,302):
            poll()
            self.assertNotIn("Fictional",self.page())
            self.assertIn("Only the summary count",self.page())
        self.assertNotIn("/should-never-run",self.requests)

    def test_cooldown(self):
        self.failure=429
        client=MetadataClient(self.origin,"dummy")
        read_health(client)
        n=len(self.requests)
        read_health(client)
        self.assertEqual(len(self.requests),n)

    def test_arr_budget(self):
        client=ArrClient(self.origin,"dummy")
        client.begin_window([1])
        client.owner_catalog("radarr")
        with self.assertRaises(ValueError):
            client.owner_files("radarr",1)
        self.assertEqual(len(self.requests),1)

    def test_web_auth_and_get_only(self):
        demo.seed(self.directory)
        password="a"*32
        http=web.server(self.directory,0,password)
        self.start(http)
        for path in ("/", "/api/runs","/api/runs/1","/dashboard","/runs/1","/style.css","/checks/"+ID):
            for method, auth, status in (("GET",False,401),("HEAD",False,401),("GET",True,200),("POST",True,501)):
                with http_client(http.server_port) as conn:
                    conn.request(method,path,headers={"Authorization":"Basic "+base64.b64encode(
                        ("guardian:"+password).encode()).decode()} if auth else {})
                    response=conn.getresponse()
                    self.assertEqual(response.status,status, path)
                    response.read()
        self.assertEqual(self.requests,[])

    def test_demo_cannot_be_used_as_live_state(self):
        demo.seed(self.directory)
        with self.assertRaises(ValueError):
            state.save_run(state.state_path(self.directory), HEALTH,1,"complete",{})

    def test_no_libraries_for_minimal_monitor(self):
        del self.cfg["libraries"]
        sources(self.cfg,self.directory)[0]()
        self.assertIn("Library health",self.page())
        self.assertFalse(any("/api/v3" in p for p in self.requests))


def http_client(port):
    from contextlib import closing
    return closing(http.client.HTTPConnection("127.0.0.1",port,timeout=3))
