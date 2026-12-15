# Backups and monitoring

## What is backed up

- the database: `pg_dump` in custom format, every night, 14 days kept (`deploy/backup.sh`);
- the receipt files in `STORAGE_DIR`, synced to object storage with rclone when `RCLONE_REMOTE`
  is set (Backblaze B2 or Cloudflare R2). A backup on the same disk is not a backup: set it.

## Setup

```bash
sudo apt install -y rclone
sudo -u kopiyka rclone config            # a remote named e.g. "b2"
sudo mkdir -p /var/backups/kopiyka && sudo chown kopiyka: /var/backups/kopiyka
sudo -u kopiyka crontab -e
```

```
15 3 * * * . /etc/kopiyka/kopiyka.env; DATABASE_URL="$DATABASE_URL" RCLONE_REMOTE=b2:kopiyka-backups /opt/kopiyka/deploy/backup.sh >> /var/log/kopiyka-backup.log 2>&1
```

## Restoring (check this once, and after changing anything)

1. Prove a dump restores, without touching the live database:
   `deploy/verify_restore.sh /var/backups/kopiyka/kopiyka-YYYYMMDDTHHMMSSZ.dump`
   It loads the dump into a throwaway database, prints row counts and the migration revision,
   then drops it.
2. Real restore after a loss:
   ```bash
   sudo systemctl stop kopiyka
   sudo -u postgres createdb kopiyka_new --owner kopiyka
   sudo -u postgres pg_restore --no-owner --role=kopiyka --dbname=kopiyka_new KOPIYKA.dump
   # swap the names when the counts look right, then:
   sudo -u kopiyka rclone sync b2:kopiyka-backups/storage /var/lib/kopiyka/storage
   sudo systemctl start kopiyka
   ```

The restore check was run on 2026-12-15 against a dump of the test database (schema and
migration revision 0010; no real data yet): do it again on the server with a real dump.

## Monitoring

- **Errors**: set `SENTRY_DSN`; the API, the bot and the receipt worker report to it.
- **Receipt recognition**: set `ADMIN_TELEGRAM_ID` (and write to the bot once, so it may message
  you). After `FAILURE_ALERT_STREAK` (5) failed recognitions in a row you get one Telegram message
  with the reasons; the next one comes only after a success.
- **Uptime**: an external monitor on `/health`.
