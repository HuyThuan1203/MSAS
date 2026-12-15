# Backup the private service volume (Windows). Usage: ops\backup.ps1 [-Out backups] [-Volume ops_msas_private_data]
# Runs sqlite_backup.py inside a throw-away container with the data volume mounted (rw only because SQLite WAL needs the -shm file; the script never writes there).
param([string]$Out = 'backups', [string]$Volume = 'ops_msas_private_data')
$ErrorActionPreference = 'Stop'
New-Item -ItemType Directory -Force -Path $Out | Out-Null
$outAbs = (Resolve-Path $Out).Path
$script = (Resolve-Path (Join-Path $PSScriptRoot 'sqlite_backup.py')).Path
docker run --rm -v "${Volume}:/data" -v "${outAbs}:/out" -v "${script}:/sqlite_backup.py:ro" python:3.12-slim python /sqlite_backup.py --data-dir /data --out-dir /out
if ($LASTEXITCODE -ne 0) { throw "backup failed ($LASTEXITCODE)" }
