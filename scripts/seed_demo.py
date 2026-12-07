# Fills the database with demo data for the presentation.
# Run:  python -m scripts.seed_demo
# It uses the same DATABASE_URL as the app (.env file or SQLite).
# Transactions are processed here directly, so Kafka is not needed.
from decimal import Decimal

from app.api.security import hash_password
from app.data import repository
from app.data.database import SessionLocal, init_db

DEMO_PASSWORD = "demo1234"

USERS = [
    ("Ela Demo", "ela.demo@example.com"),
    ("Emir Demo", "emir.demo@example.com"),
]

# (type, amount, category, description)
TRANSACTIONS = [
    ("DEPOSIT", "15000", "salary", "monthly salary"),
    ("PAYMENT", "6500", "rent", "house rent"),
    ("PAYMENT", "850", "food", "market"),
    ("PAYMENT", "420", "bills", "electricity"),
    ("WITHDRAWAL", "1000", "other", "cash"),
    ("PAYMENT", "20000", "shopping", "new laptop"),  # bigger than balance -> REJECTED
]


def seed():
    init_db()
    with SessionLocal() as db:
        for full_name, email in USERS:
            if repository.get_user_by_email(db, email):
                print(f"{email} already exists, skipped")
                continue
            user = repository.create_user(db, full_name, email, hash_password(DEMO_PASSWORD))
            acc = repository.create_account(db, user.id, "Main account", "TRY", Decimal("0"))
            repository.create_account(db, user.id, "Savings", "EUR", Decimal("250"))
            for type_, amount, category, description in TRANSACTIONS:
                tx = repository.create_transaction(db, acc.id, type_, Decimal(amount),
                                                   category, description)
                tx = repository.process_transaction(db, tx.id)
                repository.add_log(db, tx.id, tx.status, f"{tx.type} of {tx.amount} {tx.status.lower()}",
                                   "seed")
            print(f"created {email} (password: {DEMO_PASSWORD})")


if __name__ == "__main__":
    seed()
