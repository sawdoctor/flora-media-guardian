"""Initialise a dedicated private configuration once. Never overwrite credentials."""
from pathlib import Path
import os
import secrets

if __name__ == "__main__":
    os.umask(0o077)
    if not os.getuid() or not os.getgid():
        raise SystemExit("Run setup as your normal non-root user and group.")
    if any(os.path.lexists(name) for name in ("data","private",".env")):
        raise SystemExit("Existing settings or data found. Setup skipped.")
    Path("private").mkdir()
    Path("data").mkdir()
    for name in ("live","demo"):
        Path("data",name).mkdir()
    with Path(".env").open("x") as f:
        f.write(f"GUARDIAN_UID={os.getuid()}\nGUARDIAN_GID={os.getgid()}\nGUARDIAN_PORT=8766\n")
    with Path("private/settings.json").open("x") as f:
        f.write('{"mode":"demo"}\n')
    with Path("private/password").open("x") as f:
        f.write(secrets.token_urlsafe(24)+"\n")
    print("Demo configured. Username guardian. Read private/password locally for the password.")
