"""Sanitized InfiniDysk PAR2 observations. Never save paths, raw errors or bucket settings."""
from collections import Counter
from datetime import datetime, timezone
import re
import time
from uuid import UUID

from .virtual_inventory import virtual_entry

ISSUES = ("bucket_detached", "bucket_off", "bucket_unavailable", "copy_failed",
          "conflicting_repairs", "unknown_mapping")
FIELDS = ("local_only", "both", "bucket_only", "detached", "failed",
          "unknown_articles", "posted_files_without_set")


def positive(value):
    return type(value) is int and 0 < value < 2**63


def flag(value):
    if type(value) is not bool:
        raise ValueError()
    return "yes" if value else "no"


def count(value):
    if type(value) is not int or not 0 <= value < 2**64:
        raise ValueError()
    return value


def stamp(value):
    if value is not None and not positive(value):
        raise ValueError()
    return value is not None


def bucket(data):
    if data is None:
        return "Bucket status unavailable (HTTP 404)"
    try:
        connection = data["connection"]
        name = connection["state"]
        if name not in ("disabled", "off", "unbound", "reconnect", "connecting",
                        "ready", "unavailable", "mismatch"):
            raise ValueError()
        if name == "disabled" and data["read_problem"] is None and data["needs_write_test"] is False:
            return "Optional S3 storage disabled"
        result = "Bucket connection " + name
        if name == "ready":
            result += " · uploads enabled " + flag(connection["uploads"])
        if name == "off":
            result += " · bound " + flag(connection["bound"])
        return (result + " · read problem reported " + flag(data["read_problem"] is not None)
                + " · needs write test " + flag(data["needs_write_test"]))
    except (TypeError, KeyError, ValueError):
        return "Bucket status unknown (unexpected format)"


def coverage(data):
    mapping = data["mapping"]
    if mapping == "unknown":
        return ["Coverage mapping unknown · counts withheld"]
    if mapping not in ("complete", "partial"):
        raise ValueError()
    local, both, remote, detached, failed, unknown, no_set = [count(data[k]) for k in FIELDS]
    dependency = flag(data["depends_on_bucket"])
    if data["depends_on_bucket"] != (remote + detached > 0) or (mapping == "complete") != (unknown == 0):
        raise ValueError()
    if mapping == "partial" and dependency == "no":
        dependency = "unknown (none reported for mapped articles)"
    checked = stamp(data["last_verified_at"])
    issues, sets = data["issues"], data["sets"]
    if type(issues) is not list or any(i not in ISSUES for i in issues) or type(sets) is not list:
        raise ValueError()
    indices = Counter()
    packets = target = dated = 0
    for item in sets:
        if item["index"] not in ("saved", "elsewhere", "missing"):
            raise ValueError()
        indices[item["index"]] += 1
        dated += stamp(item["index_verified_at"])
        packets += count(item["recovery_packets"])
        target += count(item["recovery_target"])
    return [
        f"Depends on bucket · {dependency} · article check timestamp recorded · {flag(checked)}",
        f"Articles · local only {local} · both {both} · bucket only {remote} · detached {detached} "
        f"· failed {failed} · unknown {unknown}",
        f"Sets {len(sets)} · index saved {indices['saved']} · elsewhere {indices['elsewhere']} "
        f"· missing {indices['missing']} · dated {dated} · packets {packets} · sum of limits {target} "
        f"· posted files without set {no_set}",
        "Issues · " + (", ".join(i for i in ISSUES if i in issues) or "none reported"),
    ]


STATES = ('queued', 'running', 'available', 'verified', 'repaired', 'deferred',
          'damaged', 'failed', 'unavailable', 'cancelled')


def failure(job):
    """Match fixed 2.4.0 worker errors. Never retain upstream messages."""
    reason = job.get('reason')
    if not isinstance(reason, str) or not reason.startswith('Retry limit reached: '):
        return 'cause not classified'
    value = reason.removeprefix('Retry limit reached: ')
    exact = {
        'repair time limit reached': 'repair time limit',
        'no attempt could finish': 'attempts did not finish',
        'source resolution cancelled': 'source resolution cancelled',
        'source changed during repair: another article became unavailable': 'article lost during reconstruction',
        'source changed during repair: an article disappeared during final verification': 'article lost during verification',
        'repair stopped before saving articles': 'stopped before saving articles',
        'repair stopped before staging': 'stopped before staging',
    }
    for prefix, label in (
        ('source provider read failed', 'provider read failure'),
        ('source changed during repair', 'source changed during repair'),
        ('source resolution worker failed', 'source resolution worker failed'),
    ):
        if value == prefix or value.startswith(prefix + ': '):
            return exact.get(value, label)
    return exact.get(value, 'cause not classified')


def job_view(job, uid, verify, now):
    if job is None:
        return 'no record'
    if not isinstance(job, dict) or job.get('verify_only') is not verify:
        return 'unknown record'
    if job.get('item_id') is not None and job['item_id'] != uid:
        return 'file identity differs'
    if job.get('state') not in STATES:
        return 'unrecognised state'
    result = job['state']
    attempts = job.get('attempts')
    if type(attempts) is int and 0 <= attempts < 2**31:
        result += f' · {attempts} attempt' + ('' if attempts == 1 else 's')
    date = job.get('updated_at')
    if type(date) is int and 946684800000 <= date <= now:
        result += ' · ' + datetime.fromtimestamp(date/1000, timezone.utc).strftime('%d %b %Y %H:%M UTC')
    if verify and job.get('item_id') is None:
        return 'verification file ID unavailable'
    if job['state'] == 'failed':
        result += ' · ' + failure(job)
    return result


def view(data, uid, now):
    out = dict(enabled='unknown', status='Status unavailable', details=[], repair='unknown', verification='unknown')
    if data is None:
        out['status'] = 'Status unavailable (HTTP 404)'
        return out
    if not isinstance(data, dict):
        return out
    for field in ('repair', 'verification'):
        if field in data:
            out[field] = job_view(data[field], uid, field == 'verification', now)
    try:
        out['enabled'] = flag(data['enabled'])
        flag(data['refresh_pending'])
        pending = any(isinstance(data.get(k), dict) and data[k].get('refresh_pending') is True
                      for k in ('repair', 'verification'))
        if data['refresh_pending'] or pending:
            out['status'] = 'Refresh pending'
        elif 'coverage' not in data:
            out['status'] = 'Coverage field missing'
        elif data['coverage'] is None:
            out['status'] = 'No coverage reported'
        else:
            c = data['coverage']
            details = coverage(c)
            out['status'] = {'complete':'Complete article mapping','partial':'Partial article mapping',
                             'unknown':'Article mapping unknown'}[c['mapping']]
            out['details'] = [s.strip() for s in details]
    except (KeyError, ValueError, TypeError):
        out['status'] = 'Coverage format unknown'
    return out


def supported(version):
    if not isinstance(version, str):
        return False
    match = re.fullmatch(r"v?2\.([0-9]{1,4})\.[0-9]{1,6}(?:\+[a-zA-Z0-9.-]+)?", version)
    return bool(match and int(match[1]) >= 4)


def observe(api, selected, version):
    """At most eight local GETs. No fallback probe, media read, job or retry."""
    if not 0 < len(selected) <= 3 or not supported(version) or api.server_version() != version:
        return None
    ids = [r['virtual_id'] for r in selected]
    if len(set(ids)) != len(ids) or any(str(UUID(uid)) != uid for uid in ids):
        return None

    for item in selected:
        row = virtual_entry(api.virtual_file(item['virtual_id'])['entry'], 'degraded')
        if any(row[k] != item[k] for k in ('virtual_id', 'name', 'bytes', 'state')):
            return None
    result = {'version': 1, 'observed_at_ms': time.time_ns() // 1_000_000,
              'bucket': bucket(api.par2_bucket()), 'files': {}}
    for uid in ids:
        result['files'][uid] = view(api.par2_file(uid), uid, time.time_ns() // 1_000_000)
    return result
