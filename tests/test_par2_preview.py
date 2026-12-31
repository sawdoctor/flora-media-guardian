import unittest
from guardian.par2_evidence import view, bucket, STATES
from uuid import UUID

class StatusTests(unittest.TestCase):
    def setUp(self):
        self.uid=str(UUID(int=4))
        self.now=1798459200000
        self.job=dict(item_id=self.uid,updated_at=self.now,attempts=2,reason='PRIVATE',file_path='SECRET',state='deferred',verify_only=False)
        self.row=dict(enabled=True,repair=self.job,verification=None,coverage=None,refresh_pending=False)
    def parse(self,**kw):
        return view({**self.row,**kw},self.uid,self.now)
    def test_absence(self):
        r=self.parse()
        self.assertIn('deferred · 2 attempts',r['repair'])
        self.assertEqual('no record',r['verification'])
        self.assertEqual('No coverage reported',r['status'])
        self.assertNotIn('PRIVATE',str(r))
        self.assertNotIn('SECRET',str(r))
        self.assertNotIn(self.uid,str(r))
        self.assertEqual('Refresh pending',self.parse(refresh_pending=True)['status'])
    def test_job(self):
        for state in STATES:
            r=self.parse(repair=dict(self.job,state=state))
            self.assertTrue(r['repair'].startswith(state))
            self.assertEqual('No coverage reported',r['status'])
    def test_unavailable(self):
        r=view(None,self.uid,self.now)
        self.assertIn('404',r['status'])
        del self.row['coverage']
        self.assertEqual('Coverage field missing',self.parse()['status'])
        self.assertEqual('Coverage format unknown',self.parse(coverage={'mapping':'complete'})['status'])
    def test_untrusted(self):
        self.assertNotIn('deferred',self.parse(repair=dict(self.job,item_id=str(UUID(int=999))))['repair'])
        self.assertNotIn('PRIVATE',str(self.parse(repair=dict(self.job,state='PRIVATE'))))
        self.assertEqual('unknown record',self.parse(verification=self.job)['verification'])
        self.assertNotIn('UTC',self.parse(repair=dict(self.job,updated_at=self.now+50000))['repair'])
        self.assertIn('deferred',self.parse(repair=dict(self.job,item_id=None))['repair'])
    def test_bucket(self):
        self.assertIn('disabled',bucket(dict(connection=dict(state='disabled'),read_problem=None,needs_write_test=False)))
        self.assertNotIn('PRIVATE',bucket(dict(connection=dict(state='PRIVATE'))))

    def test_article_mapping_and_inconsistent_flags(self):
        data = dict(mapping="complete", local_only=3, both=2, bucket_only=0, detached=0,
                    failed=0, unknown_articles=0, posted_files_without_set=0, issues=[],
                    depends_on_bucket=False, last_verified_at=None,
                    sets=[dict(index="saved", index_verified_at=None, recovery_packets=2,
                               recovery_target=4, secret="PRIVATE")])
        record = self.parse(coverage=data)
        self.assertEqual(record["status"], "Complete article mapping")
        self.assertNotIn("PRIVATE", str(record))
        self.assertIn("packets 2", str(record["details"]))
        for invalid in [dict(depends_on_bucket=True), dict(unknown_articles=1),
                        dict(local_only=False), dict(failed=-1), dict(issues=["PRIVATE"])]:
            row = self.parse(coverage={**data, **invalid})
            self.assertEqual(row["status"], "Coverage format unknown")
            self.assertFalse(row["details"])
        partial = self.parse(coverage=dict(data, mapping="partial", unknown_articles=1))
        self.assertIn("unknown (none reported", str(partial["details"]))


class Budget(unittest.TestCase):
    def collect(self, n, version="2.4.0", incomplete=False):
        from unittest.mock import Mock
        from guardian.protection import attach
        api = Mock()
        api.server_version.return_value = version
        api.virtual_file.side_effect = lambda uid: dict(entry=dict(
            item_id=uid, path="/content/test", name="Test", size=10, state="degraded", kind="file"))
        api.par2_bucket.return_value = {}
        api.par2_file.return_value = {}
        items = [dict(virtual_id=str(UUID(int=i)), name="Test", bytes=10, state="degraded")
                 for i in range(1, n+1)]
        report = {}
        health = dict(counts=dict(action_needed=int(incomplete)), version=version)
        before = {item["virtual_id"]: [("Sonarr", "test")] for item in items}
        attach(report, health, dict(items=items), before, api)
        return report, api.method_calls

    def test_maximum_eight_reads(self):
        report, calls = self.collect(3)
        self.assertEqual(len(report["par2_evidence"]["files"]), 3)
        self.assertEqual([call[0] for call in calls],
                         ["server_version"] + ["virtual_file"] * 3 + ["par2_bucket"] + ["par2_file"] * 3)
        report, calls = self.collect(4)
        self.assertEqual(report["par2_note"], "limit")
        self.assertFalse(calls)

    def test_no_probes_on_unsupported_or_incomplete_inventory(self):
        for version in (None, "2.3.9", "2.4.0-rc.2", "3.0.0", "future"):
            report, calls = self.collect(1, version)
            self.assertEqual(report["par2_note"], "version")
            self.assertFalse(calls)
        report, calls = self.collect(1, incomplete=True)
        self.assertEqual(report["par2_note"], "incomplete")
        self.assertFalse(calls)
