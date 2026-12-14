from sqlalchemy import func, select

from app.db.seed import seed_demo_data
from app.db.session import SessionLocal
from app.models import Employee, ImportJob, Load, Order, Product, StockLocation, Transport, User
from tests.conftest import API


def counts(db):
    return {m.__name__: db.scalar(select(func.count()).select_from(m)) for m in (User, Employee, Product, StockLocation, Order, ImportJob)}


def test_the_demo_data_is_seeded_once_and_the_demo_logins_work(client):
    with SessionLocal() as db:
        seed_demo_data(db)
        first = counts(db)
        seed_demo_data(db)  # a second run changes nothing
        assert counts(db) == first
    assert first["User"] == 4 and first["Employee"] == 1 and first["Product"] == 40 and first["StockLocation"] == 46 and first["Order"] == 10 and first["ImportJob"] == 1
    with SessionLocal() as db:  # a fresh database has work for the forklifts too
        assert db.scalar(select(func.count()).select_from(Load).where(Load.kind == "pallet")) == 2
        assert set(db.scalars(select(Transport.source))) == {"ASRS_OUT", "INBOUND_OUT"}

    assert client.post(f"{API}/auth/login", json={"email": "customer@storefront.test", "password": "customer123"}).status_code == 200
    token = client.post(f"{API}/admin/auth/login", json={"identity": "EMP-1001", "password": "admin1234"}).json()["token"]
    orders = client.get(f"{API}/orders", headers={"Authorization": f"Bearer {token}"}).json()
    assert len(orders) == 10 and orders[0]["id"] > orders[-1]["id"]
    assert {o["shipping"]["city"] for o in orders} >= {"Pune", "Mumbai", "Bengaluru", "Delhi"}
    product = next(p for p in client.get(f"{API}/products").json() if p["sku"].startswith("10001-"))
    assert product["name"] == "Dove Intense Repair Shampoo" and product["brand"] == "Dove" and product["businessGroup"] == "Beauty & Well being"
    assert product["image"] == "/products/shampoo.jpg"
    channels = [p["channel"] for p in client.get(f"{API}/products").json()]
    assert channels.count("retail") == 20 and channels.count("bulk") == 20  # the larger pack sizes are the bulk catalog
