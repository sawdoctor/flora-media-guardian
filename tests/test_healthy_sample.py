import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock,patch
from uuid import UUID
from guardian.healthy_sample import collect,library_page
from guardian.evidence import EvidenceError

UID=str(UUID(int=5))
OWNER={"virtual_id":UID,"status":"matched","instance":"Radarr HD","owner_id":1,"file_id":2,"episodes":[],"monitored":True,"release_date":"2000-01-01"}

class HealthySampleTests(unittest.TestCase):
    def test_explicit_state_owner_and_rotation(self):
        api=Mock()
        api.virtual_file.return_value={"entry":{"item_id":UID,"kind":"file","state":"healthy","size":100},"checks":[]}
        with patch("guardian.healthy_sample.library_page",return_value=([{"virtual_id":UID,"name":"Fixture.mkv"}],13,12)), patch("guardian.healthy_sample.collect_ownership",return_value=({"owners":[OWNER]},"complete",None)):
            result=collect(api,[],12)
        self.assertTrue(result["complete_sample"])
        self.assertEqual(result["confirmed_wanted_healthy"],1)
        self.assertEqual(result["age_bands"],{"mature":1})
        self.assertEqual(result["next_offset"],0)
        self.assertFalse(result["full_library_coverage"])
        self.assertEqual(result["items"][0]["rarity"],"unknown")
        api.virtual_files.assert_not_called()
        api.virtual_file.assert_called_once_with(UID)

    def test_nonhealthy_is_valid_sample_but_not_healthy_candidate(self):
        api=Mock()
        api.virtual_file.return_value={"entry":{"item_id":UID,"kind":"file","state":"degraded","size":100},"checks":[]}
        with patch("guardian.healthy_sample.library_page",return_value=([{"virtual_id":UID,"name":"Fixture.mkv"}],1,0)), patch("guardian.healthy_sample.collect_ownership",return_value=({"owners":[OWNER]},"complete",None)):
            result=collect(api,[],0)
        self.assertTrue(result["complete_sample"])
        self.assertEqual(result["confirmed_wanted_healthy"],0)
        self.assertEqual(result["items"][0]["state"],"degraded")

    def test_library_first_deduplicates_interleaves_and_ignores_nonvirtual(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            instances=[]
            for n in range(3):
                folder=root/str(n)
                folder.mkdir()
                uid=str(UUID(int=n+1))
                def target(uid):
                    return "/media/source/.ids/"+"/".join(uid[:5])+"/"+uid
                (folder/"video.mkv").symlink_to(target(uid))
                (folder/"duplicate.mkv").symlink_to(target(uid))
                (folder/"other.mkv").symlink_to("/wrong/"+uid)
                (folder/"physical.mkv").write_bytes(b"fixture")
                instances.append(({"root":str(folder)},Mock()))
            rows,total,offset=library_page(instances,99)
            self.assertEqual((total,offset),(3,0))
            self.assertEqual([r["virtual_id"] for r in rows],[str(UUID(int=n+1)) for n in range(3)])
            with self.assertRaises(EvidenceError):
                library_page(instances,-1)
