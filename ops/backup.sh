#!/usr/bin/env sh
# Backup the private service volume. Usage: ops/backup.sh [out-dir]   (default ./backups)
# Runs sqlite_backup.py inside a throw-away container with the data volume mounted (read-write only because SQLite WAL needs the -shm file; the script never writes there).
set -eu
OUT="${1:-backups}"
VOLUME="${MSAS_VOLUME:-ops_msas_private_data}"   # `docker volume ls` shows the real name (<project>_msas_private_data)
mkdir -p "$OUT"
docker run --rm -v "$VOLUME":/data -v "$(pwd)/$OUT":/out -v "$(cd "$(dirname "$0")" && pwd)/sqlite_backup.py":/sqlite_backup.py:ro \
  python:3.12-slim python /sqlite_backup.py --data-dir /data --out-dir /out
