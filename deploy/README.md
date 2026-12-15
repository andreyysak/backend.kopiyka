# Deploying the backend (no Docker)

One Ubuntu LTS VPS runs PostgreSQL 16, the service and nginx. The service is **one process**
(API + Telegram bot + receipt worker), so it must run with `--workers 1`.

## One-time setup

```bash
sudo apt install -y postgresql nginx certbot python3-certbot-nginx tesseract-ocr \
  tesseract-ocr-ukr tesseract-ocr-slk tesseract-ocr-ces tesseract-ocr-pol git curl
curl -LsSf https://astral.sh/uv/install.sh | sudo env UV_INSTALL_DIR=/usr/local/bin sh

sudo useradd --system --create-home --shell /bin/bash kopiyka
sudo mkdir -p /opt/kopiyka /var/lib/kopiyka/storage /etc/kopiyka
sudo chown kopiyka: /opt/kopiyka /var/lib/kopiyka/storage

sudo -u postgres createuser kopiyka --pwprompt
sudo -u postgres createdb kopiyka --owner kopiyka

sudo -u kopiyka git clone git@github.com:andreyysak/backend.kopiyka.git /opt/kopiyka
```

`/etc/kopiyka/kopiyka.env` (mode 640, owner root:kopiyka), from `.env.example`:

```
ENV=prod
DATABASE_URL=postgresql+asyncpg://kopiyka:PASSWORD@localhost:5432/kopiyka
BOT_TOKEN=...
BOT_MODE=webhook
WEBHOOK_BASE_URL=https://api.example.com
WEBHOOK_SECRET=...            # openssl rand -hex 32
JWT_SECRET=...                # openssl rand -hex 32
STORAGE_DIR=/var/lib/kopiyka/storage
CORS_ORIGINS=https://app.example.com
FRONTEND_URL=https://app.example.com
SENTRY_DSN=...                # optional
ADMIN_TELEGRAM_ID=...         # optional: told when recognition keeps failing
```

Service, proxy and HTTPS:

```bash
sudo cp /opt/kopiyka/deploy/kopiyka.service /etc/systemd/system/
sudo cp /opt/kopiyka/deploy/nginx.conf /etc/nginx/sites-available/kopiyka   # edit the domain
sudo ln -s /etc/nginx/sites-available/kopiyka /etc/nginx/sites-enabled/
sudo certbot --nginx -d api.example.com
echo 'kopiyka ALL=(root) NOPASSWD: /bin/systemctl restart kopiyka' | sudo tee /etc/sudoers.d/kopiyka
sudo systemctl enable kopiyka
sudo -u kopiyka /opt/kopiyka/deploy/deploy.sh      # first deploy: installs, migrates, starts
```

Optional seed of the default categories: `cd /opt/kopiyka && uv run python -m app.scripts.seed`.

## Deploying

On the server: `sudo -u kopiyka /opt/kopiyka/deploy/deploy.sh [ref]` (default `origin/main`).
It fetches, installs with `uv sync --frozen`, runs `alembic upgrade head`, restarts the service and
waits for `/health`.

From GitHub: push a tag, `git tag v1.0.0 && git push origin v1.0.0`; `.github/workflows/deploy.yml`
runs the script over SSH. Repository secrets it needs: `DEPLOY_HOST`, `DEPLOY_USER`,
`DEPLOY_SSH_KEY` (a key authorised for that user) and `DEPLOY_KNOWN_HOSTS`
(`ssh-keyscan HOST`).

## Operations

- Logs: `journalctl -u kopiyka -f` (JSON in prod).
- Backups and restore: see [BACKUP.md](BACKUP.md).
- Uptime: point an external monitor (UptimeRobot, Better Stack) at `https://api.example.com/health`.
