"""Private snapshot boundaries. All data is synthetic."""
import base64
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import tempfile
from threading import Thread
import unittest
from guardian import copy_history as history, demo, state, web
from guardian.dashboard import dashboard
from guardian.collector import HEALTH


NOW = 1800000000000


class History(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.db = self.root/"data"
        self.db.mkdir()
        self.file = self.root/"history.json"

    def snapshot(self):
        return history.example(NOW)

    def parsed(self, obj):
        return history.parse(json.dumps(obj).encode(), NOW)

    def test_separate_evidence_and_search(self):
        data = self.snapshot()
        item = data["copies"][0]
        item["label"] = "Air <script> & Snow"
        copies = self.parsed(data)
        text = history.panel(copies,"sNoW")
        self.assertIn("Air &lt;script&gt; &amp; Snow", text)
        self.assertNotIn(item["sha256"], text)
        self.assertIn("Operator report logged", text)
        self.assertIn("reopened", history.panel(copies,item["virtual_id"]))
        self.assertNotIn("Snow", history.panel(copies,"absent"))
        item["playback"] = None
        text = history.panel(self.parsed(data))
        self.assertIn("Playback unconfirmed", text)
        self.assertNotIn("Plex playback reported", text)

    def test_wrong_copy_or_failed_check_rejects_snapshot(self):
        for event in ("storage","decode","playback"):
            for key, value in (("bytes", 9), ("sha256", "b"*64), ("virtual_id","other"),
                               ("recorded_ms",NOW+1), ("recorded_ms",True)):
                data = self.snapshot()
                data["copies"][0][event][key] = value
                with self.assertRaises(ValueError):
                    self.parsed(data)
        for event, key, value in (("decode","audio",1), ("decode","video",False),
                                  ("decode","timelines",False), ("storage","reopened",False),
                                  ("storage","recorded_ms",1), ("playback","kind","auto")):
            data = self.snapshot()
            data["copies"][0][event][key] = value
            with self.assertRaises(ValueError):
                self.parsed(data)

    def test_duplicate_or_unknown_data(self):
        for raw in (b'{"copies":[],"copies":[]}', b"["*2000, b"\xff"):
            with self.assertRaises((ValueError, RecursionError)):
                history.parse(raw, NOW)
        data = self.snapshot()
        data["copies"] *= 2
        with self.assertRaises(ValueError):
            self.parsed(data)
        for key, value in (("label","/tmp/media"), ("parity",True), ("bytes",True), ("label","a\nb")):
            data = self.snapshot()
            data["copies"][0][key] = value
            with self.assertRaises(ValueError):
                self.parsed(data)

    def test_private_snapshot(self):
        import time
        self.assertEqual(history.load(self.file), [])
        self.file.write_text(json.dumps(history.example(time.time_ns()//1000000)))
        self.file.chmod(0o600)
        self.assertEqual(len(history.load(self.file)),1)
        self.file.chmod(0o644)
        self.assertIsNone(history.load(self.file))
        self.file.chmod(0o600)
        alias = self.root/"alias"
        alias.symlink_to(self.file)
        self.assertIsNone(history.load(alias))
        os.link(self.file,self.root/"hard")
        self.assertIsNone(history.load(self.file))
        alias.unlink()
        os.mkfifo(alias)
        self.assertIsNone(history.load(alias))
        alias.unlink()
        alias.write_bytes(b"x"*65537)
        alias.chmod(0o600)
        self.assertIsNone(history.load(alias))

    def test_demo_isolation(self):
        demo.seed(self.db)
        data = self.snapshot()
        data["copies"][0]["label"] = "Other dataset"
        with state.reader(self.db) as db:
            page = dashboard(db,copies=self.parsed(data))
        self.assertIn("Moon Harbour",page)
        self.assertNotIn("Other dataset",page)
        self.assertIn("All files <b>4",page)

    def test_http_private_view_and_unchanged_database(self):
        import time
        path = state.state_path(self.db)
        state.save_run(path, HEALTH, time.time_ns(), "complete",
                       {"observed_at_ms": NOW, "counts":{}, "recent_checks":[]})
        before = path.read_bytes()
        data = self.snapshot()
        data["copies"][0]["label"] = "Distinctive example"
        with state.reader(self.db) as db:
            self.assertIn("Copy history unavailable",dashboard(db,copies=None))
            self.assertNotIn("Preserved copies",dashboard(db))
        password = "x"*32
        http = web.server(self.db,0,password,copies=self.parsed(data))
        self.addCleanup(http.server_close)
        thread = Thread(target=http.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(http.shutdown)
        for url, signed, status, shown in (("/dashboard",False,401,False),
                                         ("/dashboard?q=distinct",True,200,True),
                                         ("/dashboard?q=unrelated",True,200,False),
                                         ("/api/runs",True,200,False),
                                         ("/private/copy-history.json",True,404,False)):
            conn = HTTPConnection("127.0.0.1",http.server_port,timeout=4)
            try:
                headers = {"Authorization":"Basic "+base64.b64encode(("guardian:"+password).encode()).decode()}
                conn.request("GET",url,headers=headers if signed else {})
                response = conn.getresponse()
                self.assertEqual(response.status,status)
                self.assertEqual(b"Distinctive example" in response.read(),shown)
            finally:
                conn.close()
        self.assertEqual(before,path.read_bytes())
