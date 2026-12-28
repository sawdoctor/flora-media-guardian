"""Stable local Arr media identities, separate from a virtual/file revision."""
import hashlib
import json

from .evidence import EvidenceError, positive_id

def media_key(owner):
    """Stable within one Arr catalogue; never equate separate installations or quality libraries."""
    if not isinstance(owner, dict):
        raise EvidenceError("Require exact Arr owner identity")
    instance=owner.get("instance")
    if instance not in ("Radarr HD","Radarr 4K","Sonarr"):
        raise EvidenceError("Unknown Arr instance")
    owner_id=positive_id(owner.get("owner_id"))
    episodes=owner.get("episode_ids")
    if not isinstance(episodes,list) or any(type(e) is not int or e<=0 for e in episodes):
        raise EvidenceError("Invalid episode membership")
    if len(set(episodes))!=len(episodes) or (instance=="Sonarr")!=bool(episodes):
        raise EvidenceError("Require exact episode membership")
    identity={"scope":"library","instance":instance,"owner_id":owner_id,"episode_ids":sorted(episodes)}
    return hashlib.sha256(json.dumps(identity,sort_keys=True,separators=(",",":")).encode()).hexdigest()
