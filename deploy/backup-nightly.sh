#!/usr/bin/env bash
# Second, independent backup: consistent snapshot + spreadsheet to an rclone remote (e.g. Google Drive).
# cron: 15 3 * * *  /home/semubot/semubot-inventory/deploy/backup-nightly.sh
set -euo pipefail
cd "$(dirname "$0")/.."
REMOTE="${BACKUP_REMOTE:-gdrive:semubot-inventory-backups}"
snap="/tmp/inventory-$(date +%F).db"
rm -f "$snap"
sqlite3 data/inventory.db "VACUUM INTO '$snap'"   # never cp a live database
rclone copy "$snap" "$REMOTE/db/"
rclone copy data/export/inventory.xlsx "$REMOTE/xlsx/$(date +%F)/"
rm -f "$snap"
rclone delete --min-age 90d "$REMOTE/db/"
