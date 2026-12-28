"""Transactional history in a directory owned exclusively by Guardian."""

from contextlib import closing, contextmanager
import json
from pathlib import Path
import sqlite3
import stat
import time

from .evidence import EvidenceError

DATABASE = "monitor.sqlite3"
APP_ID = 0x464D4742
VERSION = 2
CHECKS_TABLE = '''CREATE TABLE checks (
    virtual_id TEXT NOT NULL, at_ms INTEGER NOT NULL, result TEXT NOT NULL, repair TEXT NOT NULL,
    replacement_check TEXT NOT NULL, PRIMARY KEY (virtual_id, at_ms, result, repair, replacement_check)
    ) WITHOUT ROWID'''
SCHEMA = (
    """CREATE TABLE runs (
        id INTEGER PRIMARY KEY, scope TEXT NOT NULL, started_ns INTEGER NOT NULL,
        saved_ms INTEGER NOT NULL, status TEXT NOT NULL, note TEXT, report TEXT,
        UNIQUE (scope, started_ns))""",
    "CREATE INDEX runs_chronology ON runs(started_ns DESC, id DESC)",
    "CREATE INDEX scope_status ON runs(scope, status, started_ns DESC, id DESC)",
    CHECKS_TABLE,
    "CREATE TABLE dataset (name TEXT NOT NULL)",
)


def state_path(directory, protected=()):
    directory = Path(directory).resolve()
    for path in protected:
        if directory.is_relative_to(Path(path).resolve()):
            raise EvidenceError("The Guardian state directory must be outside the monitored paths")
    if not directory.is_dir():
        raise EvidenceError("Create a dedicated directory for Guardian state first")
    return directory / DATABASE


def check_schema(db):
    app = db.execute("PRAGMA application_id").fetchone()[0]
    version = db.execute("PRAGMA user_version").fetchone()[0]
    if app != APP_ID or version not in (1, VERSION):
        raise EvidenceError("Unrecognised Guardian database or schema version")


def check_files(path):
    allowed = {DATABASE, DATABASE + "-journal"}
    for entry in path.parent.iterdir():
        if entry.name not in allowed:
            raise EvidenceError("Use a dedicated Guardian state directory")
        try:
            info = entry.lstat()
            if info.st_nlink != 1 or not stat.S_ISREG(info.st_mode):
                raise EvidenceError("Unsafe file in Guardian state directory")
        except FileNotFoundError:
            # SQLite may have finished its transaction and removed the journal.
            if entry.name != DATABASE + "-journal":
                raise


def save_run(path, scope, started_ns, status, report, note=None):
    """Commit a run and its deduplicated upstream events together."""
    check_files(path)
    scope_key = json.dumps(scope, sort_keys=True)
    data = json.dumps(report, sort_keys=True) if report is not None else None
    dataset = "demo" if scope.get("instance") == "demo" else "nas"
    with closing(sqlite3.connect(path.as_uri() + "?mode=rwc", uri=True, timeout=10)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        app = db.execute("PRAGMA application_id").fetchone()[0]
        if app == 0 and not db.execute("SELECT 1 FROM sqlite_schema LIMIT 1").fetchone():
            for sql in SCHEMA:
                db.execute(sql)
            db.execute(f"PRAGMA application_id={APP_ID}")
            db.execute(f"PRAGMA user_version={VERSION}")
            db.execute("INSERT INTO dataset VALUES (?)", (dataset,))
        check_schema(db)
        if db.execute("SELECT name FROM dataset").fetchone() != (dataset,):
            raise EvidenceError("Use separate state directories for demo and live observations")
        if db.execute("PRAGMA user_version").fetchone()[0] == 1:
            db.execute("ALTER TABLE checks RENAME TO checks_v1")
            db.execute(CHECKS_TABLE)
            db.execute("INSERT INTO checks SELECT virtual_id,at_ms,result,repair,'' FROM checks_v1")
            db.execute("DROP TABLE checks_v1")
            db.execute(f"PRAGMA user_version={VERSION}")
        run_id = db.execute(
            "INSERT INTO runs(scope,started_ns,saved_ms,status,note,report) VALUES (?,?,?,?,?,?)",
            (scope_key, started_ns, time.time_ns() // 1000000, status, note, data)).lastrowid
        events = [(e["virtual_id"], e) for e in (report or {}).get("recent_checks", [])]
        for row in (report or {}).get("files", []):
            if row["mapping"] == "matched" and row["virtual_id"]:
                events.extend((row["virtual_id"], e) for e in row["checks"])
        db.executemany("INSERT INTO checks VALUES (?,?,?,?,?) ON CONFLICT DO NOTHING",
                       ((uuid, e["at_ms"], e["result"], e["repair"] or "", e.get("replacement_check", ""))
                        for uuid, e in events))
        return run_id


@contextmanager
def reader(directory):
    path = state_path(directory)
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=5)) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN")
        check_schema(db)
        yield db


RUN_FIELDS = "id, scope, started_ns, saved_ms, status, note"


def run_record(row):
    result = dict(row)
    result["scope"] = json.loads(result["scope"])
    if "report" in result and result["report"] is not None:
        result["report"] = json.loads(result["report"])
    return result


def overview(db):
    recent = db.execute(f"SELECT {RUN_FIELDS} FROM runs ORDER BY started_ns DESC, id DESC LIMIT 50")
    runs = [run_record(row) for row in recent]
    scopes = db.execute(f"""
        SELECT {RUN_FIELDS}, (
            SELECT id FROM runs good WHERE good.scope=latest.scope AND good.status='complete'
            ORDER BY started_ns DESC, id DESC LIMIT 1
        ) AS last_complete_id FROM runs latest
        WHERE id=(SELECT id FROM runs r WHERE r.scope=latest.scope ORDER BY started_ns DESC, id DESC LIMIT 1)
        ORDER BY started_ns DESC, id DESC""")
    return {"dataset": db.execute("SELECT name FROM dataset").fetchone()[0],
            "scopes": [run_record(row) for row in scopes], "recent": runs,
            "distinct_check_records": db.execute("SELECT count(*) FROM checks").fetchone()[0]}


def get_run(db, run_id):
    row = db.execute(f"SELECT {RUN_FIELDS},report FROM runs WHERE id=?", (run_id,)).fetchone()
    return run_record(row) if row else None


def get_checks(db, virtual_id):
    # Old stores remain readable before the next writer upgrades them.
    field = "nullif(replacement_check,'')" if db.execute("PRAGMA user_version").fetchone()[0] == VERSION else "NULL"
    query = f"""SELECT at_ms,result,nullif(repair,'') AS repair,{field} AS replacement_check FROM checks
                WHERE virtual_id=? ORDER BY at_ms DESC,result,repair,replacement_check LIMIT 100"""
    return [dict(row) for row in db.execute(query, (virtual_id,))]
