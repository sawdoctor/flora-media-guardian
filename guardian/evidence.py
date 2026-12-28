"""Interpret upstream metadata. No file or network operations belong here."""

from pathlib import PurePosixPath
from uuid import UUID

STATES = {"unchecked", "healthy", "degraded", "suspect", "repairing", "hidden",
          "action_needed", "ignored"}
CHECK_RESULTS = {"healthy", "missing", "degraded", "inconclusive", "damaged"}
REPAIR_OUTCOMES = {"none", "replacement_requested", "replaced", "action_needed", "deleted"}


class EvidenceError(ValueError):
    """The observation is incomplete or inconsistent."""


def positive_id(value):
    if type(value) is not int or value < 1:
        raise EvidenceError("Expected a positive integer ID")
    return value


def exact_item_id(target, mount):
    """Accept the direct, sharded .ids spelling produced by InfiniDysk v2.0.0."""
    try:
        item = str(UUID(PurePosixPath(target).name))
    except (ValueError, TypeError):
        return None
    expected = PurePosixPath(mount, ".ids", *item[:5], item)
    return item if str(expected) == target else None


def arr_entry(service, instance, resource):
    if service not in {"radarr", "sonarr"} or not isinstance(instance, str) or not instance.strip():
        raise EvidenceError("Invalid Arr instance")
    owner_field = "movieId" if service == "radarr" else "seriesId"
    path = resource.get("path")
    if not isinstance(path, str) or not path.startswith("/") or ".." in PurePosixPath(path).parts:
        raise EvidenceError("Arr returned an invalid library path")
    return {"instance": instance, "service": service,
            "owner_id": positive_id(resource.get(owner_field)),
            "file_id": positive_id(resource.get("id")), "path": path}


def episode_members(arr, records):
    if not isinstance(records, list) or not records:
        raise EvidenceError("Sonarr returned no episode membership for this file")
    members = {}
    for record in records:
        if (not isinstance(record, dict) or positive_id(record.get("seriesId")) != arr["owner_id"]
                or positive_id(record.get("episodeFileId")) != arr["file_id"]
                or record.get("hasFile", True) is not True):
            raise EvidenceError("Sonarr episode membership disagrees with the file or series")
        episode_id = positive_id(record.get("id"))
        season, number = record.get("seasonNumber"), record.get("episodeNumber")
        if type(season) is not int or season < 0 or type(number) is not int or number < 0:
            raise EvidenceError("Sonarr returned an invalid season or episode number")
        member = {"episode_id": episode_id, "season_number": season, "episode_number": number}
        if episode_id in members and members[episode_id] != member:
            raise EvidenceError("Sonarr returned conflicting records for one episode ID")
        members[episode_id] = member
    return sorted(members.values(), key=lambda m: (m["season_number"], m["episode_number"], m["episode_id"]))


def unconfirmed(arr, note=None):
    return {**arr, "link_target": None, "virtual_id": None,
            "mapping": "unconfirmed", "source_state": "unknown", "freshness": "unknown",
            "last_check_ms": None, "checks": [], "backup_status": "unknown",
            "candidate_reasons": [], "observation_note": note}


def check_event(check, now_ms):
    at, result = check.get("created_at"), check.get("result")
    if type(at) is not int or not 0 < at <= now_ms or not isinstance(result, str) or result not in CHECK_RESULTS:
        raise EvidenceError("Incomplete check history")
    repair = check.get("repair")
    if not isinstance(repair, str) or repair not in REPAIR_OUTCOMES:
        repair = None
    event = {"at_ms": at, "result": result, "repair": repair}
    # v2.1.0 records successor verdicts on the predecessor, alongside ordinary
    # import notices with the same repair enum. Only accept its tagged, explicit wording.
    message = check.get("message")
    if repair == "replaced" and isinstance(message, str) and message.startswith("The replacement /content/"):
        verdicts = {"healthy": (" passed its sampled health check", "sample_passed"),
                    "degraded": (" passed its sampled health check with playable damage", "playable_damage"),
                    "missing": (" failed its health check", "failed"),
                    "damaged": (" failed its health check", "failed")}
        if result in verdicts:
            ending, label = verdicts[result]
            if message.endswith(ending):
                event["replacement_check"] = label
    return event


