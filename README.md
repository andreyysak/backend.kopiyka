# Kopiyka backend

Трекер витрат: користувач надсилає фото, скріншот або PDF чека Telegram-боту, бекенд розпізнає його і створює витрату з позиціями. Цей самий API використовує веб-клієнт `frontend.kopiyka`.

Задачі: Jira, проєкт **KOP**.

**Зараз готово:** авторизація (бот, JWT, вхід через Telegram), REST API категорій, витрат і бюджетів з експортом у CSV, розпізнавання чеків (QR і OCR), витрати текстом у боті, звіти й аналітика, оплати monobank, конвертація валют за курсом НБУ, моніторинг і файли для деплою. Не завершено: розпізнавання українських чеків і банківських скріншотів (чекає на реальні зразки) та фронтенд.

## Запуск з нуля (macOS)

Docker не потрібен.

```bash
git clone git@github.com:andreyysak/backend.kopiyka.git && cd backend.kopiyka
```

1. PostgreSQL 16 і uv:

   ```bash
   brew install postgresql@16 uv
   brew services start postgresql@16
   export PATH="$(brew --prefix postgresql@16)/bin:$PATH"   # createdb, psql
   ```

   Для розпізнавання чеків (коли з'явиться) також `brew install tesseract tesseract-lang`.

2. Бази для розробки та тестів:

   ```bash
   createdb kopiyka && createdb kopiyka_test
   ```

3. Налаштування:

   ```bash
   cp .env.example .env
   ```

   Обов'язково заповніть у `.env`:

   | Змінна | Значення |
   | --- | --- |
   | `DATABASE_URL` | замініть `YOUR_USER` на свій логін macOS (команда `whoami`) |
   | `BOT_TOKEN` | створіть бота в [@BotFather](https://t.me/BotFather) командою `/newbot` |
   | `JWT_SECRET` | `openssl rand -hex 32` |

4. Залежності, схема БД, дефолтні категорії:

   ```bash
   uv sync
   uv run alembic upgrade head
   uv run python -m app.scripts.seed
   ```

5. Запуск API та бота (один процес):

   ```bash
   uv run uvicorn app.main:app --reload
   ```

   Перевірка: <http://localhost:8000/health> відповідає `{"status":"ok","db":"ok"}`, Swagger: <http://localhost:8000/docs>.

Якщо змінної бракує, застосунок не стартує і називає її в помилці.

### Оплати monobank (необов'язково)

Застосунок може сам перетворювати списання з вашої картки на витрати. Це працює лише для власних рахунків (і родини): особистий API monobank не можна використовувати для сервісу, яким користуються інші люди.

1. Отримайте токен на https://api.monobank.ua/ і впишіть у `.env` як `MONOBANK_TOKEN`.
2. У `MONOBANK_TELEGRAM_ID` вкажіть свій числовий Telegram id і напишіть боту `/start`.
3. Запустіть застосунок. Перший раз буде завантажено останні 31 добу; monobank дозволяє один запит виписки на хвилину, тож це триває близько хвилини на кожен рахунок.

Не стають витратами: надходження, перекази між своїми рахунками та в банки, зняття готівки.

### Витрати текстом у боті

`250 кава`, `45,5$ netflix`, `вчора 300 таксі`, `07.12.2026 90 аптека` або покроково через `/add`; `/cancel` виходить із будь-якого діалогу.

Стан діалогів зберігається в пам'яті процесу: після перезапуску незавершений `/add` чи редагування треба почати знову.

### Звіти в боті

`/today`, `/week`, `/month` — сума за період у вашій основній валюті, топ-5 категорій і порівняння з таким самим проміжком попереднього періоду. Витрати в інших валютах конвертуються за курсом НБУ; ті, для яких курсу ще немає, показуються окремим рядком і в суму не входять. `/categories` — категорії та створення нової, `/help` — усі команди.

### Обмеження та webhook

- `RECEIPTS_DAILY_LIMIT` (50) — скільки нових чеків користувач може завантажити за добу, ботом і через API разом.
- `THROTTLE_RATE` (1) і `THROTTLE_BURST` (20) — захист бота від потоку повідомлень: короткий сплеск проходить, зайве відкидається.
- `ALLOWED_TELEGRAM_IDS` — на час закритого тестування пускати лише цих людей (бот і веб); порожньо — усіх.
- У prod задайте `BOT_MODE=webhook`, `WEBHOOK_BASE_URL` (https) і `WEBHOOK_SECRET`: Telegram надсилатиме оновлення на `POST /bot/webhook`.

### Аналітика

`GET /api/v1/analytics/summary?period=day|week|month&date=2026-12-01` (за замовчуванням поточний місяць) або `?date_from=…&date_to=…`. Суми в основній валюті користувача (див. «Валюти»), періоди — за його таймзоною. Поки період триває, порівняння йде з тим самим проміжком попереднього.

Для графіків: `analytics/by-category?date_from&date_to`, `analytics/timeseries?date_from&date_to&granularity=day|week|month&category_id=` (порожні інтервали — нулі) та `analytics/heatmap?year=2026`.

Топи: `analytics/top-merchants?date_from&date_to&limit=10` (різні написання відомих магазинів об'єднуються, словник — `app/services/merchants.py`) та `analytics/top-items?date_from&date_to&sort=total|count&limit=20`.

### Бюджети

`/api/v1/budgets` — місячні ліміти: загальний і по категоріях; прогрес — `analytics/budgets?month=2026-12`. Бюджет в основній валюті користувача враховує всі витрати, конвертовані за курсом дня; бюджет в іншій валюті — лише витрати в ній. Коли за поточний місяць витрачено 80% або більше 100%, бот надсилає по одному попередженню (перевірка раз на `BUDGET_CHECK_SECONDS`).

### Валюти

Чеки приходять у різних валютах, тож кожна витрата отримує `amount_base` — суму в основній валюті користувача (`default_currency`) за курсом НБУ на день покупки (за його таймзоною; крос-курс через гривню). Курси (`exchange_rates`) завантажуються у фоні раз на `RATES_SYNC_HOURS` (6); при першому запуску — за останні 31 день. Якщо курсу ще немає, `amount_base` порожній і витрата не потрапляє в суми, доки курс не з'явиться. Зміна основної валюти чи таймзони перераховує всі витрати.

### Картка й чек однієї покупки

Оплата карткою (monobank) і фото чека тієї самої покупки зливаються в одну витрату: збігаються сума й валюта, час у межах `MATCH_WINDOW` (30 хв, `app/services/matching.py`), кандидат один. Хто прийшов другим, доповнює першого: банк дає суму й точний час, чек — продавця й позиції. Неоднозначний збіг не зливається.

### Експлуатація

Деплой без Docker (systemd, nginx, certbot, `deploy/deploy.sh`, деплой по тегу `v*`) — у [`deploy/README.md`](deploy/README.md); щоденні бекапи й перевірка відновлення — у [`deploy/BACKUP.md`](deploy/BACKUP.md). Необов'язкові змінні: `SENTRY_DSN` (помилки API, бота й воркера) та `ADMIN_TELEGRAM_ID` (повідомлення, коли `FAILURE_ALERT_STREAK` розпізнавань поспіль закінчилися невдачею).

### Контракт API для фронтенду

`openapi.json` у корені — контракт, з якого генерується Angular-клієнт. Після зміни роутів чи схем оновіть його (тест перевіряє, що він актуальний):

```bash
uv run python -m app.scripts.export_openapi > openapi.json
```

### Вхід у веб-кабінет локально

Telegram Login Widget потребує домену, тому на `localhost` користуйтесь посиланням з бота: напишіть йому `/web`, візьміть `token` з посилання та обміняйте на JWT (посилання одноразове, діє 5 хвилин):

```bash
curl -X POST localhost:8000/api/v1/auth/token-login -H 'Content-Type: application/json' -d '{"token":"..."}'
```

## Тести та якість коду

```bash
uv run pytest                                    # усі тести
uv run pytest --cov                              # покриття; нижче 100% — помилка
uv run pytest tests/integration/test_budgets.py -x
uv run ruff check . --fix && uv run ruff format .
uv run mypy app
uv run pre-commit install                        # перевірки перед кожним комітом
```

Тести працюють на справжньому PostgreSQL (база `kopiyka_test`), самі накатують міграції та відкочують зміни. Інше підключення: `TEST_DATABASE_URL=postgresql+asyncpg://...`. Базу, токен бота й секрет для тестів задає `tests/conftest.py`, а не `.env`.

## Міграції

```bash
uv run alembic revision --autogenerate -m "опис"   # після зміни моделей
uv run alembic upgrade head
uv run alembic downgrade -1
```

Перегляньте згенерований файл перед комітом. Autogenerate не видаляє PostgreSQL-enum у `downgrade()`: додайте `sa.Enum(name="...").drop(op.get_bind())` вручну. Тест `test_migrations.py` падає, якщо моделі й міграції розійшлися.

Python закріплено на 3.12 (`.python-version`, CI): від 3.13 текст статусу 422 у `openapi.json` інший, і тест контракту падає.

## Архітектура

```
app/main.py        фабрика FastAPI та lifespan: engine, бот, воркер чеків, фонові задачі
app/core/          налаштування, логування, доменні винятки
app/db/            Base, сесії, моделі
app/repositories/  лише SQL-запити, без commit
app/services/      бізнес-логіка, спільна для API та бота
app/api/           роутери FastAPI, формат помилок, middleware
app/bot/           aiogram: тонкі хендлери, middleware
app/receipts/      сховище, екстрактори, воркер
migrations/        Alembic
```

- API та бот викликають той самий сервісний шар; транзакцією керує запит або update.
- Помилки API мають один формат: `{"error": {"code", "message", "details"}}`.
- Гроші: `Decimal` / `NUMERIC(12,2)`, ніколи float. Час: `timestamptz` в UTC.
- У prod потрібен **один** воркер uvicorn: бот живе в тому ж процесі.

## Git

Готова задача одним комітом одразу йде в `develop`, без pull request; реліз: `develop → main`. Ключ задачі пишіть у повідомленні коміту. Новий функціонал додається разом із тестами.
