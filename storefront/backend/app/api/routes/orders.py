from fastapi import APIRouter, Depends, Response
from fastapi.responses import JSONResponse
from pydantic import Field
from sqlalchemy.orm import Session

# from app.api.deps import current_user, require_admin, require_customer
from app.api.deps import acting_as
from app.core.errors import COMMON_ERRORS, ErrorResponse
from app.db.session import get_db
from app.models.employee import Employee
from app.models.user import ADMIN, CUSTOMER, User
from app.schemas.common import CamelModel
from app.schemas.checkout import CancellationIn
from app.schemas.order import OrderCreate, OrderOut, StepUpdate
from app.services import orders as service
from app.services import checkouts, order_api

router = APIRouter(prefix="/orders", tags=["Orders"])
AUTH_ERRORS = {k: COMMON_ERRORS[k] for k in (422,)}  # was (401, 403, 422) while auth was on
NOT_FOUND = {404: {"model": ErrorResponse, "description": "No order with this number."}}


@router.get(
    "", response_model=list[OrderOut], response_model_exclude_none=True, summary="List orders",
    description="A customer gets their own orders, an admin gets everyone's. Newest first. Deleted orders are left out.",
)
def list_orders(
    db: Session = Depends(get_db),
    user: User | Employee = Depends(acting_as(ADMIN, any_role=True)),  # auth disabled, was Depends(current_user)
):
    return [service.to_out(o) for o in service.list_orders(db, user)]


@router.post(
    "", response_model=list[OrderOut], response_model_exclude_none=True, status_code=201, summary="Place an order (checkout)",
    description=(
        "Creates one order per channel (retail, bulk) that has items. **The server prices the order itself** from its catalog and checks stock; "
        "the names and prices in the request are ignored. `paymentRef` must be a successful payment of this customer (`POST /payments`) for exactly "
        "the total, and can only be used once: sending the same checkout again returns the same orders (200), a different one is refused (409). "
        "Stock is taken from the products, and each order gets a load (CARTON_ or PALLET_) for the warehouse."
    ),
    responses=AUTH_ERRORS | {
        402: {"model": ErrorResponse, "description": "No successful payment found for this customer and reference."},
        409: {"model": ErrorResponse, "description": "An item is out of stock or gone, the payment was already used, or the total changed since the payment."},
    },
)
def create_orders(
    data: OrderCreate,
    response: Response,
    db: Session = Depends(get_db),
    user: User = Depends(acting_as(CUSTOMER)),  # auth disabled, was Depends(require_customer)
):
    orders, new = service.create_orders(db, user, data)
    if not new:
        response.status_code = 200  # the same checkout sent again: the orders it already made
    return [service.to_out(o) for o in orders]


@router.post(
    "/{order_id}/cancel", response_model=OrderOut | dict, response_model_exclude_none=True, summary="Cancel an order",
    description=(
        "A customer cancels their own order (an admin any order). Before the warehouse accepts it, it is cancelled at once and the stock "
        "is put back (`commitment` cancelled). Once accepted it becomes `cancelling` until the warehouse confirms it removed the load. "
        "Once committed (picked up, on a trolley) it can no longer be cancelled (409). Cancelling twice is fine. "
        "With a body (API v1.0: `cancellation_id`, `run_id`, `expected_order_revision`) the answer is 202 and `GET /cancellations/{id}` follows it."
    ),
    responses=AUTH_ERRORS | NOT_FOUND | {409: {"model": ErrorResponse, "description": "The warehouse already has it."}},
)
def cancel_order(
    order_id: str,
    data: CancellationIn | None = None,
    db: Session = Depends(get_db),
    user: User | Employee = Depends(acting_as(CUSTOMER, any_role=True)),
):
    if data is not None:
        status, body = checkouts.cancel(db, order_id, user, data)
        return JSONResponse(body, status_code=status)
    return service.to_out(order_api.cancel(db, order_id, user))


@router.get("/{order_id}", summary="An order's state and revision (API v1.0)", responses=NOT_FOUND)
def order_status(order_id: str, db: Session = Depends(get_db), user: User | Employee = Depends(acting_as(CUSTOMER, any_role=True))):
    return checkouts.order_status(db, order_id, user)


class ReturnLine(CamelModel):
    sku: str = Field(min_length=1, max_length=60)
    qty: int = Field(ge=1, le=10_000)


class ReturnIn(CamelModel):
    lines: list[ReturnLine] = Field(min_length=1, max_length=100)


@router.post(
    "/{order_id}/returns", status_code=201, summary="Return units of an order",
    description="A customer returns units of their own order (an admin any order) once it is ready for dispatch: never more of a SKU "
                "than was ordered, counting earlier returns that were not rejected (409). The warehouse inspects what comes back and "
                "decides: accepted units are sellable again, uncertain ones go to quarantine.",
    responses=AUTH_ERRORS | NOT_FOUND | {409: {"model": ErrorResponse, "description": "Not dispatched yet, or more than can be returned."}},
)
def request_return(
    order_id: str,
    body: ReturnIn,
    db: Session = Depends(get_db),
    user: User | Employee = Depends(acting_as(CUSTOMER, any_role=True)),
):
    return order_api.request_return(db, order_id, user, [line.model_dump() for line in body.lines])


@router.patch(
    "/{order_id}", response_model=OrderOut, response_model_exclude_none=True, summary="Change an order's status",
    description="Admin: moves the order to a fulfilment step (0 Confirmed, 1 Preparing, 2 Packed, 3 Ready for dispatch). The customer sees it on their next load.",
    responses=AUTH_ERRORS | NOT_FOUND,
)
def set_order_step(
    order_id: str,
    data: StepUpdate,
    db: Session = Depends(get_db),
    # _: User = Depends(require_admin),  # auth disabled
):
    return service.to_out(service.set_step(db, order_id, data.step))


@router.delete(
    "/{order_id}", status_code=204, summary="Delete an order",
    description="Admin. A soft delete: it disappears from the admin portal and from the customer's My orders, and `/restore` (Undo) brings it back. The stock is not put back.",
    responses=AUTH_ERRORS | NOT_FOUND,
)
def delete_order(
    order_id: str,
    db: Session = Depends(get_db),
    # _: User = Depends(require_admin),  # auth disabled
) -> Response:
    service.delete_order(db, order_id)
    return Response(status_code=204)


@router.post("/{order_id}/restore", response_model=OrderOut, response_model_exclude_none=True, summary="Undo a delete", responses=AUTH_ERRORS | NOT_FOUND)
def restore_order(
    order_id: str,
    db: Session = Depends(get_db),
    # _: User = Depends(require_admin),  # auth disabled
):
    return service.to_out(service.restore_order(db, order_id))
