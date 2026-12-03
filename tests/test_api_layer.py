# API layer tests (endpoints, login, validation, error handling)
from datetime import date, timedelta

from tests.conftest import register


def make_account(client, auth, balance=0, name="Main account"):
    r = client.post("/api/accounts", json={"name": name, "currency": "try", "opening_balance": balance},
                    headers=auth)
    assert r.status_code == 201, r.text
    return r.json()


# ---------- auth ----------

def test_register_login_and_me(client):
    r = client.post("/api/auth/register", json={"full_name": "Ela Soydan", "email": "Ela@Example.com",
                                                "password": "secret123"})
    assert r.status_code == 201
    assert r.json()["user"]["email"] == "ela@example.com"
    r = client.post("/api/auth/login", json={"email": "ela@example.com", "password": "secret123"})
    assert r.status_code == 200
    token = r.json()["token"]
    me = client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert me.json()["full_name"] == "Ela Soydan"


def test_register_validation_and_duplicate(client):
    r = client.post("/api/auth/register", json={"full_name": "E", "email": "not-an-email", "password": "123"})
    assert r.status_code == 422
    assert {d["field"] for d in r.json()["details"]} == {"full_name", "email", "password"}
    register(client, email="same@example.com")
    r = client.post("/api/auth/register", json={"full_name": "Other", "email": "same@example.com",
                                                "password": "secret123"})
    assert r.status_code == 409


def test_wrong_password_and_unknown_email_give_same_401(client):
    register(client, email="emir@example.com", password="secret123")
    a = client.post("/api/auth/login", json={"email": "emir@example.com", "password": "wrong!!"})
    b = client.post("/api/auth/login", json={"email": "nobody@example.com", "password": "secret123"})
    assert a.status_code == b.status_code == 401
    assert a.json() == b.json()


def test_password_is_not_stored_as_plain_text(client):
    register(client, email="hash@example.com", password="secret123")
    from app.data import repository
    from app.data.database import SessionLocal
    with SessionLocal() as db:
        stored = repository.get_user_by_email(db, "hash@example.com").password_hash
    assert "secret123" not in stored and stored.startswith("pbkdf2_sha256$")


def test_endpoints_need_login(client):
    for path in ["/api/accounts", "/api/transactions", "/api/reports/summary", "/api/messaging/activity"]:
        assert client.get(path).status_code == 401
    assert client.get("/api/accounts", headers={"Authorization": "Bearer fake.token.here"}).status_code == 401


def test_users_can_not_see_each_other(client, broker):
    emir = register(client, email="emir@example.com")
    ela = register(client, email="ela@example.com", name="Ela Soydan")
    acc = make_account(client, emir, 100)
    tx = client.post("/api/transactions", json={"account_id": acc["id"], "type": "DEPOSIT", "amount": 50},
                     headers=emir).json()

    assert client.get("/api/accounts", headers=ela).json() == []
    assert client.get(f"/api/accounts/{acc['id']}", headers=ela).status_code == 404
    assert client.get(f"/api/transactions/{tx['id']}", headers=ela).status_code == 404
    assert client.get(f"/api/transactions/{tx['id']}/logs", headers=ela).status_code == 404
    assert client.get("/api/transactions", headers=ela).json()["total"] == 0
    assert client.get("/api/messaging/activity", headers=ela).json()["messages"] == []
    # Ela can not add a transaction to Emir's account either
    r = client.post("/api/transactions", json={"account_id": acc["id"], "type": "WITHDRAWAL", "amount": 10},
                    headers=ela)
    assert r.status_code == 404
    # Emir still sees his own data
    assert client.get("/api/transactions", headers=emir).json()["total"] == 1
    assert len(client.get("/api/messaging/activity", headers=emir).json()["messages"]) > 0


# ---------- accounts ----------

def test_create_and_get_account(client, auth):
    acc = make_account(client, auth, 100)
    assert acc["currency"] == "TRY"
    r = client.get(f"/api/accounts/{acc['id']}", headers=auth)
    assert r.status_code == 200 and r.json()["balance"] == "100.00"
    assert len(client.get("/api/accounts", headers=auth).json()) == 1


def test_account_validation(client, auth):
    r = client.post("/api/accounts", json={"name": " ", "currency": "GBP", "opening_balance": -5}, headers=auth)
    assert r.status_code == 422
    fields = {d["field"] for d in r.json()["details"]}
    assert {"name", "currency", "opening_balance"} <= fields


def test_unknown_account_gives_404(client, auth):
    r = client.get("/api/accounts/42", headers=auth)
    assert r.status_code == 404
    assert r.json() == {"error": "account 42 not found"}


# ---------- transactions ----------

def test_post_transaction_returns_202_and_is_processed(client, broker, auth):
    acc = make_account(client, auth)
    r = client.post("/api/transactions", json={"account_id": acc["id"], "type": "DEPOSIT",
                                               "amount": "1500.00", "category": "salary",
                                               "description": "november salary"}, headers=auth)
    assert r.status_code == 202
    assert r.json()["status"] == "PENDING"   # answer is sent before the consumer works
    tx = client.get(f"/api/transactions/{r.json()['id']}", headers=auth).json()
    assert tx["status"] == "COMPLETED"


def test_transaction_validation_errors(client, broker, auth):
    acc = make_account(client, auth)
    bad = [
        {"account_id": acc["id"], "type": "DEPOSIT", "amount": -10},
        {"account_id": acc["id"], "type": "DEPOSIT", "amount": 0},
        {"account_id": acc["id"], "type": "DEPOSIT", "amount": "12.345"},
        {"account_id": acc["id"], "type": "STEAL", "amount": 10},
        {"account_id": acc["id"], "type": "DEPOSIT", "amount": 10, "category": "casino"},
        {"type": "DEPOSIT", "amount": 10},
    ]
    for body in bad:
        r = client.post("/api/transactions", json=body, headers=auth)
        assert r.status_code == 422, body
        assert r.json()["error"] == "invalid input"
    assert broker.messages == []  # nothing invalid reached Kafka


def test_transaction_for_missing_account(client, broker, auth):
    r = client.post("/api/transactions", json={"account_id": 99, "type": "DEPOSIT", "amount": 5}, headers=auth)
    assert r.status_code == 404


def test_broker_down_gives_503_and_failed_status(client, broker, auth):
    acc = make_account(client, auth)
    broker.down = True
    r = client.post("/api/transactions", json={"account_id": acc["id"], "type": "DEPOSIT", "amount": 5},
                    headers=auth)
    assert r.status_code == 503
    page = client.get("/api/transactions", params={"status": "FAILED"}, headers=auth).json()
    assert page["total"] == 1
    logs = client.get(f"/api/transactions/{page['items'][0]['id']}/logs", headers=auth).json()
    assert logs[-1]["event"] == "FAILED"


def test_list_with_filters(client, broker, auth):
    acc = make_account(client, auth)
    for t, a in [("DEPOSIT", 500), ("PAYMENT", 40), ("PAYMENT", 900), ("WITHDRAWAL", 100)]:
        client.post("/api/transactions", json={"account_id": acc["id"], "type": t, "amount": a}, headers=auth)

    def total(**p):
        return client.get("/api/transactions", params={"account_id": acc["id"], **p}, headers=auth).json()["total"]

    assert total() == 4
    assert total(type="PAYMENT") == 2
    assert total(status="REJECTED") == 1       # 900 payment, balance was not enough
    assert total(min_amount=100, max_amount=500) == 2
    assert total(date_from=str(date.today())) == 4
    assert total(date_to=str(date.today() - timedelta(days=1))) == 0
    page = client.get("/api/transactions", params={"limit": 2, "offset": 0}, headers=auth).json()
    assert len(page["items"]) == 2 and page["total"] == 4


def test_bad_filters(client, auth):
    def get(**p):
        return client.get("/api/transactions", params=p, headers=auth).status_code
    assert get(min_amount=50, max_amount=10) == 400
    assert get(date_from="2026-12-01", date_to="2026-11-01") == 400
    assert get(date_from="yesterday") == 422
    assert get(type="LOAN") == 422
    assert get(limit=1000) == 422


def test_summary_endpoint(client, broker, auth):
    acc = make_account(client, auth)
    client.post("/api/transactions", json={"account_id": acc["id"], "type": "DEPOSIT", "amount": 300}, headers=auth)
    client.post("/api/transactions", json={"account_id": acc["id"], "type": "PAYMENT", "amount": 75,
                                           "category": "bills"}, headers=auth)
    s = client.get("/api/reports/summary", params={"account_id": acc["id"]}, headers=auth).json()
    assert s["total_deposit"] == "300.00"
    assert s["net"] == "225.00"
    assert s["spending_by_category"] == {"bills": "75.00"}
    assert client.get("/api/reports/summary", params={"account_id": 555}, headers=auth).status_code == 404


def test_health_and_ui(client):
    h = client.get("/health").json()
    assert h["database"] == "ok" and h["kafka"] == "down"  # no broker in tests
    assert "FinLog" in client.get("/").text
