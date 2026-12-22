from fastapi import APIRouter

from app.api.routes import admin_auth, auth, checkouts, health, imports, orders, payments, products, simulation, users

api_router = APIRouter()
for module in (health, auth, admin_auth, products, orders, checkouts, payments, imports, users, simulation):
    api_router.include_router(module.router)
