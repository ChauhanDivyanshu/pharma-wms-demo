from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, StrictInt


class SalesInput(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SalesOrderLineInput(SalesInput):
    product_id: StrictInt = Field(gt=0)
    quantity: StrictInt = Field(gt=0)
    batch_constraint: str | None = Field(default=None, max_length=60)
    hsn_snapshot: str = Field(default="", max_length=30)
    mrp_paise: StrictInt = Field(default=0, ge=0)
    rate_paise: StrictInt = Field(default=0, ge=0)
    discount_bps: StrictInt = Field(default=0, ge=0, le=10000)
    cgst_bps: StrictInt = Field(default=0, ge=0, le=10000)
    sgst_bps: StrictInt = Field(default=0, ge=0, le=10000)


class SalesOrderCreate(SalesInput):
    client_operation_id: str | None = Field(default=None, min_length=8, max_length=120)
    document_number: str | None = Field(default=None, min_length=1, max_length=60)
    order_number: str | None = Field(default=None, min_length=1, max_length=60)
    customer_id: StrictInt | None = Field(default=None, gt=0)
    customer_name: str | None = Field(default=None, max_length=180)
    document_date: date | None = None
    warehouse_id: StrictInt | None = Field(default=None, gt=0)
    allocation_strategy: Literal["FEFO", "FIFO"] = "FEFO"
    source_type: Literal["MANUAL", "OCR"] = "MANUAL"
    reference: str = Field(default="", max_length=120)
    remarks: str = Field(default="", max_length=2000)
    lines: list[SalesOrderLineInput] = Field(min_length=1, max_length=200)


class SalesReserveInput(SalesInput):
    client_operation_id: str = Field(min_length=8, max_length=120)
    expected_order_version: StrictInt = Field(ge=1)


class SalesPickInput(SalesInput):
    reservation_id: StrictInt = Field(gt=0)
    quantity: StrictInt = Field(gt=0)
    client_event_id: str = Field(min_length=8, max_length=120)
    expected_order_version: StrictInt = Field(ge=1)
    reason: str = Field(default="", max_length=500)
    carton_id: StrictInt | None = Field(default=None, gt=0)
    scanned_epc: str | None = Field(default=None, max_length=64)
    source: Literal["WEB", "HANDHELD"] = "WEB"
    device_id: str = Field(default="", max_length=80)


class SalesUndoPickInput(SalesInput):
    client_event_id: str = Field(min_length=8, max_length=120)
    expected_order_version: StrictInt = Field(ge=1)
    quantity: StrictInt = Field(gt=0)
    reason: str = Field(min_length=3, max_length=500)


class SalesDispatchInput(SalesInput):
    client_operation_id: str = Field(min_length=8, max_length=120)
    expected_order_version: StrictInt = Field(ge=1)
    operator_confirmation: bool


class SalesCancelInput(SalesInput):
    client_operation_id: str = Field(min_length=8, max_length=120)
    expected_order_version: StrictInt = Field(ge=1)
    reason: str = Field(min_length=3, max_length=500)
    physical_return_acknowledged: bool = False


class SalesDocumentReviewLine(SalesOrderLineInput):
    product_name_snapshot: str = Field(min_length=1, max_length=180)
    pack_snapshot: str = Field(default="", max_length=60)


class SalesDocumentReview(SalesInput):
    client_operation_id: str = Field(min_length=8, max_length=120)
    document_number: str | None = Field(default=None, min_length=1, max_length=60)
    order_number: str | None = Field(default=None, min_length=1, max_length=60)
    customer_id: StrictInt | None = Field(default=None, gt=0)
    party_name: str | None = Field(default=None, max_length=180)
    document_date: date | None = None
    warehouse_id: StrictInt | None = Field(default=None, gt=0)
    allocation_strategy: Literal["FEFO", "FIFO"] = "FEFO"
    reference: str = Field(default="", max_length=120)
    remarks: str = Field(default="", max_length=2000)
    supporting_intake_ids: list[StrictInt] = Field(default_factory=list, max_length=10)
    lines: list[SalesDocumentReviewLine] = Field(min_length=1, max_length=200)


class SalesScanResolveInput(SalesInput):
    reservation_id: StrictInt = Field(gt=0)
    epc: str = Field(min_length=1, max_length=64)
    expected_order_version: StrictInt = Field(ge=1)


class SalesHandheldSubmitLine(SalesInput):
    reservation_id: StrictInt = Field(gt=0)
    actual_quantity: StrictInt = Field(ge=0)
    scanned_epc: str | None = Field(default=None, max_length=64)


class SalesHandheldSubmitInput(SalesInput):
    client_operation_id: str = Field(min_length=8, max_length=120)
    expected_order_version: StrictInt = Field(ge=1)
    device_id: str = Field(min_length=1, max_length=80)
    lines: list[SalesHandheldSubmitLine] = Field(min_length=1, max_length=500)


class SalesHandheldPickInput(SalesInput):
    client_event_id: str = Field(min_length=8, max_length=120)
    expected_order_version: StrictInt = Field(ge=1)
    device_id: str = Field(min_length=1, max_length=80)
    lines: list[SalesHandheldSubmitLine] = Field(default_factory=list, max_length=500)
    verified_zero_stock_line_ids: list[StrictInt] = Field(default_factory=list, max_length=500)


class SalesInvoiceIssueInput(SalesInput):
    client_operation_id: str = Field(min_length=8, max_length=120)
    expected_order_version: StrictInt = Field(ge=1)
    invoice_number: str = Field(min_length=1, max_length=80)
