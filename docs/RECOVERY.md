# Backups and disaster recovery

Run these commands in a local operator shell at the repository root with the paper dependencies installed. The app has no restore API. SQLite is the default. Docker, Redis, market feeds and broker logins are unnecessary for recovery.

## Rehearse first

```sh
python -B -m edgedesk.operations.recovery drill
```

The drill creates a disposable book, places a paper order, saves a copy, commits a later quote, closes the book and restores into an empty directory. It retries the original key, replays the paper ledger, drains pending messages and compares the indexed cash. It uses no personal account. The expected result has one missing decision, the quote intentionally made after the snapshot. A successful replay cannot recover events that were never backed up.

The report separates the restore duration from the total time to restart and validate the copy. Both are measured observations. Set a recovery time objective for your own installation and compare rehearsals against it. Set the maximum tolerable data loss as your recovery point objective and schedule backups accordingly. The drill excludes host replacement, off-site retrieval, broker reconnection and manual approval time.

## Create and check a SQLite backup

```sh
python -B -m edgedesk.operations.recovery backup
python -B -m edgedesk.operations.recovery backup --sqlite local/team-default.sqlite3
```

The first command reads the existing personal file `local/paperdesk.sqlite3`. For a named team use its actual database filename. A team backup includes the account files referenced by its directory, including disabled books. It fails when a referenced file is missing. Independent teams have independent backups. Stop team writers and account provisioning for a consistent cut across files. Each file uses the [SQLite backup API](https://www.sqlite.org/backup.html), which takes an online snapshot of that file, including committed changes still in the WAL.

Each run prints the new folder under `local/backups`. For another location set `EDGE_BACKUP_DIR` in both the backup and dashboard processes, or use `--vault` on a single backup. The dashboard reads the receipt from its configured vault. Replace `BACKUP_ID` with the printed folder name.

```sh
python -B -m edgedesk.operations.recovery verify local/backups/BACKUP_ID
python -B -m edgedesk.operations.recovery restore local/backups/BACKUP_ID --target local/rehearsal-01
```

**Verify** uses disposable storage. **Restore** leaves a complete copy for inspection, including relative `accounts/` paths. The target must be new. If a copy operation is interrupted, ignore that target and retry with a new name. Do not run a second dispatcher on a restored copy while the original is active.

## PostgreSQL

Use a dedicated Edge Desk database on loopback. Configure `EDGE_PG_HOST`, `EDGE_PG_PORT`, `EDGE_PG_DATABASE`, `EDGE_PG_USER` and `EDGE_PG_PASSWORD` privately. Select an operator role with read access to all source schemas and permission to create a database via the local `postgres` maintenance database. Use matching PostgreSQL client tools on PATH or set `EDGE_PG_BIN` to their directory in the operator shell. For instance, PostgreSQL 16 for Windows normally places them in `C:\Program Files\PostgreSQL\16\bin`.

```sh
python -B -m edgedesk.operations.recovery backup --postgres
python -B -m edgedesk.operations.recovery verify local/backups/BACKUP_ID --postgres
python -B -m edgedesk.operations.recovery restore local/backups/BACKUP_ID --postgres
```

The [custom-format dump](https://www.postgresql.org/docs/16/app-pgdump.html) covers the **whole dedicated database**. Quiesce schema changes during backup. Each verification uses a newly created verification database and removes it after verification. A retained restore prints the new `edge_recovered_…` database name. The tool never accepts a user-supplied drop target. Restore uses [pg_restore](https://www.postgresql.org/docs/16/app-pgrestore.html) in one transaction and excludes ownership and grants. Reapply intended roles and grants separately before cutover. System databases and remote hosts are excluded. An interrupted process may leave a temporary database behind. Review it before cleanup.

**Restore only trusted archives.** A PostgreSQL dump contains executable SQL. SHA-256 checks detect accidental changes relative to the manifest. Someone with write access to both files and the manifest can replace both. Keep backups outside the repository on protected, encrypted storage and keep a second copy off the machine. A backup contains financial history, user records and authentication material. No encryption or off-site transfer is performed by this CLI.

## What verification covers

1. Each source is copied into a private staging folder. The tool hashes each file and records its size.
2. It copies the exact bytes to fresh restore storage and rechecks the manifest. SQLite additionally runs integrity and foreign-key checks. PostgreSQL restores into a new database and verifies the directory's referenced schemas.
3. It checks outbox fingerprints and indexed monetary effects, then replays paper decisions, double-entry postings and settlement records for every source. A failed run leaves the previous successful receipt in place.
4. The dashboard and Prometheus read a per-store receipt, manifest digest and file sizes. This is a record of the last successful rehearsal during backup. Repeat `verify` after copying the archive or before restoration to catch later damage, including same-size edits.

## Operating procedure

Before running the restored account, review the [receipt and recovery hold procedure](RESILIENCE.md). Start an isolated restored copy with `--recovery-hold` to pause orders, settlement and outbox delivery before workers start. Keep a current receipt outside the backup before any incident.

- Run **backup** regularly with Windows Task Scheduler or cron using the same project directory, virtual environment and private vault settings as the operator. Monitor the exit status and the age of the last verified backup. The supplied Prometheus alert uses 24 hours as a configurable example. A scheduled backup does not guarantee a particular recovery point.
- The tool never automatically deletes successful archives. Set a retention policy for the storage location, monitor free space and retain an independently tested copy before expiring older ones.
- The backup covers the SQL paper stores. Keep deployment configuration, bot state, service credentials, dashboard provisioning and external inputs in separate protected backups. Redis is a projection. Keep live feeds and message dispatch stopped during validation.
- For an incident, isolate the original, preserve its files and logs, then verify a trusted backup. Restore to a new location. Compare recovered revisions, positions, cash, settlement and external records against the missing interval. Resolve differences before resuming any dispatch. Do not blindly resend orders or reuse notifications.
- For SQLite, rehearse with a separate checkout and copy the recovered book and referenced account files into its empty `local/` directory. For PostgreSQL point an isolated instance at the new database. Review session and API key validity before restoring access. Open **Financial audit**, **Event monitor** and **Anomaly lab → Verify full replay**. If validation fails, keep the original and investigate. The tool does not promote or overwrite a running installation.
