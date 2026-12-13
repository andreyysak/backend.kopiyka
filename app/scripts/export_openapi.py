"""Print the OpenAPI contract: `uv run python -m app.scripts.export_openapi > openapi.json`."""

import json
import os


def openapi_json() -> str:
    # The schema does not depend on secrets, so exporting it must work without a .env
    os.environ.setdefault("DATABASE_URL", "postgresql+asyncpg://localhost/kopiyka")
    os.environ.setdefault("BOT_TOKEN", "0:export")
    os.environ.setdefault("JWT_SECRET", "not-a-secret-only-for-the-schema-export")

    from app.main import create_app

    return json.dumps(create_app().openapi(), ensure_ascii=False, indent=2) + "\n"


if __name__ == "__main__":
    print(openapi_json(), end="")
