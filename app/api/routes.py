# API layer - REST endpoints
# Everything except register/login needs a valid token (Depends(current_user)),
# and every query is limited to the logged-in user's own data.
from datetime import date
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.api.schemas import (AccountCreate, AccountOut, LoginIn, LogOut, RegisterIn,
                             SummaryOut, TokenOut, TransactionCreate, TransactionOut,
                             TransactionPage, TxStatus, TxType, UserOut)
from app.api.security import create_token, current_user, hash_password, verify_password
from app.config import settings
from app.data import repository
from app.data.database import get_db
from app.data.models import User
from app.messaging import kafka_client

router = APIRouter(prefix="/api")


# ---------- auth ----------

@router.post("/auth/register", response_model=TokenOut, status_code=201)
def register(body: RegisterIn, db: Session = Depends(get_db)):
    if repository.get_user_by_email(db, body.email):
        raise HTTPException(409, "this e-mail is already registered")
    user = repository.create_user(db, body.full_name, body.email, hash_password(body.password))
    return {"token": create_token(user.id), "user": user}


@router.post("/auth/login", response_model=TokenOut)
def login(body: LoginIn, db: Session = Depends(get_db)):
    user = repository.get_user_by_email(db, body.email)
    # same message for wrong e-mail and wrong password, so nobody can test which e-mails exist
    if user is None or not verify_password(body.password, user.password_hash):
        raise HTTPException(401, "wrong e-mail or password")
    return {"token": create_token(user.id), "user": user}


@router.get("/auth/me", response_model=UserOut)
def me(user: User = Depends(current_user)):
    return user


# ---------- accounts ----------

@router.post("/accounts", response_model=AccountOut, status_code=201)
def create_account(body: AccountCreate, user: User = Depends(current_user), db: Session = Depends(get_db)):
    return repository.create_account(db, user.id, body.name, body.currency, body.opening_balance)


@router.get("/accounts", response_model=list[AccountOut])
def list_accounts(user: User = Depends(current_user), db: Session = Depends(get_db)):
    return repository.list_accounts(db, user.id)


@router.get("/accounts/{account_id}", response_model=AccountOut)
def get_account(account_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    acc = repository.get_account(db, account_id, user.id)
    if acc is None:
        raise HTTPException(404, f"account {account_id} not found")
    return acc


# ---------- transactions ----------

@router.post("/transactions", response_model=TransactionOut, status_code=status.HTTP_202_ACCEPTED)
async def create_transaction(body: TransactionCreate, user: User = Depends(current_user),
                             db: Session = Depends(get_db)):
    """Saves the transaction as PENDING and sends an event to Kafka.
    The balance is changed later by the consumer, so we answer 202 Accepted."""
    if repository.get_account(db, body.account_id, user.id) is None:
        raise HTTPException(404, f"account {body.account_id} not found")

    tx = repository.create_transaction(db, body.account_id, body.type.value, body.amount,
                                       body.category, body.description)
    event = {
        "transaction_id": tx.id,
        "account_id": tx.account_id,
        "user_id": user.id,
        "type": tx.type,
        "amount": str(tx.amount),  # Decimal is not JSON, send as text
        "created_at": tx.created_at.isoformat(),
    }
    try:
        await kafka_client.publish(settings.topic_transactions, event, key=tx.account_id)
    except kafka_client.KafkaUnavailable:
        repository.mark_failed(db, tx, "message broker is not reachable, transaction was not processed")
        raise HTTPException(503, "message broker is not reachable, please try again later")
    return tx


@router.get("/transactions", response_model=TransactionPage)
def list_transactions(
    account_id: int | None = None,
    type: TxType | None = None,
    status: TxStatus | None = None,
    category: str | None = None,
    min_amount: Decimal | None = Query(None, ge=0),
    max_amount: Decimal | None = Query(None, ge=0),
    date_from: date | None = None,
    date_to: date | None = None,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    user: User = Depends(current_user),
    db: Session = Depends(get_db),
):
    if min_amount is not None and max_amount is not None and min_amount > max_amount:
        raise HTTPException(400, "min_amount can not be bigger than max_amount")
    if date_from and date_to and date_from > date_to:
        raise HTTPException(400, "date_from can not be after date_to")

    items, total = repository.list_transactions(
        db, user.id, account_id, type.value if type else None, status.value if status else None,
        category.lower() if category else None, min_amount, max_amount,
        date_from, date_to, limit, offset)
    return {"total": total, "limit": limit, "offset": offset, "items": items}


@router.get("/transactions/{tx_id}", response_model=TransactionOut)
def get_transaction(tx_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    tx = repository.get_transaction(db, tx_id, user.id)
    if tx is None:
        raise HTTPException(404, f"transaction {tx_id} not found")
    return tx


@router.get("/transactions/{tx_id}/logs", response_model=list[LogOut])
def get_transaction_logs(tx_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    if repository.get_transaction(db, tx_id, user.id) is None:
        raise HTTPException(404, f"transaction {tx_id} not found")
    return repository.get_logs(db, tx_id)


# ---------- report ----------

@router.get("/reports/summary", response_model=SummaryOut)
def report_summary(account_id: int | None = None, date_from: date | None = None,
                   date_to: date | None = None, user: User = Depends(current_user),
                   db: Session = Depends(get_db)):
    if date_from and date_to and date_from > date_to:
        raise HTTPException(400, "date_from can not be after date_to")
    if account_id is not None and repository.get_account(db, account_id, user.id) is None:
        raise HTTPException(404, f"account {account_id} not found")
    return repository.summary(db, user.id, account_id, date_from, date_to)


# ---------- for the demo ----------

@router.get("/messaging/activity")
def messaging_activity(user: User = Depends(current_user)):
    """Last Kafka messages of this user's transactions (kept in memory)."""
    mine = [m for m in kafka_client.recent_activity if m["value"].get("user_id") == user.id]
    return {"connected": kafka_client.is_connected(), "messages": mine}
