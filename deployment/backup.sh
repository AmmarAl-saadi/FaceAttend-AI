#!/usr/bin/env bash
# =============================================================
# backup.sh — Automated MySQL backup for the Attendance database
# =============================================================
# Install as a daily cron job:
#   crontab -e
#   0 2 * * * /opt/attendance/deployment/backup.sh >> /var/log/attendance/backup.log 2>&1
#
# This runs every day at 02:00 AM, keeping 30 daily backups.
# =============================================================

set -euo pipefail

# ── Configuration ─────────────────────────────────────────────
# Load from .env if available
ENV_FILE="/opt/attendance/recognition_service/.env"
if [ -f "$ENV_FILE" ]; then
    # shellcheck disable=SC1090
    source <(grep -v '^#' "$ENV_FILE" | grep -v '^$' | sed 's/^/export /')
fi

DB_HOST="${DB_HOST:-127.0.0.1}"
DB_PORT="${DB_PORT:-3306}"
DB_NAME="${DB_NAME:-attendance_db}"
DB_USER="${DB_USER:-attendance_user}"
DB_PASSWORD="${DB_PASSWORD:-}"

BACKUP_DIR="${BACKUP_DIR:-/opt/attendance/backups}"
RETENTION_DAYS="${BACKUP_RETENTION_DAYS:-30}"

# ── Create backup directory ───────────────────────────────────
mkdir -p "$BACKUP_DIR"

# ── Filename with timestamp ───────────────────────────────────
TIMESTAMP=$(date +"%Y%m%d_%H%M%S")
BACKUP_FILE="$BACKUP_DIR/${DB_NAME}_${TIMESTAMP}.sql.gz"

# ── Run backup ────────────────────────────────────────────────
echo "[$(date '+%Y-%m-%d %H:%M:%S')] Starting backup of database '$DB_NAME' ..."

MYSQL_PWD="$DB_PASSWORD" mysqldump \
    --host="$DB_HOST" \
    --port="$DB_PORT" \
    --user="$DB_USER" \
    --single-transaction \
    --routines \
    --triggers \
    --add-drop-table \
    "$DB_NAME" | gzip > "$BACKUP_FILE"

FILE_SIZE=$(du -sh "$BACKUP_FILE" | cut -f1)
echo "[$(date '+%Y-%m-%d %H:%M:%S')] Backup saved: $BACKUP_FILE ($FILE_SIZE)"

# ── Remove backups older than RETENTION_DAYS ──────────────────
echo "[$(date '+%Y-%m-%d %H:%M:%S')] Removing backups older than $RETENTION_DAYS days ..."
find "$BACKUP_DIR" -name "${DB_NAME}_*.sql.gz" -mtime "+$RETENTION_DAYS" -delete

REMAINING=$(find "$BACKUP_DIR" -name "${DB_NAME}_*.sql.gz" | wc -l)
echo "[$(date '+%Y-%m-%d %H:%M:%S')] Backup complete. $REMAINING backup(s) retained."
