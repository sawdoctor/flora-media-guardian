"""Local historical receipts for display only. Never used by collectors or planning."""
from datetime import datetime, timezone
from html import escape
import json
import os
import re
import stat
import time
from uuid import UUID


LIMIT = 65536
VERSION = "guardian-copy-history-v1"


def require(ok):
    if not ok:
        raise ValueError("Invalid copy history")


def fields(obj, keys):
    require(type(obj) is dict and set(obj) == set(keys.split()))


def unique(pairs):
    obj = dict(pairs)
    require(len(obj) == len(pairs))
    return obj


def parse(raw, now_ms):
    """Check consistency, not authenticity. Reject the entire snapshot on any error."""
    require(len(raw) <= LIMIT)
    obj = json.loads(raw.decode("utf-8"), object_pairs_hook=unique)
    fields(obj, "format copies")
    copies = obj["copies"]
    require(obj["format"] == VERSION and type(copies) is list and 1 <= len(copies) <= 32)
    seen = set()
    for item in copies:
        observed = type(item) is dict and "plex_access" in item
        fields(item, "label virtual_id bytes sha256 decode storage playback" + (" plex_access" if observed else ""))
        name = item["label"]
        require(isinstance(name, str) and name.isprintable() and name.strip() == name
                and 1 <= len(name) <= 160 and "/" not in name and "\\" not in name)
        uid = item["virtual_id"]
        require(type(uid) is str and len(uid) == 36 and uid not in seen)
        parsed = UUID(uid)
        require(parsed.int and str(parsed) == uid)
        seen.add(uid)
        size, digest = item["bytes"], item["sha256"]
        require(type(size) is int and 0 < size < 2**63)
        require(type(digest) is str and re.fullmatch("[0-9a-f]{64}", digest))
        previous = 0
        for kind, extra in (("decode", "audio video timelines"), ("storage", "reopened"),
                            ("playback", "kind")):
            event = item[kind]
            if kind == "playback" and event is None:
                continue
            fields(event, "virtual_id bytes sha256 recorded_ms " + extra)
            require(event["virtual_id"] == uid and event["sha256"] == digest and
                    type(event["bytes"]) is int and event["bytes"] == size)
            when = event["recorded_ms"]
            require(type(when) is int and previous < when <= now_ms)
            previous = when
            if kind == "playback":
                require(event["kind"] == "operator-reported-plex")
            else:
                require(all(event[key] is True for key in extra.split()))
        if observed:
            access = item["plex_access"]
            fields(access, "virtual_id bytes sha256 recorded_ms kind")
            require(access["kind"] == "plex-descriptor-positive-offset"
                    and access["virtual_id"] == uid and access["sha256"] == digest
                    and type(access["bytes"]) is int and access["bytes"] == size
                    and type(access["recorded_ms"]) is int
                    and item["storage"]["recorded_ms"] < access["recorded_ms"] <= now_ms)
    return sorted(copies, key=lambda c: c["storage"]["recorded_ms"], reverse=True)


def load(path, parser=parse):
    """Optional private file. A rejected snapshot must not take down monitoring."""
    try:
        info = path.lstat()
    except FileNotFoundError:
        return []
    except OSError:
        return None
    try:
        require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and info.st_uid == os.getuid()
                and not info.st_mode & 0o077 and 0 < info.st_size <= LIMIT)
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as src:
            require(os.path.samestat(info, os.fstat(fd)))
            raw = src.read(LIMIT + 1)
            end = os.fstat(fd)
            require(len(raw) == info.st_size and info.st_ctime_ns == end.st_ctime_ns
                    and os.path.samestat(end, path.lstat()))
        return parser(raw, time.time_ns() // 1_000_000)
    except (ValueError, OSError, RecursionError):
        return None


def preferences(path):
    from .preferences import validate
    return load(path, lambda raw, now: validate(json.loads(raw.decode("utf-8"), object_pairs_hook=unique)))


def stamp(event):
    return datetime.fromtimestamp(event["recorded_ms"] / 1000, timezone.utc).strftime("%d %b %Y %H:%M UTC")


def panel(copies, query=""):
    if copies is None:
        return '<p class="notice">Copy history unavailable. Check the private receipt file and its permissions.</p>'
    if not copies:
        return ""
    found = [c for c in copies if query.casefold() in (c["label"] + " " + c["virtual_id"]).casefold()]
    content = ['<section class="panel" id="copies"><div class="section-title">'
               '<h2>Preserved copies</h2><span class="version">Local records · '
               + str(len(found)) + ' of ' + str(len(copies)) + '</span></div>']
    if not found:
        content.append('<p class="source">No saved copies match this search.</p>')
    for item in found:
        access = item.get("plex_access")
        note = ('<div>Plex opened this copy<small>Positive file position · ' + stamp(access) +
                '</small></div>') if access else ""
        playback = item["playback"]
        content.append('<article class="copy-entry"><strong>' + escape(item["label"]) +
                       f'</strong> · {item["bytes"] / 2**20:,.1f} MiB'
                       '<div class="copy-facts"><div>Audio and video decoded'
                       '<small>Timelines matched · ' + stamp(item["decode"]) + '</small></div>'
                       '<div>Stored copy reopened<small>SHA-256 matched · ' +
                       stamp(item["storage"]) + '</small></div>' + note + '<div>' +
                       ('Plex playback reported<small>Operator report logged · ' +
                        stamp(playback) + '</small>' if playback else 'Playback unconfirmed') +
                       '</div></div></article>')
    if found:
        content.append('<p class="source">Historical checks from a private file. Guardian has not checked '
                       'current availability, library routing or parity. A file position cannot confirm picture or sound. Playback reports are manual.</p>')
    return "".join(content) + "</section>"


def example(now_ms):
    base = dict(virtual_id=str(UUID(int=501)), bytes=286261248, sha256="a" * 64)
    row = dict(base, label="Moon Harbour S01E02",
               decode=dict(base, recorded_ms=now_ms-7200000, audio=True, video=True, timelines=True),
               storage=dict(base, recorded_ms=now_ms-3600000, reopened=True),
               playback=dict(base, recorded_ms=now_ms-600000, kind="operator-reported-plex"))
    return {"format": VERSION, "copies": [row]}
