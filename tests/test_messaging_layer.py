# Messaging layer tests (event format + both consumers)
from decimal import Decimal

from app.data import repository
from app.data.database import SessionLocal
from app.messaging import consumer


def _pending_tx(user_id, type_="DEPOSIT", amount="100", start="0"):
    with SessionLocal() as db:
        acc = repository.create_account(db, user_id, "A", "TRY", Decimal(start))
        tx = repository.create_transaction(db, acc.id, type_, Decimal(amount), "other", "")
        return acc.id, tx.id


def test_processor_completes_event_and_returns_log_message(user_id):
    acc_id, tx_id = _pending_tx(user_id, "DEPOSIT", "100")
    log_msg = consumer.handle_transaction_event({"transaction_id": tx_id})
    assert log_msg["event"] == "COMPLETED"
    assert log_msg["transaction_id"] == tx_id
    assert "user_id" in log_msg
    assert "new balance 100" in log_msg["message"]


def test_processor_skips_duplicate_and_unknown_events(user_id):
    _, tx_id = _pending_tx(user_id)
    assert consumer.handle_transaction_event({"transaction_id": tx_id}) is not None
    assert consumer.handle_transaction_event({"transaction_id": tx_id}) is None   # duplicate
    assert consumer.handle_transaction_event({"transaction_id": 9999}) is None    # unknown


def test_log_writer_saves_log_row(user_id):
    _, tx_id = _pending_tx(user_id)
    ok = consumer.handle_log_event({"transaction_id": tx_id, "event": "COMPLETED",
                                    "message": "done", "source": "processor"})
    assert ok
    with SessionLocal() as db:
        events = [l.event for l in repository.get_logs(db, tx_id)]
    assert events == ["CREATED", "COMPLETED"]


def test_log_writer_ignores_log_for_missing_transaction():
    assert consumer.handle_log_event({"transaction_id": 777, "event": "X", "message": "m"}) is False


def test_full_event_flow_through_both_topics(client, broker, auth):
    acc = client.post("/api/accounts", json={"name": "Main", "opening_balance": 50}, headers=auth).json()
    r = client.post("/api/transactions", json={"account_id": acc["id"], "type": "PAYMENT",
                                               "amount": 20, "category": "food"}, headers=auth)
    tx_id = r.json()["id"]
    me = client.get("/api/auth/me", headers=auth).json()

    # 1 event on the transactions topic with the expected fields
    events = broker.topic("transaction-events")
    assert len(events) == 1
    topic, key, value = events[0]
    assert key == acc["id"]
    assert value["transaction_id"] == tx_id and value["amount"] == "20.00"
    assert value["user_id"] == me["id"]

    # the processor sent 1 message to the log topic
    assert len(broker.topic("transaction-logs")) == 1

    # and the log writer stored it
    logs = client.get(f"/api/transactions/{tx_id}/logs", headers=auth).json()
    assert [(l["event"], l["source"]) for l in logs] == [("CREATED", "api"), ("COMPLETED", "processor")]
    assert client.get(f"/api/accounts/{acc['id']}", headers=auth).json()["balance"] == "30.00"


def test_alert_watcher_logs_large_amount(user_id):
    _, tx_id = _pending_tx(user_id, "DEPOSIT", "25000")
    event = {"transaction_id": tx_id, "type": "DEPOSIT", "amount": "25000.00"}
    assert consumer.handle_large_amount(event) is True
    with SessionLocal() as db:
        logs = repository.get_logs(db, tx_id)
        assert logs[-1].event == "LARGE_AMOUNT"
        assert logs[-1].source == "alert"


def test_alert_watcher_ignores_small_amount(user_id):
    _, tx_id = _pending_tx(user_id, "DEPOSIT", "50")
    event = {"transaction_id": tx_id, "type": "DEPOSIT", "amount": "50.00"}
    assert consumer.handle_large_amount(event) is False
    with SessionLocal() as db:
        assert [l.event for l in repository.get_logs(db, tx_id)] == ["CREATED"]
