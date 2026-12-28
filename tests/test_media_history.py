import unittest
from guardian.media_history import anchored,history_for,review
from guardian.evidence import EvidenceError

NOW=1800000000000
A="00000000-0000-4000-8000-000000000001"
B="00000000-0000-4000-8000-000000000002"
C="00000000-0000-4000-8000-000000000003"

def owner(uid,**kw):
    return dict({"virtual_id":uid,"status":"matched","instance":"Radarr HD",
                 "owner_id":1,"file_id":1,"episodes":[],"external_catalog_id":123,"monitored":True},**kw)

class HistoryTests(unittest.TestCase):
    def test_exact_identity_across_revisions_not_quality_or_external_id(self):
        reports=[{"observed_at_ms":NOW-1000,"owners":[owner(B,file_id=2),owner(C,instance="Radarr 4K")]}]
        checks=lambda uid:[{"at_ms":NOW-2000,"result":"missing"},
                           {"at_ms":NOW-2000,"result":"damaged"},
                           {"at_ms":NOW-3000,"result":"missing","replacement_check":"failed"}]
        r=history_for(A,[owner(A)],reports,checks,NOW)
        self.assertEqual((r["revisions_examined"],r["adverse_checks"],r["affected_revisions"]),(2,2,2))
        reports.append({"observed_at_ms":NOW-500,"owners":[owner(B,external_catalog_id=999)]})
        self.assertEqual(history_for(A,[owner(A)],reports,checks,NOW)["revisions_examined"],1)
        self.assertIsNone(anchored([owner(A,external_catalog_id=None)]))
        self.assertIsNone(anchored([owner(A),dict(owner(A),status="link_only")]))

    def test_prioritize_mature_and_repeated_but_no_search(self):
        sample={"complete_sample":True,"sampling_basis":"library-links-v1","observed_at_ms":NOW,
                "ownership":{"owners":[owner(A),owner(B,owner_id=2)]},
                "items":[{"virtual_id":A,"name":"Old","owner_confirmed":True,"monitored":True,"state":"healthy","release_age":{"age_band":"mature"}},
                         {"virtual_id":B,"name":"New","owner_confirmed":True,"monitored":True,"state":"healthy","release_age":{"age_band":"new"}}]}
        result=review(sample,[],lambda _:[],NOW)
        self.assertEqual([x["priority"] for x in result],["review","defer"])
        self.assertTrue(all(not x["search_authorized"] for x in result))
        result=review(sample,[],lambda uid:[{"at_ms":NOW-1000,"result":"missing"},{"at_ms":NOW-2000,"result":"degraded"}] if uid==B else [],NOW)
        self.assertEqual(result[0]["virtual_id"],B)
        self.assertEqual(result[0]["priority"],"high")
        with self.assertRaises(EvidenceError):
            review(sample,[],lambda _:[],NOW+1800001)
