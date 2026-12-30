"""Fictional, offline observations. No files or API keys are required."""
from time import time_ns
from uuid import UUID
from . import state, protection
from .evidence import STATES


def seed(directory):
    path = state.state_path(directory)
    stamp = time_ns() // 1_000_000
    items = [{"virtual_id":str(UUID(int=n)), "name":name, "bytes":n*1240000000}
             for n, name in enumerate(("Orchard of Stars (2031).mkv", "Tidewatch S01E04.mkv",
                                       "Cloud Station S02E03.mkv", "The Copper Comet (2033).mkv"), 1)]
    def write(mode, report, **fields):
        state.save_run(path, dict(mode=mode, instance="demo", **fields), time_ns(),
                       "complete", dict(observed_at_ms=stamp, **report))
    checks = [dict(virtual_id=items[i]["virtual_id"], result="missing", at_ms=stamp-j*3600000,
                   repair="none", in_library=i==0) for i in [0,1] for j in [1,9,20]]
    counts = dict.fromkeys(STATES, 0)
    counts.update(healthy=1638, action_needed=2, degraded=2, ignored=74)
    health = dict(mode="infinidysk-health", version="2.4.0", counts=counts, recent_checks=checks,
          history_complete=True, attention=dict(total=2, complete=True, in_progress=0,
          files=[dict(row, reason="other_upstream_reason", last_request=None) for row in items[:2]]))
    write("health", health, attention="auto")
    inventory = dict(mode="virtual-inventory", reconciliation="agrees",
          listings=[dict(filter="degraded", total=2, observed=2, pages=1, complete=True)],
          items=[dict(row, state="degraded") for row in items[2:]])
    write("virtual-inventory", inventory, state="degraded")
    owners = [dict(virtual_id=items[i]["virtual_id"], instance=label, owner_id=i+1, file_id=i+10,
                   title=title, status="matched", monitored=True, episodes=[])
              for i, label, title in [(0,"Radarr HD","Orchard of Stars"),(3,"Radarr 4K","The Copper Comet")]]
    uid = items[3]["virtual_id"]
    links = {item["virtual_id"]: flags for item, flags in zip(
        items, ([1, 0, 0], [0, 0, 0], [0, 0, 2], [0, 1, 0]), strict=True)}
    par2 = dict(version=1, observed_at_ms=stamp, bucket="Optional S3 storage disabled",
                files={uid: dict(enabled="yes", status="No coverage reported", details=[],
                                 repair="no record", verification="no record")})
    write("ownership", dict(link_snapshot=links, inventory_key=protection.identity(health, inventory)[1],
          ambiguous=[items[2]["virtual_id"]], par2_evidence=par2, mode="ownership", targets=[r["virtual_id"] for r in items],
          owners=owners, instances=[dict(instance=label, status="complete", entries_examined=n, note=None)
                                   for label,n in [("Radarr HD",305),("Radarr 4K",170),("Sonarr",1650)]]))
