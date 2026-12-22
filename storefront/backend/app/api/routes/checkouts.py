"""API v1.0: session, checkouts and cancellations (architecture slides 63, 64, 93 to 95). GET and cancel of an order are in orders.py."""
from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from app.api.deps import acting_as
from app.core.errors import ErrorResponse
from app.db.session import get_db
from app.models.employee import Employee
from app.models.user import CUSTOMER, User
from app.schemas.checkout import CheckoutIn
from app.services import checkouts as service

router = APIRouter(tags=["API v1.0"])


@router.get("/session", summary="The warehouse run and the catalog revision to send with a checkout")
def session(db: Session = Depends(get_db)):
    return service.session(db)


@router.post(
    "/checkouts", status_code=201, summary="Place one order, all lines or none",
    description="201 only after the order and its stock are committed. The same `checkout_id` and content sent again gets the recorded answer. "
                "A refusal is final for that ID: send a changed cart with a new one.",
    responses={409: {"model": ErrorResponse, "description": "`reason_code`: STOCK_SHORT, STALE_CATALOG, STALE_RUN or IDEMPOTENCY_CONFLICT."},
               422: {"model": ErrorResponse, "description": "Invalid cart, or a SKU that is not in this catalog (SKU_NOT_ORDERABLE)."},
               503: {"model": ErrorResponse, "description": "The warehouse is recovering (RECOVERY_HOLD): send it again later."}},
)
def checkout(data: CheckoutIn, db: Session = Depends(get_db), user: User = Depends(acting_as(CUSTOMER))):
    status, body = service.checkout(db, user, data)
    return JSONResponse(body, status_code=status)


@router.get("/checkouts/{checkout_id}", summary="What became of a checkout (use it after a timeout, before trying again)")
def checkout_status(checkout_id: str, run_id: str | None = None, db: Session = Depends(get_db),
                    user: User | Employee = Depends(acting_as(CUSTOMER, any_role=True))):
    return service.checkout_status(db, checkout_id, run_id, user)


@router.get("/cancellations/{cancellation_id}", summary="RETURNING, COMPLETED, or REJECTED with the reason")
def cancellation_status(cancellation_id: str, run_id: str | None = None, db: Session = Depends(get_db),
                        user: User | Employee = Depends(acting_as(CUSTOMER, any_role=True))):
    return service.cancellation_status(db, cancellation_id, run_id, user)
