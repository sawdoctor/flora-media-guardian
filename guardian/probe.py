"""Monitor metadata reads. Fixed GET routes, local origins, link metadata only."""

import http.client
import json
import os
import re
import stat
import time
from pathlib import Path
from urllib.parse import urlencode, urlsplit
from uuid import UUID

from .evidence import EvidenceError, positive_id

MAX_BODY = 2 * 1024 * 1024


def local_origin(value):
    """Allow explicit loopback or private IPv4 endpoints. No DNS or redirects."""
    from ipaddress import IPv4Address, IPv4Network
    url = urlsplit(value)
    if (url.scheme not in ("http", "https") or not url.port or
            value != f"{url.scheme}://{url.hostname}:{url.port}"):
        raise EvidenceError("Expected a numeric HTTP(S) origin with an explicit port")
    ip = IPv4Address(url.hostname)
    if not any(ip in IPv4Network(prefix) for prefix in
               ("127.0.0.0/8", "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")):
        raise EvidenceError("Expected a local service address")
    return url


class MetadataClient:
    def __init__(self, origin, api_key):
        self.origin = local_origin(origin)
        self.api_key = api_key
        self.blocked_until = 0

    def _get(self, path, expected_type=dict, *, max_body=MAX_BODY, optional=False):
        if time.monotonic() < self.blocked_until:
            raise EvidenceError("Service cooling down")
        # http.client neither follows redirects nor consults environment proxy settings.
        transport = http.client.HTTPSConnection if self.origin.scheme == "https" else http.client.HTTPConnection
        conn = transport(self.origin.hostname, self.origin.port, timeout=5)
        try:
            conn.request("GET", path, headers={"Accept": "application/json", "X-Api-Key": self.api_key})
            response = conn.getresponse()
            if response.status == 429:
                delay = response.getheader("Retry-After", "")
                seconds = int(delay) if re.fullmatch(r"[0-9]{1,9}", delay) else 3600
                self.blocked_until = time.monotonic() + max(seconds, 3600)
            if optional and response.status == 404:
                return None
            if response.status != 200:
                raise EvidenceError(f"Metadata endpoint returned HTTP {response.status}")
            if response.length is not None and response.length > max_body:
                raise EvidenceError("Metadata response exceeded size limit")
            body = response.read(max_body + 1)
            if len(body) > max_body:
                raise EvidenceError("Metadata response exceeded size limit")
            if response.length:
                raise EvidenceError("Metadata response ended before the declared length")
            record = json.loads(body)
            if not isinstance(record, expected_type):
                raise EvidenceError("Unexpected metadata response shape")
            return record
        finally:
            conn.close()

    def arr_file(self, service, file_id):
        route = {"radarr": "moviefile", "sonarr": "episodefile"}[service]
        return self._get(f"/api/v3/{route}/{positive_id(file_id)}")

    def virtual_file(self, item_id):
        return self._get(f"/api/v1/files/{UUID(item_id)}")

    def par2_bucket(self):
        return self._get("/api/v1/health/par2/bucket", optional=True)

    def par2_file(self, item_id):
        return self._get(f"/api/v1/files/{UUID(item_id)}/par2", optional=True)

    def server_version(self):
        value = self._get("/api/v1/status").get("version")
        if not isinstance(value, str) or not re.fullmatch(r"v?[0-9]{1,4}\.[0-9]{1,4}\.[0-9]{1,6}(?:[-+][a-zA-Z0-9.+-]{1,64})?", value):
            raise EvidenceError("Missing or unsupported InfiniDysk version label")
        return value

    def health_summary(self):
        return self._get("/api/v1/health/summary", list)

    def virtual_files(self, state, limit, offset):
        params = {"sort": "name", "order": "asc", "limit": limit, "offset": offset}
        if state is not None:
            params["state"] = state
        return self._get("/api/v1/files?" + urlencode(params))

    def health_schedule(self):
        return self._get("/api/v1/health/schedule", list)

    def recent_health(self):
        return self._get("/api/v1/health?limit=50&offset=0", list)

    def needs_action(self, offset):
        return self._get(f"/api/v1/health/action-needed?limit=50&offset={offset}")

    def episodes_for_file(self, file_id):
        return self._get(f"/api/v3/episode?episodeFileId={positive_id(file_id)}", list)

    def radarr_files(self, movie_ids):
        query = urlencode([("movieId", positive_id(movie_id)) for movie_id in movie_ids])
        return self._get(f"/api/v3/moviefile?{query}", list)

    def owner_catalog(self, service):
        route = {"radarr": "movie", "sonarr": "series"}[service]
        # Whole-library metadata only, bounded separately from single-item responses.
        return self._get(f"/api/v3/{route}", list, max_body=32 * 1024 * 1024)

    def owner_files(self, service, owner_id):
        route, key = {"radarr": ("moviefile", "movieId"),
                      "sonarr": ("episodefile", "seriesId")}[service]
        return self._get(f"/api/v3/{route}?{key}={positive_id(owner_id)}", list,
                         max_body=8 * 1024 * 1024)

def library_link(path, root):
    """Read the entry itself. Reject symlinked parent directories and root escapes."""
    root, entry = Path(root), Path(path)
    if not root.is_absolute() or root == Path("/") or ".." in root.parts:
        raise EvidenceError("Set a dedicated absolute Arr library root")
    if not entry.is_relative_to(root) or entry == root or ".." in entry.parts:
        raise EvidenceError("Arr path is outside the configured library root")
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    directory = os.open("/", flags)
    try:
        for part in entry.parent.parts[1:]:
            next_dir = os.open(part, flags, dir_fd=directory)
            os.close(directory)
            directory = next_dir
        if not stat.S_ISLNK(os.stat(entry.name, dir_fd=directory, follow_symlinks=False).st_mode):
            return None
        return os.readlink(entry.name, dir_fd=directory)
    finally:
        os.close(directory)



class ArrClient(MetadataClient):
    """Cache only within the current polling pass. Stop on the first API error."""

    def begin_window(self, budget):
        self.budget = budget
        self.catalogues = {}
        self.failed = False

    def _get(self, path, *args, **kwargs):
        if self.failed or self.budget[0] <= 0:
            raise EvidenceError("Arr reading paused")
        if path in self.catalogues:
            return self.catalogues[path]
        self.budget[0] -= 1
        try:
            result = super()._get(path, *args, **kwargs)
        except Exception:
            self.failed = True
            raise
        if path in ("/api/v3/movie", "/api/v3/series"):
            self.catalogues[path] = result
        return result
