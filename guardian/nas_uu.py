"""Optional NAS reputation observer. Fixed local inspection GET, no search or grab."""
import argparse
import http.client
import json
from pathlib import Path
import re
import time

from .evidence import EvidenceError
from .probe import MetadataClient
from .state import state_path, save_run
from .uu_evidence import snapshot, MAX_BODY

SCOPE={"mode":"uu-reputation","instance":"nas-infinidysk"}

class UUClient:
    def __init__(self, origin, key):
        if not re.fullmatch(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}",key):
            raise EvidenceError("Expected an existing UU manifest UUID")
        self._client=MetadataClient(origin,"")
        if self._client.origin.port is None:
            raise EvidenceError("Specify a verified local UU port")
        self._path=f"/stremio/{key}/newznab/api?t=uu-reputation"

    def inspect(self):
        raw=self._client._get(self._path,max_body=MAX_BODY)
        report=snapshot(raw,time.time_ns()//1000000)
        if report["source"]!="inspection-api":
            raise EvidenceError("Expected UU inspection response")
        return report

def refresh(api,path):
    started=time.time_ns()
    try:
        report=api.inspect()
        status,note="complete",None
    except (OSError,ValueError,TypeError,KeyError,OverflowError,http.client.HTTPException):
        report,status,note=None,"failed","UU inspection unavailable or invalid; credentials and upstream errors withheld"
    save_run(path,SCOPE,started,status,report,note)
    print("uu-reputation | "+status,flush=True)
    return status

