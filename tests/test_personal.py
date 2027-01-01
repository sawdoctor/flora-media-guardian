"""Isolated settings, review and observed file tests using disposable files."""
from contextlib import closing
import hashlib
import http.client
import json
import os
from pathlib import Path
import tempfile
from threading import Thread
import time
import unittest
from unittest.mock import patch

import manage
from guardian import copy_history as history, preferences, demo, state, web
from guardian.collector import HEALTH
from guardian.dashboard import dashboard


class Personal(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.path = self.root/"copy-history.json"
        self.example = history.example(time.time_ns()//1000000)
        self.row = self.example["copies"][0]
        self.uid = self.row["virtual_id"]
        self.media = self.root/"generated"
        payload = b"generated example"
        self.media.write_bytes(payload)
        for section in [self.row, self.row["decode"], self.row["storage"], self.row["playback"]]:
            section.update(bytes=len(payload),sha256=hashlib.sha256(payload).hexdigest())
        self.store(self.example)

    def store(self, value):
        self.path.write_text(json.dumps(value))
        self.path.chmod(0o600)

    def test_group_precedence_and_ambiguous_clues(self):
        item = dict(name="Demo Series S01E05",virtual_id=self.uid,owners=[])
        clue = dict(group="test", filename_prefix="demo series")
        other = dict(group="naming", filename_prefix="Demo Series S01")
        series = dict(group="pin", instance="Sonarr",owner_id=2)
        exact = dict(group="naming",virtual_id=self.uid)
        self.assertEqual(preferences.classify(item,[clue]),"test-clue")
        self.assertIsNone(preferences.classify(item,[clue,other]))
        item["owners"] = [dict(instance="Sonarr",status="matched",owner_id=2)]
        self.assertEqual(preferences.classify(item,[clue,series]),"pin")
        self.assertEqual(preferences.classify(item,[exact,series]),"naming")
        item["owners"] *= 2
        self.assertIsNone(preferences.classify(item,[clue,series]))

    def test_invalid_rules_show_all(self):
        rule = {"group":"test","filename_prefix":"Sample Series"}
        for invalid in ([rule,rule], [dict(rule,group="pin")], [dict(rule,group="ignore")],
                        [dict(rule,filename_prefix="")], [dict(group="pin",instance="Sonarr",owner_id=True)]):
            self.store(invalid)
            self.assertIsNone(history.preferences(self.path))
        self.store([rule])
        self.assertEqual(history.preferences(self.path), [rule])

    def test_default_focus_and_search(self):
        dbdir = self.root/"db"
        dbdir.mkdir()
        demo.seed(dbdir)
        with state.reader(dbdir) as db:
            page = dashboard(db)
            self.assertIn('id="view-focus" checked',page)
            self.assertIn('All files <b>4',page)
            self.assertIn('My review <b>3',page)
            self.assertIn('Pinned <b>1',page)
            self.assertIn('Test only <b>1',page)
            search = dashboard(db, "Tidewatch")
            self.assertIn('id="view-all" checked',search)
            self.assertIn("filename clue",search)

    def test_descriptor_record_is_separate_from_playback(self):
        self.row["playback"] = None
        self.store(self.example)
        with patch.object(manage,"wait_for_access",return_value=time.time_ns()//1000000):
            manage.observe(self.root,self.uid,self.media,123)
        data=history.load(self.path)
        page=history.panel(data)
        self.assertIn("Plex opened this copy",page)
        self.assertIn("Playback unconfirmed",page)
        self.assertNotIn("Plex playback reported",page)
        data[0]["plex_access"]["bytes"] += 1
        self.store(dict(format=history.VERSION,copies=data))
        self.assertIsNone(history.load(self.path))

    def test_real_descriptor_and_changed_process(self):
        with self.media.open("rb") as f:
            proc=Path("/proc/self")
            source=os.fstat(f.fileno())
            self.assertEqual(manage.positions(proc,source),[0])
            f.read()
            self.assertEqual(manage.positions(proc,source),[source.st_size])
            with self.assertRaises(ValueError):
                manage.plex_identity(proc)
        with patch.object(manage,"plex_identity",side_effect=[1,2]), patch.object(manage,"positions",side_effect=[[],[5]]):
            with self.assertRaises(ValueError):
                manage.wait_for_access(proc,source)

    def test_change_blocks_overwrite(self):
        old=self.path.read_bytes()
        def change(*args):
            self.media.write_bytes(b"unexpected")
            return time.time_ns()//1000000
        with patch.object(manage,"wait_for_access",side_effect=change):
            for attempt in range(2):
                with self.assertRaises(ValueError):
                    manage.observe(self.root,self.uid,self.media,123)
        self.assertEqual(self.path.read_bytes(),old)

    def test_live_refresh_and_no_private_api(self):
        dbdir=self.root/"db"
        dbdir.mkdir()
        state.save_run(state.state_path(dbdir),HEALTH,time.time_ns(),"complete",
                       dict(observed_at_ms=time.time_ns()//1000000,counts={},recent_checks=[]))
        server=web.server(dbdir,0,"x"*32,records=self.root)
        self.addCleanup(server.server_close)
        thread=Thread(target=server.serve_forever,daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)
        def get(url):
            import base64
            token=base64.b64encode(b"guardian:"+b"x"*32).decode()
            with closing(http.client.HTTPConnection("127.0.0.1",server.server_port,timeout=4)) as c:
                c.request("GET",url,headers={"Authorization":"Basic "+token})
                r=c.getresponse()
                self.assertEqual(r.status,200)
                return r.read()
        self.assertIn(b"Moon Harbour",get("/dashboard"))
        with patch.object(manage,"wait_for_access",return_value=time.time_ns()//1000000):
            manage.observe(self.root,self.uid,self.media,123)
        page=get("/dashboard")
        self.assertIn(b"Plex opened this copy",page)
        self.assertIn(b"Plex playback reported",page)
        self.assertNotIn(b"Moon Harbour",get("/api/runs"))
        self.path.write_text("{")
        self.assertIn(b"Copy history unavailable",get("/dashboard"))

    def test_password_change_and_refusal(self):
        pw=self.root/"password"
        old,new="A"*32,"B"*24
        pw.write_text(old+"\n")
        pw.chmod(0o600)
        with patch("sys.stdin.isatty",return_value=True),patch("sys.stderr.isatty",return_value=True):
            for inputs in (["wrong"],[old,"short"],[old,new,old],[old,old]):
                with patch("getpass.getpass",side_effect=inputs),self.assertRaises(ValueError):
                    manage.password(self.root)
                self.assertEqual(pw.read_text().strip(),old)
            with patch("getpass.getpass",side_effect=[old,new,new]):
                manage.password(self.root)
        self.assertEqual(pw.read_text().strip(),new)
        self.assertEqual(pw.stat().st_mode & 0o777,0o600)
