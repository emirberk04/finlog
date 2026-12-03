import os
import tempfile

# use a fresh SQLite file and no real broker for the tests
_db = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
os.environ["DATABASE_URL"] = f"sqlite:///{_db.name}"
os.environ["KAFKA_ENABLED"] = "false"

import pytest
from fastapi.testclient import TestClient

from app.data.database import Base, engine
from app.main import app
from app.messaging import consumer, kafka_client


@pytest.fixture(autouse=True)
def clean_db():
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    kafka_client.recent_activity.clear()
    yield


class FakeBroker:
    """Works like Kafka for the tests: every published message goes to a list
    and is given to the right consumer function right away."""

    def __init__(self):
        self.messages = []   # (topic, key, value)
        self.down = False

    async def publish(self, topic, value, key=None):
        if self.down:
            raise kafka_client.KafkaUnavailable("broker is down (test)")
        self.messages.append((topic, key, value))
        kafka_client.remember("sent", topic, value)
        kafka_client.remember("received", topic, value)
        if topic == "transaction-events":
            log_msg = consumer.handle_transaction_event(value)
            if log_msg:
                await self.publish("transaction-logs", log_msg, key=log_msg["transaction_id"])
        elif topic == "transaction-logs":
            consumer.handle_log_event(value)

    def topic(self, name):
        return [m for m in self.messages if m[0] == name]


@pytest.fixture
def broker(monkeypatch):
    b = FakeBroker()
    monkeypatch.setattr(kafka_client, "publish", b.publish)
    return b


@pytest.fixture
def client():
    with TestClient(app) as c:
        yield c


def register(client, email="emir@example.com", name="Emir Berk Alan", password="secret123"):
    r = client.post("/api/auth/register", json={"full_name": name, "email": email, "password": password})
    assert r.status_code == 201, r.text
    return {"Authorization": f"Bearer {r.json()['token']}"}


@pytest.fixture
def auth(client):
    """headers of a logged-in user"""
    return register(client)


@pytest.fixture
def user_id():
    # helper for data layer tests: makes a user directly in the database
    from app.data import repository
    from app.data.database import SessionLocal
    with SessionLocal() as db:
        return repository.create_user(db, "Test User", "test@example.com", "x").id
