"""Loopback by default with optional LAN HTTPS. Live collection requires an explicit configuration."""
from functools import partial
import fcntl
import os
from pathlib import Path
import stat
import threading
import time
from . import state, demo, web
from .collector import HEALTH, due, poll
from .nas_uu import UUClient
from .probe import MetadataClient, ArrClient

LABELS = {"Radarr HD": "radarr", "Radarr 4K": "radarr", "Sonarr": "sonarr"}


def private_file(path):
    info = path.lstat()
    if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
            or info.st_nlink != 1 or info.st_mode & 0o077 or info.st_size > 65536):
        raise ValueError("Check file permissions")
    return path.read_text(encoding="utf-8").strip()


def absolute(value):
    p = Path(value)
    if not p.is_absolute() or p == Path("/") or ".." in p.parts or str(p) != value:
        raise ValueError("Use a dedicated absolute path")
    return p


def endpoint(client, settings):
    origin, key = settings["origin"], settings["key"]
    if (not key or not key.isascii() or not key.isprintable() or key.strip() != key
            or len(key) > 4096 or key.startswith("REPLACE")):
        raise ValueError("Invalid key")
    return client(origin, key)


def sources(config, directory):
    allowed = {"infinidysk", "libraries", "sample", "uu", "interval", "par2"}
    if not isinstance(config, dict) or set(config) - allowed:
        raise ValueError("Unknown settings")
    interval = config.get("interval", 300)
    sample = config.get("sample", False)
    if type(interval) is not int or not 300 <= interval <= 86400 or type(sample) is not bool:
        raise ValueError("Invalid interval or sample flag")
    api = endpoint(MetadataClient, config["infinidysk"])
    libraries, names, roots = [], set(), []
    for item in config.get("libraries", []):
        name = item["instance"]
        if name not in LABELS or name in names:
            raise ValueError("Unknown or duplicate library")
        names.add(name)
        root = absolute(item["host_root"])
        if (root.resolve(strict=True) != root or not root.is_dir()
                or any(root.is_relative_to(r) or r.is_relative_to(root) for r in [*roots, directory])):
            raise ValueError("Check for missing, redirected or overlapping paths")
        roots.append(root)
        cfg = dict(instance=name, service=LABELS[name], root=str(absolute(item["root"])),
                   host_root=str(root), mount=str(absolute(item["mount"])))
        client = endpoint(ArrClient, item)
        libraries.append((cfg, lambda client=client: client))
    par2 = config.get("par2", False)
    if type(par2) is not bool or (par2 and not libraries):
        raise ValueError("PAR2 monitoring requires a boolean setting and a library")
    if sample and not libraries:
        raise ValueError("Sampling requires a library")
    uu = endpoint(UUClient, config["uu"]) if "uu" in config else None
    return partial(poll, directory, api, libraries, sample, uu, par2=par2), interval


def serve(directory, password, port, settings=None, *, access=None, copies=(), records=None):
    if os.getuid() == 0:
        raise ValueError("Use an unprivileged user")
    directory = absolute(str(directory))
    if directory.resolve(strict=True) != directory:
        raise ValueError("Use a dedicated directory")
    info = directory.stat()
    if info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise ValueError("Use a private state directory")
    state.check_files(state.state_path(directory))
    with web.server(directory, port, password, access=access, copies=copies, records=records if settings is not None else None) as http:
        # The application's private parent directory excludes duplicate collectors.
        fd = os.open(directory.parent if settings is not None else directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        stop = threading.Event()
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            if settings is None:
                demo.seed(directory)
            else:
                collect, interval = sources(settings, directory)
                if state.state_path(directory).exists():
                    with state.reader(directory) as db:
                        if state.overview(db)["dataset"] != "nas":
                            raise ValueError("Refusing to mix demo and live state")
                def loop():
                    while not stop.is_set():
                        try:
                            if due(directory, HEALTH, interval * 10**9):
                                collect()
                        except Exception as exc:
                            print("Collection paused", type(exc).__name__, flush=True)
                        stop.wait(interval)
                threading.Thread(target=loop, daemon=True).start()
            protocol = "https" if access is not None else "http"
            print(f"Guardian listening at {protocol}://{http.server_address[0]}:{port}/dashboard", flush=True)
            http.serve_forever()
        finally:
            stop.set()
            os.close(fd)
