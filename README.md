# FinLog - Financial Transaction Logging Service

SENG315 / SENG451 Homework II - Group 7

A small system where users record money transactions (deposit, withdrawal, payment)
and see filtered lists and a summary report. Every new transaction is sent to Kafka
and processed in the background; the result is logged through a second Kafka topic.

| Layer | Technology | Folder | Owner |
|---|---|---|---|
| API | FastAPI (REST) + JWT login | `app/api/`, `app/main.py`, `ui/` | Emir Berk Alan |
| Messaging | Apache Kafka (aiokafka) | `app/messaging/` | Nourıa Mahamoud Osman |
| Data | SQLAlchemy ORM + PostgreSQL (SQLite locally) | `app/data/` | Ela Soydan |

## How it works

```
UI / Postman --HTTP--> FastAPI --(save PENDING)--> DB
                          |
                          +--> Kafka topic "transaction-events"
                                   |
                          processor consumer: check balance, update DB (COMPLETED / REJECTED)
                                   |
                                   +--> Kafka topic "transaction-logs"
                                            |
                                   log-writer consumer: save log row to DB
```
## Database tables

| Table | Main columns | Notes |
|---|---|---|
| users | id, full_name, email, password_hash | email is unique, only the hash of the password is saved |
| accounts | id, user_id, name, currency, balance | balance is Numeric(14,2), can not be negative (check constraint) |
| transactions | id, account_id, type, amount, category, status, reject_reason | amount must be > 0 (check constraint), status: PENDING / COMPLETED / REJECTED / FAILED |
| transaction_logs | id, transaction_id, event, message, source | one row for every step of a transaction |

Relations: a user has many accounts, an account has many transactions, a transaction has many logs.

Demo data for the presentation: `python -m scripts.seed_demo`
(users `ela.demo@example.com` and `emir.demo@example.com`, password `demo1234`)


## Kafka topics and consumer groups

| Topic | Producer | Consumer group | What the consumer does |
|---|---|---|---|
| transaction-events | API (key = account id) | finlog-processor | checks balance, sets COMPLETED / REJECTED, sends a log message |
| transaction-events | API | finlog-alert-watcher | writes a LARGE_AMOUNT log if amount >= `LARGE_AMOUNT_LIMIT` (default 10000) |
| transaction-logs | processor (key = transaction id) | finlog-log-writer | saves the log message to the database |

Two groups read the same topic, so every event goes to both of them (publish-subscribe).
A new feature like the alert watcher was added without changing the API.
Consumers commit the offset only after the message is handled (at-least-once delivery).

## Run on your computer

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
docker compose up -d          # local Kafka on localhost:9092
cp .env.example .env
uvicorn app.main:app --reload
```

Open http://localhost:8000 for the UI and http://localhost:8000/docs for the API docs.
Without `DATABASE_URL` a SQLite file (`finlog.db`) is used.

Test the Kafka settings: `python -m scripts.kafka_check`

## Tests

```bash
pytest -v
```

The tests use SQLite and a fake broker (`tests/conftest.py`), so they run without Kafka.

## Endpoints

All endpoints except register, login and /health need the header `Authorization: Bearer <token>`.

| Method | Path | What it does |
|---|---|---|
| POST | /api/auth/register | sign up, returns a token |
| POST | /api/auth/login | log in, returns a token |
| GET | /api/auth/me | the logged-in user |
| POST | /api/accounts | create account |
| GET | /api/accounts, /api/accounts/{id} | list / get accounts |
| POST | /api/transactions | new transaction (202, processed by Kafka consumer) |
| GET | /api/transactions | list with filters: account_id, type, status, category, min_amount, max_amount, date_from, date_to, limit, offset |
| GET | /api/transactions/{id} | one transaction |
| GET | /api/transactions/{id}/logs | log history of a transaction |
| GET | /api/reports/summary | totals, counts by status, spending by category |
| GET | /api/messaging/activity | last Kafka messages of my transactions (for the demo) |
| GET | /health | API, database and Kafka status |

Postman collection: `docs/FinLog.postman_collection.json`

## Deployment

See `docs/DEPLOY.md` (Aiven free Kafka + Aiven free PostgreSQL + Render free web service).
