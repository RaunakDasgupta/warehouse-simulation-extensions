"""API v1.0 between a storefront client and the shop, field names as in architecture slides 63 and 64."""
from typing import Literal

from pydantic import BaseModel, Field, field_validator


class CheckoutLine(BaseModel):
    sku_id: str = Field(min_length=1, max_length=120)
    quantity: int = Field(ge=1, le=10_000)
    uom: Literal["EA"] = "EA"


class CheckoutIn(BaseModel):
    schema_version: Literal[1]
    run_id: str | None = Field(None, max_length=40, description="As returned by GET /session; null while no warehouse run was reported.")
    checkout_id: str = Field(min_length=1, max_length=64, description="Made once per checkout attempt; send the same one on a retry.")
    catalog_revision: str = Field(max_length=64)
    order_type: Literal["RETAIL", "BULK"]
    lines: list[CheckoutLine] = Field(min_length=1, max_length=100)

    @field_validator("lines")
    @classmethod
    def _each_sku_once(cls, lines):
        if len({line.sku_id.lower() for line in lines}) != len(lines):
            raise ValueError("each SKU may appear on one line only")
        return lines


class CancellationIn(BaseModel):
    schema_version: Literal[1]
    run_id: str | None = Field(None, max_length=40)
    cancellation_id: str = Field(min_length=1, max_length=64)
    expected_order_revision: int = Field(ge=0)
