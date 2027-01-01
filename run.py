"""Run without arguments for an isolated, temporary, fictional demo."""
from pathlib import Path
import os
import secrets
import sys
import tempfile
import json

sys.path.insert(0, str(Path(__file__).resolve().parent))
from guardian.runtime import private_file, serve


def main():
    os.umask(0o077)
    port = int(os.environ.get("GUARDIAN_PORT", "8766"))
    if not 1024 <= port <= 65535:
        raise ValueError("Invalid port")
    if len(sys.argv) == 1:
        with tempfile.TemporaryDirectory(prefix="flora-demo-") as directory:
            password = secrets.token_urlsafe(24)
            print("Fictional demo · username guardian · temporary password", password, flush=True)
            serve(Path(directory), password, port)
    elif sys.argv[1:] == ["--configured"]:
        base = Path.cwd()
        settings = json.loads(private_file(base/"private"/"settings.json"))
        if settings == {"mode":"demo"}:
            settings = None
        elif not isinstance(settings,dict):
            raise ValueError("Invalid configuration")
        access = None
        if os.path.lexists(base/"private"/"lan.json"):
            from guardian.lan import listener
            access = listener(json.loads(private_file(base/"private"/"lan.json")), base/"private")
        records = base/"private"
        if settings is not None and "GUARDIAN_RECORDS" in os.environ:
            from guardian.runtime import absolute
            records = absolute(os.environ["GUARDIAN_RECORDS"])
            if records.resolve(strict=True) != records or not records.is_dir():
                raise ValueError("Check records directory")
        serve(base/"data"/("demo" if settings is None else "live"),
              private_file(base/"private"/"password"), port, settings, access=access, records=records)
    else:
        sys.exit("Use no arguments for the demo or --configured after setup.")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
    except Exception as exc:
        sys.exit("Guardian stopped. Check setup, file permissions, settings and port. " + type(exc).__name__)
