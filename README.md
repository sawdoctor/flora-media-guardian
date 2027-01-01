# Flora Media Guardian · 0.1.0-beta.4.dev2

Flora Media Guardian is a read-only dashboard for InfiniDysk. It brings degraded files, files needing attention and repeated health failures into one review queue. Optional Sonarr and Radarr lookups can help confirm which files are still in your library.

**Development preview · Linux · Python 3.11 or newer**
Start with the offline demo. It needs no API keys, media mounts, Docker or additional Python packages. Live monitoring is optional. Guardian stores its own observations locally and makes no changes to media or upstream services.

## Try it locally

Extract the development ZIP and open a terminal in the folder containing `run.py`. Run as your normal user.

```sh
python3 -I -B run.py
```

Open [the dashboard](http://127.0.0.1:8766/dashboard) on the same computer. Use the username **guardian** and the temporary password printed in the terminal. The demo reads no configuration and contacts no services. It creates a temporary database with four fictional problem files. Try searching for **Orchard**, opening the evidence and switching to light mode. Press Ctrl+C to stop. If port 8766 is busy, set GUARDIAN_PORT=18766 before the command and use the printed address.

## What to try

1. Choose **All files** to see the four demo files. Select **Needs action** to narrow the list to two.
2. Choose **Library links** for three results or **No direct link** for one. The file with two links needs manual confirmation.
3. Choose **PAR2 checks** and expand the details for The Copper Comet. The fictional service reports no coverage and has optional S3 storage disabled.
4. Search for **Orchard**. Open the file details and check history for the single result.
5. Clear the search and try the light and dark themes. On a phone-sized window, check that you can read the queue without scrolling sideways.

The demo shows fictional observations. A health status alone cannot confirm playback. An unknown alternative count does not mean a file is rare.

## Preserved copies

Search for **Moon Harbour** in the demo. The fictional preserved episode appears separately from the four files in the review queue. No current library problem is required for a copy to appear here.

The configured live monitor optionally loads a single local snapshot from `private/copy-history.json` on authenticated dashboard requests. Keep it private and owned by the monitor user with mode 0600. No extra mounts or access to stored media are required when the existing private directory is available. Missing files leave the panel hidden. Invalid snapshots show a warning and do not interrupt monitoring. The demo ignores private records.

The format is illustrated by `example()` in `guardian/copy_history.py`. Supply up to 32 unique virtual IDs in at most 64 KiB of UTF-8 JSON. The label is a display name. The decode and storage records must agree on the UUID, positive byte count and lowercase SHA-256 digest. Use Unix milliseconds for the original decode, subsequent storage check and optional later report. Use JSON null for playback unless an operator explicitly reported Plex playback for that copy.

The dashboard checks consistency only. A person with file access can edit these records. The monitor neither authenticates the claims nor reads the media. Copy history never changes priorities, authorises a switch, establishes current parity or proves a current library match. It is visible to dashboard users and stays out of the runs API. Never share a real snapshot or put it in source control.

## Personal review groups

The demo pins a film and groups a series for testing. **My review** omits test and naming entries from the initial view when there are other matches. **All files** and searches include them. Every upstream health count stays unchanged. A pin moves the item up without clearing a hold or changing its risk rating.

Live mode reads optional `private/review-rules.json` on each dashboard request. Keep it private, mode 0600. A minimal example follows.

```json
[
  {"group":"pin","instance":"Sonarr","owner_id":71},
  {"group":"test","filename_prefix":"Sample.Show."},
  {"group":"naming","virtual_id":"00000000-0000-0000-0000-000000000009"}
]
```

Use exact virtual IDs or a library name and the numeric Arr series or movie ID. An exact file rule takes precedence over a library rule. Library rules require a single matched owner. An optional case-insensitive filename prefix of at least six characters can mark a test or naming clue where no matched owner is available. Conflicting clues leave the entry in the main list. Duplicate selectors or invalid rules disable grouping with a warning. Use up to 128 rules. Never share real rules.

The optional `GUARDIAN_RECORDS` environment variable selects a separate absolute directory for both JSON files. Mount it read-only for the monitor and make the files readable by the monitor's user. Refresh the dashboard after a change. The dashboard never writes to this folder. Keep both files outside the database directory.

## Local administration

The web service stays read-only. Standard installations can change the dashboard password by running `python3 -I -B manage.py password` in the project folder on the host as the configuration owner. Enter the current password, then the new one twice. Use 24–100 ASCII letters, digits, underscores or hyphens. Restart the configured service to activate the change. Update saved browser credentials. A managed deployment that generates its own password file must use its own password tool.

### Optional supervised Plex observation on Linux

An operator with normal read access to a stored local file, its private history and the Plex process can record one access event. Only use this with a physical file that already has a matching receipt. The helper reads the whole specified file once for SHA-256. Choosing a virtual file could initiate a download. It never switches a library path or starts playback.

```sh
python3 -I -B manage.py observe-plex UUID /absolute/path/to/stored-file PID
```

Use the virtual UUID from the saved record and a local Plex Media Server or Plex Transcoder PID. Run from the project folder. The private records directory must be owned by the user with mode 0700. Keep the process in the foreground. After READY, start the supervised session within five minutes. The command records the first positive file position on the matching device and inode in an optional `plex_access` field. It preserves earlier operator reports. Older readers reject this extended record, so retain your original before trying it. No existing access entry is overwritten.

File access can result from scanning, buffering or seeking. It cannot confirm picture, sound or a complete viewing. A busy file at startup, changed file, missing permissions or a timeout prevents a new observation. Do not broaden service permissions or run this tool as root. The monitor itself needs no process visibility or media mounts.

## Run tests

```sh
python3 -B -m unittest discover -s tests -v
```

Tests use generated files, temporary SQLite databases, simulated responses and loopback HTTP. They do not need library credentials.

## Optional saved configuration

Use a fresh folder and run setup once. It refuses to overwrite an existing setup.

```sh
python3 -I -B setup_monitor.py
cat private/password
python3 -I -B run.py --configured
```

The username remains **guardian**. Keep the password private. This starts in demo mode. Stop the process before changing settings. By default the dashboard uses HTTP Basic authentication on IPv4 loopback. Keep that HTTP port local. To view a remote test instance use SSH forwarding, for example `ssh -N -L 18766:127.0.0.1:8766 user@server`, then open http://127.0.0.1:18766/dashboard on the client. Never expose the dashboard directly to the Internet.

## Optional Linux Docker Compose preview

The Docker configuration is experimental. After setup, use either Compose or the configured Python process, one at a time.

```sh
docker compose config --quiet
docker compose up --build
```

Stop with Ctrl+C and run `docker compose down`. The Compose service uses host networking on Linux and binds to loopback by default. The app runs as the setup user. Its root and configuration mounts are read-only. Only ./data is mounted for writing. The initial setup has no media mounts. The port in .env controls Compose. Native Python reads GUARDIAN_PORT from the shell.

## Optional HTTPS for a private LAN

For direct browser access on a trusted home network, use configured mode. Start with fictional demo data. The temporary demo launched without arguments always stays on loopback.

1. Choose one private IPv4 address assigned to the server and the client subnet containing it. Guardian accepts a network prefix from /24 through /30. Choose the narrowest matching subnet. Avoid forwarding the port or routing Internet traffic to this listener.
2. Put a PEM certificate chain in `private/server.crt` and its matching unencrypted private key in `private/server.key`. The certificate should include the server IP as an IP subject alternative name and be trusted by your browser. Use a certificate you can verify before entering the password.
3. Save `private/lan.json` with your own values. This example uses a fictional address.

```json
{
  "address": "10.20.30.5",
  "clients": "10.20.30.0/24"
}
```

Keep all three files owned by the setup user with permissions 0600. Restart Guardian and open `https://10.20.30.5:8766/dashboard` using your server address and configured port. Use the existing Guardian login. HTTPS replaces the loopback HTTP listener for that process. The client check uses the connecting peer address, ignoring forwarding headers. Keep reverse proxies and port forwards off this route.

Missing certificates or a malformed LAN configuration stop startup. Remove `private/lan.json` and restart to return to loopback. Keep certificates, keys and settings private.

## Optional live metadata

Use a disposable test instance. Do not start a second collector on an existing installation. To enable monitoring replace the contents of private/settings.json with a configuration like this one. Supply your own local origin and API key. Keep private files owned by your user with permissions 0600. Origins must use HTTP or HTTPS and a numeric loopback or private IPv4 address with an explicit port. Prefer HTTPS for traffic beyond loopback.

```json
{
  "infinidysk": {"origin": "http://127.0.0.1:8080", "key": "REPLACE_WITH_TEST_KEY"},
  "interval": 300
}
```

This enables health and degraded inventory only. To opt in to ownership checks, add libraries as below. Omit unused entries. Supported instance labels are Radarr HD, Radarr 4K and Sonarr, once each. The optional sample flag enables a separate rotating review of up to 12 linked files each hour. It defaults to false. The optional uu object requires a Usenet Ultimate installation supporting the reputation inspection API and an existing manifest UUID as its key. It checks at most once every six hours under normal operation. Omit uu unless that endpoint is supported.

```json
{
  "infinidysk": {"origin": "http://127.0.0.1:8080", "key": "REPLACE_WITH_TEST_KEY"},
  "libraries": [
    {
      "instance": "Radarr HD",
      "origin": "http://127.0.0.1:7878",
      "key": "REPLACE_WITH_TEST_RADARR_KEY",
      "root": "/films",
      "host_root": "/library/films",
      "mount": "/media/source"
    }
  ],
  "sample": false,
  "par2": false
}
```

- **root** is the library path as seen by Arr.
- **host_root** is the directory of library links visible inside Guardian. For native Python use its actual local path. For Docker bind only that directory read-only using a local compose.override.yaml as below.
- **mount** is the prefix in the symbolic link target before /.ids. The scanner expects the five sharded directories and a canonical UUID. It reads link text without opening the media. Do not mount the source or Docker socket.

```yaml
services:
  monitor:
    volumes:
      - type: bind
        source: /replace/with/test/link/directory
        target: /library/films
        read_only: true
        bind:
          create_host_path: false
```

Configured operation saves local history under data/live. Use a separate fresh setup when changing the monitored installation or library mappings. Demo state stays under data/demo. When upgrading from public beta.2 with unchanged mappings, stop the old process and back up your data and settings first. The database format is unchanged. Link filters appear after the first complete ownership scan with the new version. Do not mix databases from different installations. Monitor disk use since this beta has no retention job.

## Optional PAR2 status

Set `"par2": true` alongside `libraries` to read PAR2 metadata during the hourly ownership scan. It defaults to off and works independently of sampling. Guardian uses up to eight additional GETs to the configured InfiniDysk service. It never contacts S3 or a Usenet provider, runs a write test or requests a repair.

- Eligible files are degraded, have a known positive size and have exactly one direct library link. If more than three qualify, the scan skips PAR2 for the whole group. Files needing action are excluded.
- The monitor expects stable InfiniDysk 2.x from 2.4.0 onward. It checks the version and each file identity again. Missing endpoints, an incomplete attention list or an unexpected response can leave the status unavailable.
- **No coverage reported** means InfiniDysk supplied no coverage record. Repairability remains unknown. **Complete article mapping** describes the mapping only. A repair job can cover a whole NZB and does not prove that a particular file plays.
- Link counts describe the configured libraries at the displayed time. A file without an observed link can still be in use. Stale or changed inventory can hide the filters until another scan.

## Reading the results

- The metadata clients use fixed GET routes. No indexer searches, posting, downloads, repairs, copying, deletions or changes to Arr settings are enabled. Treat API keys as sensitive even if the app only reads.
- The minimum polling interval is five minutes. For stable InfiniDysk releases from 2.4.0 onward Guardian attempts one optional needs-action page for 1–50 files after a successful core read. It validates the page before showing names. Unknown states, changed formats or a missing endpoint can reduce coverage. Future versions have only been simulated. The older 2.1 series retains its separate list reader.
- Ownership runs at most hourly. It accepts a single matching direct link and checks the corresponding Arr file. More than 30 single-link candidates or a changing library can hold the scan. Each polling pass has a combined limit of 96 Arr GETs. Missing links do not establish that a file is unused. Monitoring status does not establish playability or availability.
- With no library connections, ownership stays unknown. A review is advisory. Postie, PAR2 actions, physical preservation and parity scheduling are outside this build.

## Reporting problems

[Open an issue](https://github.com/sawdoctor/flora-media-guardian/issues/new) with the application version, upstream version, test steps and redacted counts. Never share private/, data/, .env, overrides, keys, real titles, UUIDs, database files or unredacted logs and screenshots.
