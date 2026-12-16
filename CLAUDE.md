# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project

**Kopiyka** — expense tracker backend. The core feature: a user sends a photo / screenshot / PDF of a receipt to a Telegram bot, the backend stores the file, recognizes the receipt in the background and creates an expense with line items. A separate Angular repo (`frontend.kopiyka`) consumes this API for the expense list, receipt upload and an analytics dashboard.

- Task tracker: Jira project **KOP** — https://specter-service.atlassian.net/jira/software/projects/KOP/boards/37 (epics KOP-1…KOP-10; each task has detailed specs and acceptance criteria — read the ticket before implementing).
- Git: finished work goes straight into `develop` and is pushed right away, one commit per ticket, no pull requests; releases `develop → main`. Put the Jira key in commit messages.
- Every piece of functionality needs tests, error paths included.
- User-facing text (bot messages, error messages) is in Ukrainian.

> Status: the repository is being bootstrapped. The stack, layout and commands below are the agreed plan from the Jira tickets — update this file when reality diverges.

## Stack

Python 3.12 · **uv** · FastAPI · aiogram 3 · SQLAlchemy 2.0 async + asyncpg · Alembic · PostgreSQL 16 · Pydantic v2 / pydantic-settings · Tesseract OCR (`pytesseract`) · zxing-cpp (QR) · pypdfium2 (PDF) · pytest + pytest-asyncio · ruff · mypy.

**No Docker** locally: PostgreSQL and Tesseract run natively (Homebrew: `tesseract`, `tesseract-lang`). No Redis/Celery.

**No AI/LLM for receipt recognition** — only local libraries and our own parsing rules.

## Commands

```bash
uv sync                                         # install deps
uv run uvicorn app.main:app --reload            # API + bot (polling) + receipt worker, one process
uv run alembic revision --autogenerate -m "msg" # new migration
uv run alembic upgrade head                     # apply migrations
uv run python -m app.scripts.seed               # idempotent default categories
uv run python -m app.scripts.export_openapi > openapi.json  # contract for the Angular client
uv run python -m app.scripts.seed_demo          # dev only: demo data + a one-time web login link, no bot needed

uv run pytest                                   # all tests (needs local DB kopiyka_test)
uv run pytest --cov                             # with a coverage report
uv run pytest tests/integration/test_expenses.py::test_create_expense -x   # single test
uv run ruff check . --fix && uv run ruff format .
uv run mypy app
```

Local DB setup: `createdb kopiyka && createdb kopiyka_test`, then `cp .env.example .env` and fill `DATABASE_URL`, `BOT_TOKEN`, `JWT_SECRET`.

## Architecture

```
app/main.py        FastAPI factory + lifespan: engine, Bot/Dispatcher, receipt worker
app/core/          settings, logging, JWT/security, domain exceptions
app/db/            Base (naming conventions), session, models/
app/repositories/  SQLAlchemy queries only; never commit
app/services/      business logic, shared by API and bot
app/api/v1/        routers + Pydantic schemas (separate from ORM models)
app/bot/           aiogram routers, keyboards, middlewares (thin handlers)
app/receipts/      storage, extractors/, worker, notifier
```

Key cross-cutting decisions:

- **One process runs everything**: FastAPI, the aiogram bot (polling in dev, webhook `POST /bot/webhook` in prod) and the receipt worker all start in the `lifespan`. Production must therefore run **a single uvicorn worker**, or polling and workers get duplicated.
- **API and bot share the service layer.** Bot handlers and API routers stay thin and call services. DB session and `user` reach bot handlers through aiogram middlewares (DI), not globals. Services raise domain exceptions from `app/core/exceptions.py`, and global handlers turn them into `{"error": {"code", "message", "details"}}`.
- **Receipt pipeline** (KOP-5): `ReceiptService.ingest()` is the single entry point for both bot and web uploads. It sniffs the MIME type from bytes, checks the size limit, dedups by sha256 per user, normalizes HEIC and large images, saves via the `Storage` protocol (local FS now, S3 later) and creates `Receipt(status=pending)`. The worker claims jobs straight from the `receipts` table with `FOR UPDATE SKIP LOCKED` (the DB is the queue). It runs extractors in order, **QR fiscal code → OCR (PDF text layer if present, otherwise Tesseract) + rule-based parser**, then merges results (QR wins for total/date), auto-categorizes, and creates `Expense` + `ReceiptItem`s. Statuses: `pending → processing → parsed → confirmed`, or `failed` / `duplicate`. Stuck `processing` jobs reset on startup; transient errors retry up to 3 times.
- **One purchase, one expense**: a card payment (monobank) and the receipt of the same purchase are merged by `PurchaseMatcher` (same amount and currency, within `MATCH_WINDOW` of the printed time, exactly one candidate); the second to arrive completes the first. Ambiguous matches stay separate.
- The worker reports results through a `ReceiptNotifier` protocol. The bot implementation edits the original "⏳ Обробляю..." message, so the worker never imports aiogram.
- **Auth**: identity comes from Telegram (`users.telegram_id`). The web client logs in with the Telegram Login Widget (HMAC check against `BOT_TOKEN`) or a one-time magic link from the bot's `/web`, and the backend issues JWT access/refresh tokens. Users only ever see their own rows; another user's resource returns 404, not 403.
- **Money** is `NUMERIC(12,2)` + ISO currency code, `Decimal` in Python, serialized as a string. Never use float. Foreign-currency expenses are converted into the user's `default_currency` as `expenses.amount_base` (NBU rates in `exchange_rates`, fetched by `RateSync` in the lifespan; every code path that sets amount/currency/spent_at must call `CurrencyService.apply`); analytics and base-currency budgets sum `amount_base`, and expenses without a rate yet are reported apart (`other_currencies`). Timestamps are `timestamptz` UTC. Analytics group by day/week/month in the **user's timezone** (`AT TIME ZONE`), and aggregations run in SQL, not Python.
- **Tests** run on real PostgreSQL (no SQLite: JSONB, `SKIP LOCKED` and `generate_series` are needed). Each test runs in a rolled-back transaction. OCR/QR extractors are faked in pipeline tests; the receipt parser is tested on saved OCR text fixtures.
- **Ops** (`deploy/`): systemd + nginx, no Docker, `deploy/deploy.sh` (also run by the tag-triggered `deploy.yml`), nightly `backup.sh`, `verify_restore.sh`. `SENTRY_DSN` turns Sentry on; `ADMIN_TELEGRAM_ID` gets a Telegram message after `FAILURE_ALERT_STREAK` failed recognitions in a row (`FailureAlerter`).
- Keep `operation_id`s stable (`{tag}_{name}`), since the Angular client is generated from `openapi.json`.
