from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock
from guardian.ownership import link_index, scan_instance, collect_ownership

UID = "12345678-1234-1234-1234-123456789abc"
TARGET = "/media/source/.ids/1/2/3/4/5/" + UID

class OwnershipTests(unittest.TestCase):
    def test_exact_link_and_arr_verification(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            folder = root / "Real Movie (2026)"
            folder.mkdir()
            file = folder / "Movie.mkv"
            file.symlink_to(TARGET)
            (folder / "bad.mkv").symlink_to("/wrong/" + UID)
            (root / "other").symlink_to(folder, target_is_directory=True)
            api = Mock()
            api.owner_catalog.return_value = [{"id":1,"title":"Real Movie","path":str(folder),"inCinemas":"2000-01-01","digitalRelease":"2000-04-01"}]
            entry = {"id":2,"movieId":1,"path":str(file)}
            api.owner_files.return_value = [entry]
            api.arr_file.return_value = entry
            cfg = {"root":str(root),"service":"radarr","instance":"Radarr HD"}
            report, rows = scan_instance(cfg,api,{UID})
            self.assertEqual(report["status"],"complete")
            self.assertEqual(len(rows),1)
            self.assertEqual((rows[0]["status"],rows[0]["title"]),("matched","Real Movie"))
            self.assertEqual(rows[0]["release_date"],"2000-01-01")
            self.assertEqual(rows[0]["home_release_date"],"2000-04-01")
            api.arr_file.return_value = dict(entry,id=3)
            report, rows = scan_instance(cfg,api,{UID})
            self.assertEqual((report["status"],rows[0]["status"]),("partial","link_only"))

    def test_catalog_failure_is_not_unowned(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "x.mkv").symlink_to(TARGET)
            api = Mock()
            api.owner_catalog.side_effect = OSError()
            config = {"root":tmp,"service":"radarr","instance":"Radarr HD"}
            report,status,_ = collect_ownership([(config,lambda:api)],{UID})
            self.assertEqual(status,"partial")
            self.assertEqual(report["owners"][0]["status"],"link_only")
