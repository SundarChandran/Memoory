#!/bin/sh
# Nightly Postgres backup, run by the "postgres-backup" CronJob (backup.yaml).
# Also run in CI against a throwaway database, so this exact file is tested.
#
# Connection comes from the standard libpq env vars: PGHOST, PGUSER,
# PGDATABASE, PGPASSWORD. Writes BACKUP_DIR/memoory-<UTC date-time>.dump and
# keeps the newest BACKUP_KEEP of them.
set -eu

DIR="${BACKUP_DIR:-/backups}"
KEEP="${BACKUP_KEEP:-7}"
name="memoory-$(date -u +%Y%m%d-%H%M%S).dump"

# A half-written file from a crashed run is useless: remove it.
rm -f "$DIR"/*.tmp

# Custom format (-Fc): compressed, and pg_restore can restore all or part of it.
pg_dump --format=custom --file="$DIR/$name.tmp"

# Prove the file is a complete, readable dump before it counts as a backup.
pg_restore --list "$DIR/$name.tmp" > /dev/null
mv "$DIR/$name.tmp" "$DIR/$name"
echo "Backup written: $name ($(du -h "$DIR/$name" | cut -f1))"

# Keep the newest $KEEP backups (names sort by date), delete the rest.
printf '%s\n' "$DIR"/memoory-*.dump | sort -r | tail -n +"$((KEEP + 1))" | while read -r old; do
  rm -f -- "$old"
  echo "Removed old backup: $(basename "$old")"
done

echo "Backups now in $DIR:"
ls -lh "$DIR"
