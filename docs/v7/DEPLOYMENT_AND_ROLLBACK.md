# MSAS private service: deployment and rollback (V7, lane G4B)

Status: files written and unit-checked on Windows (`tests/test_v7_ops.py`). **Docker image build and container run are BLOCKED here (no Docker)**; verify on the host with the commands below.

## Posture

- Run on a private always-on host. Reach it over a private network (WireGuard or Tailscale-style overlay). **Do not bind publicly** or publish the port to the internet without explicit owner authorization.
- `ops/compose.private.yaml` publishes `127.0.0.1:8080` only. To let the phone in, put an owner-chosen TLS reverse proxy (Caddy, nginx, Tailscale serve) in front, or the overlay's own HTTPS. TLS choice and certificates are the owner's.
- The service refuses to start without `MSAS_API_TOKEN` (`MSAS_REQUIRE_TOKEN=1`). Only `/api/health` is unauthenticated.
- Container: non-root user, read-only root filesystem (tmpfs `/tmp`), all capabilities dropped, `no-new-privileges`. Data lives in the `msas_private_data` volume at `/data`.
- Node: copied from the official `node:22-bookworm-slim` image (the Debian package is Node 18). For reproducibility pin its digest in `ops/Dockerfile.service`.

## First deployment

```
cd ops
cp env.private.example .env.private             # set MSAS_API_TOKEN:  openssl rand -hex 32
cp msas.config.private.example.json msas.config.private.json   # edit symbols/timeframes
docker compose -f compose.private.yaml up -d --build
curl http://127.0.0.1:8080/api/health            # open endpoint
curl -H "Authorization: Bearer $TOKEN" http://127.0.0.1:8080/api/live/series
```
`.env.private` and `msas.config.private.json` are git-ignored (`ops/.gitignore`). Never commit them. Example config: realtime on, transport `auto`, engine worker `auto`, storage backend `shadow` (CSV authoritative, SQLite written and compared), notifications disabled (enable per `TELEGRAM_SETUP.md`).

## Backup and restore

Backup (safe while running): `ops/backup.sh [out]` or `ops/backup.ps1 [-Out backups]`. Both run `ops/sqlite_backup.py` in a throw-away container: SQLite online backup of every `*.sqlite3` (each copy checked with `PRAGMA integrity_check`) plus `csv_tree.tar.gz` of the CSV tree. Without Docker: `python ops/sqlite_backup.py --data-dir <data> --out-dir backups`.

Restore:
1. `docker compose -f compose.private.yaml down`
2. Copy the backup's `*.sqlite3` and extract `csv_tree.tar.gz` into the data volume (for example with a throw-away `docker run -v ops_msas_private_data:/data ...`), owner 10001.
3. Remove stale `*.sqlite3-wal` / `*-shm` files, `up -d`, check `/api/health` and `/api/live/series`.
Keep at least one backup off the host; test a restore before relying on it.

## Upgrade

1. Backup. 2. `git pull` (or check out the release), 3. `docker compose -f compose.private.yaml up -d --build`. 4. Check health, `closed_rows`, gaps and signals. Browser clients re-sync automatically (boot id changes force a snapshot).

## Rollback

| Need | Action |
|---|---|
| Previous code | `git checkout <previous tag>`, `up -d --build`; restore the pre-upgrade backup if the schema moved |
| Back to CSV storage | `python ops/rollback_config.py ops/msas.config.private.json --storage csv`, restart. CSV was authoritative during `shadow`, so no data is lost; the SQLite file is left untouched. Only roll back from `sqlite` backend after confirming the CSV tree is current (restore from backup otherwise) |
| Back to REST polling (V6 transport) | `python ops/rollback_config.py ops/msas.config.private.json --transport rest`, restart. Lineage is unchanged by a transport switch |
| Alerts off | set `notifications.enabled=false`, restart |
| Full stop | `docker compose -f compose.private.yaml down` (volume kept) |

**Database schema (migration 0002, derived-event ledger):** it is additive, but this release has no automatic downgrade. Take a copy of the
SQLite file (or the Docker volume) BEFORE the first start of this version; going back to older code then means restoring that copy. Old code
ignores the new tables but has not been tested against a 0002 database.

`rollback_config.py` writes a `.bak` of the config first. Deleting the volume is a destructive, owner-only action.

## Not verified here

Image build, container start, healthcheck, read-only-rootfs compatibility of the Node engine worker (it should only need `/tmp`), reverse proxy/TLS, VPN reachability from a phone, backup scripts inside Docker, restore drill.
