"""Local administration only. No HTTP endpoint, network listener or Docker access."""
import argparse
from contextlib import contextmanager
import fcntl
import getpass
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import stat
import sys
import tempfile
import time
import warnings

sys.path.insert(0, str(Path(__file__).resolve().parent))
from guardian import copy_history


def check(ok, message):
    if not ok:
        raise ValueError(message)


@contextmanager
def locked(root):
    check(root.is_absolute() and root.resolve(strict=True) == root, "Use an absolute private directory")
    fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        info = os.fstat(fd)
        check(info.st_uid == os.getuid() and not info.st_mode & 0o077, "Use a directory owned by you with mode 0700")
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield fd
    finally:
        os.close(fd)


def identity(info):
    return info.st_dev, info.st_ino, info.st_ctime_ns, info.st_mtime_ns, info.st_size


def replace(path, directory, expected, content):
    check(os.path.samestat(os.fstat(directory), path.parent.lstat()), "Directory changed")
    with tempfile.TemporaryDirectory(dir=path.parent) as temp:
        candidate = Path(temp)/"new"
        with candidate.open("xb") as f:
            os.fchmod(f.fileno(), 0o600)
            f.write(content)
            f.flush()
            os.fsync(f.fileno())
        check(identity(path.lstat()) == expected, "Concurrent change, leaving current record alone")
        os.replace(candidate, path)
        os.fsync(directory)


def password(root):
    check(sys.stdin.isatty() and sys.stderr.isatty(), "Use a private terminal")
    path = root/"password"
    with locked(root) as directory, warnings.catch_warnings():
        warnings.simplefilter("error", getpass.GetPassWarning)
        info = path.lstat()
        check(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and info.st_uid == os.getuid()
              and not info.st_mode & 0o077 and info.st_size <= 1024, "Check password permissions")
        old = path.read_bytes().strip()
        check(hmac.compare_digest(old, getpass.getpass("Current password: ").encode()), "Incorrect password")
        new = getpass.getpass("New password (24–100 letters, digits, _ or -): ")
        check(re.fullmatch(r"[a-zA-Z0-9_-]{24,100}", new) and new.encode() != old, "Invalid or unchanged password")
        check(hmac.compare_digest(new.encode(), getpass.getpass("Repeat new password: ").encode()), "Passwords differ")
        replace(path, directory, identity(info), new.encode()+b"\n")
    print("Password file updated. Restart the configured monitor to use it.")


def plex_identity(process):
    name = Path(os.readlink(process/"exe")).name
    check(name in ("Plex Media Server", "Plex Transcoder"), "Select a running Plex server or transcoder PID")
    return process.stat().st_ino, (process/"stat").read_text().rsplit(")", 1)[1].split()[19], name


def positions(process, source):
    result = []
    for fd in (process/"fd").iterdir():
        try:
            if not os.path.samestat(fd.stat(), source):
                continue
            with (process/"fdinfo"/fd.name).open("rb") as stream:
                values = dict(line.split(b":", 1) for line in stream.read(512).splitlines() if b":" in line)
            if (int(values[b"flags"], 8) & os.O_ACCMODE == os.O_RDONLY
                    and os.path.samestat(fd.stat(), source)):
                result.append(int(values[b"pos"]))
        except (ProcessLookupError, FileNotFoundError):
            continue
    return result


def wait_for_access(process, source):
    token = plex_identity(process)
    check(not positions(process, source), "File already open. No new observation recorded")
    print("READY for up to five minutes. File access alone cannot confirm playback.", flush=True)
    deadline = time.monotonic()+300
    while time.monotonic() < deadline:
        offsets = positions(process, source)
        check(plex_identity(process) == token, "Process changed")
        if any(0 < n <= source.st_size for n in offsets):
            return time.time_ns()//1_000_000
        time.sleep(0.4)
    raise ValueError("No positive position observed")


def observe(root, uid, file, pid):
    path = root/"copy-history.json"
    check(pid > 1 and file.is_absolute() and file.resolve(strict=True) == file, "Check file and PID")
    with locked(root) as directory:
        previous = identity(path.lstat())
        copies = copy_history.load(path)
        check(copies, "Missing or rejected copy history")
        row = next((r for r in copies if r["virtual_id"] == uid), None)
        check(row and "plex_access" not in row, "No matching unobserved copy")
        check(stat.S_ISREG(file.lstat().st_mode), "Select a stored regular file")
        with os.fdopen(os.open(file, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as src:
            start = os.fstat(src.fileno())
            check(stat.S_ISREG(start.st_mode) and start.st_size == row["bytes"] and
                  hashlib.file_digest(src, "sha256").hexdigest() == row["sha256"], "Different file")
            check(identity(start) == identity(os.fstat(src.fileno())), "Copy changed")
            when = wait_for_access(Path("/proc")/str(pid), start)
            check(identity(start) == identity(os.fstat(src.fileno())) == identity(file.lstat()), "Copy changed")
            row["plex_access"] = dict(kind="plex-descriptor-positive-offset", recorded_ms=when,
                                      virtual_id=uid, bytes=start.st_size, sha256=row["sha256"])
            raw = json.dumps(dict(format=copy_history.VERSION, copies=copies), ensure_ascii=False,
                             separators=(",", ":")).encode()
            check(copy_history.parse(raw, time.time_ns()//1_000_000) == copies, "Invalid observation")
            replace(path, directory, previous, raw)
    print("Plex file access recorded. Picture and sound still require human confirmation.")


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    options = parser.add_subparsers(required=True, dest="command")
    options.add_parser("password")
    monitor = options.add_parser("observe-plex")
    monitor.add_argument("uuid")
    monitor.add_argument("file", type=Path)
    monitor.add_argument("pid", type=int)
    args = parser.parse_args()
    check(os.getuid() != 0, "Run as the configuration owner without sudo")
    if args.command == "password":
        password(Path.cwd()/"private")
    else:
        observe(Path(os.environ.get("GUARDIAN_RECORDS", Path.cwd()/"private")), args.uuid, args.file, args.pid)


if __name__ == "__main__":
    try:
        main()
    except (KeyboardInterrupt, EOFError, getpass.GetPassWarning):
        sys.exit("Stopped. Check local state before trying again.")
    except (OSError, ValueError, KeyError, IndexError) as exc:
        sys.exit("Stopped. " + (str(exc) if type(exc) is ValueError else type(exc).__name__))
