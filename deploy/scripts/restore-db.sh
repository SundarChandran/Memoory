#!/usr/bin/env bash
# Restore the database from one of the nightly backups. Run on the VM.
#
#   ./deploy/scripts/restore-db.sh                                  # list backups
#   ./deploy/scripts/restore-db.sh memoory-20261216-210000.dump     # restore that one
#
# Steps: confirm, stop the backend and pause the CronJobs (nothing writes during
# the restore), save a safety copy of the current data, restore, start again.
# The backend's init container then migrates the restored data to the current schema.
set -euo pipefail

NS=memoory
PG=postgres-0
k() { kubectl -n "$NS" "$@"; }

if [[ $# -eq 0 ]]; then
  echo "Backups on the VM (newest first):"
  k exec "$PG" -- sh -c 'ls -1t /backups/*.dump 2>/dev/null | xargs -r ls -lh' || true
  echo
  echo "Restore one with: $0 <file name>"
  exit 0
fi

file="$1"
# Only plain backup names: the name is passed into a command in the pod.
if [[ ! "$file" =~ ^(memoory|pre-restore)-[0-9]{8}-[0-9]{6}\.dump$ ]]; then
  echo "Not a backup file name: $file" >&2
  exit 1
fi
k exec "$PG" -- test -f "/backups/$file" || { echo "No such backup: $file" >&2; exit 1; }

echo "This REPLACES all current data with the backup $file."
read -rp "Type RESTORE to continue: " answer
[[ "$answer" == "RESTORE" ]] || { echo "Cancelled."; exit 1; }

# $1 = true (pause) or false (resume) for both CronJobs.
suspend_cronjobs() {
  local job
  for job in worker postgres-backup; do
    k patch cronjob "$job" --type merge -p "{\"spec\":{\"suspend\":$1}}" >/dev/null
  done
}

# Whatever happens below, bring the app back and resume the CronJobs.
cleanup() {
  echo "==> Starting the app again"
  suspend_cronjobs false || true
  k scale deployment/backend --replicas=1
  k rollout status deployment/backend --timeout=600s || true
}
trap cleanup EXIT

echo "==> Stopping the backend and pausing the CronJobs"
suspend_cronjobs true
k scale deployment/backend --replicas=0
k wait --for=delete pod -l app.kubernetes.io/name=backend --timeout=180s || true

# Inside the Postgres pod the local socket needs no password.
safety="pre-restore-$(date -u +%Y%m%d-%H%M%S).dump"
echo "==> Safety copy of the current data: /backups/$safety (not deleted automatically)"
k exec "$PG" -- pg_dump --format=custom -U memoory -d memoory --file="/backups/$safety"

echo "==> Restoring $file"
# --clean --if-exists: drop each object before recreating it, so the result is
# exactly the backup. --single-transaction: all or nothing.
k exec "$PG" -- pg_restore --clean --if-exists --no-owner --single-transaction \
  -U memoory -d memoory "/backups/$file"

echo "==> Restore done"
