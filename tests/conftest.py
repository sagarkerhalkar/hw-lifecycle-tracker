import pytest

from app import create_app, util


@pytest.fixture
def app(tmp_path, monkeypatch):
    monkeypatch.setenv("HWTRACK_DATA_DIR", str(tmp_path / "data"))  # backups, photos, logs stay inside the test
    from app.services import users as _users

    _users._fails.clear()  # wrong-password counters are kept in memory; start each test clean
    app = create_app({"TESTING": True, "DATABASE": str(tmp_path / "test.db"), "API_KEY": "test-key",
                      "SECRET_KEY": "test", "TELEGRAM_WEBHOOK_SECRET": "tg-secret"})
    with app.app_context():
        yield app
    util.NOW_OVERRIDE = None


@pytest.fixture
def client(app):
    return app.test_client()


@pytest.fixture
def staff(client):
    client.post("/login", data={"user": "admin", "password": "admin"})
    return client


@pytest.fixture
def acme(app):
    """A customer with two laptops bought today."""
    from app.services import assets as A
    from app.services import invoicing

    cid = A.create_customer("Acme", "9876543210", "it@acme.example")
    pid = A.get_or_create_product("Dell", "Latitude 5440", "laptop", 36)
    invoicing.create_invoice(cid, [{"product_id": pid, "qty": 2, "unit_price": 60000, "serials": "SNA1 SNA2"}])
    return cid
