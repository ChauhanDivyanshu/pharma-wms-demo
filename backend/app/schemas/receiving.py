from datetime import date
from typing import Literal
from pydantic import BaseModel, Field, StrictInt


class GrnLine(BaseModel):
    product_name: str = Field(min_length=1, max_length=180)
    hsn: str = ""
    batch: str = ""
    pack: str = ""
    manufacturer: str = ""
    manufacturing_date: date | None = None
    expiry_date: date
    quantity: StrictInt = Field(gt=0)
    mrp_paise: StrictInt = Field(default=0, ge=0)


class PostGrn(BaseModel):
    document_id: int | None = None
    invoice_number: str = Field(min_length=1, max_length=60)
    invoice_date: str = ""
    party_name: str = ""
    total_paise: int = Field(default=0, ge=0)
    expected_cartons: StrictInt | None = Field(default=None, ge=1)
    carton_mode: Literal["LINE", "MANUAL"] = "LINE"
    lines: list[GrnLine] = Field(min_length=1)


class CartonVerificationInput(BaseModel):
    carton_code: str = Field(min_length=1, max_length=80)


class CartonQuantityInput(BaseModel):
    actual_quantity: StrictInt = Field(ge=0)
    physically_present: bool = True
    acknowledge_variance: bool = False
    reason: str = Field(default="", max_length=500)


class BulkCartonQuantityItem(BaseModel):
    carton_id: StrictInt = Field(gt=0)
    actual_quantity: StrictInt = Field(ge=0)
    physically_present: bool = True
    acknowledge_variance: bool = False
    reason: str = Field(default="", max_length=500)


class BulkCartonQuantityInput(BaseModel):
    items: list[BulkCartonQuantityItem] = Field(min_length=1, max_length=250)


class GrnLineVerificationInput(BaseModel):
    verified_quantity: StrictInt = Field(ge=0)
    acknowledge_variance: bool = False
    reason: str = Field(default="", max_length=500)


class GrnCartonCountUpdate(BaseModel):
    expected_cartons: StrictInt = Field(ge=1)
