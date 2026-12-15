#!/usr/bin/env bash
# Run on the server as the kopiyka user: deploy/deploy.sh [git ref, default origin/main]
# Pull -> dependencies -> migrations -> restart. Stops at the first error.
set -euo pipefail

cd "$(dirname "$0")/.."
ref="${1:-origin/main}"

git fetch --tags --prune origin
git checkout --detach "$ref"
uv sync --frozen --no-dev
set -a; source /etc/kopiyka/kopiyka.env; set +a
uv run alembic upgrade head
sudo systemctl restart kopiyka

# The service must answer before the deploy counts as done
for _ in $(seq 1 20); do
  if curl --fail --silent http://127.0.0.1:8000/health > /dev/null; then
    echo "deployed $(git rev-parse --short HEAD)"
    exit 0
  fi
  sleep 1
done
echo "the service did not come up: journalctl -u kopiyka -n 100" >&2
exit 1
