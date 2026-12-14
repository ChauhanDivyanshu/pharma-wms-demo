from fastapi import Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.api.v1.master_data import ProductCreate
from app.database.session import get_db
from app.models import Batch, InventoryLocationBalance, Product, WarehouseLocation
from app.services.storage_service import location_dict, product_storage_letter
from fastapi import APIRouter

router = APIRouter()

@router.get("/api/v1/products")
def products(db: Session = Depends(get_db)):
    stock_by_product: dict[int, dict[int, dict]] = {}
    rows = db.execute(
        select(Batch.product_id, InventoryLocationBalance.quantity, WarehouseLocation)
        .join(InventoryLocationBalance, InventoryLocationBalance.batch_id == Batch.id)
        .join(WarehouseLocation, WarehouseLocation.id == InventoryLocationBalance.location_id)
        .where(InventoryLocationBalance.quantity > 0)
    ).all()
    for product_id, quantity, location in rows:
        locations = stock_by_product.setdefault(product_id, {})
        entry = locations.setdefault(location.id, {**location_dict(db, location), "quantity": 0})
        entry["quantity"] += quantity
    return [
        {**{c.name: getattr(p, c.name) for c in Product.__table__.columns},
         "mrp": p.mrp_paise / 100,
         "suggested_section": product_storage_letter(p),
         "available_stock": sum(item["quantity"] for item in stock_by_product.get(p.id, {}).values()),
         "stock_locations": list(stock_by_product.get(p.id, {}).values())}
        for p in db.scalars(select(Product).order_by(Product.name)).all()
    ]


@router.post("/api/v1/products", status_code=201)
def create_product(payload: ProductCreate, db: Session = Depends(get_db)):
    if db.scalar(select(Product).where(Product.code == payload.code)):
        raise HTTPException(409, "Product code already exists")
    product = Product(**payload.model_dump())
    db.add(product)
    db.commit()
    db.refresh(product)
    return {"id": product.id, "code": product.code, "name": product.name,
            "storage_section": product.storage_section,
            "suggested_section": product_storage_letter(product)}


@router.get("/api/v1/batches")
def batches(product_id: int | None = None, db: Session = Depends(get_db)):
    statement = select(Batch).order_by(Batch.expiry_date)
    if product_id is not None:
        statement = statement.where(Batch.product_id == product_id)
    balances = db.execute(
        select(InventoryLocationBalance.batch_id, WarehouseLocation)
        .join(WarehouseLocation, WarehouseLocation.id == InventoryLocationBalance.location_id)
        .where(InventoryLocationBalance.quantity > 0)
    ).all()
    location_names: dict[int, list[str]] = {}
    for batch_id, location in balances:
        location_names.setdefault(batch_id, []).append(
            " / ".join(location_dict(db, location)["display_path"])
        )
    return [
        {"id": batch.id, "product_id": batch.product_id, "product": db.get(Product, batch.product_id).name,
         "batch_number": batch.batch_number, "manufacturing_date": batch.manufacturing_date.isoformat() if batch.manufacturing_date else None,
         "expiry_date": batch.expiry_date.isoformat(),
         "quantity": batch.quantity, "location": " · ".join(location_names.get(batch.id, [])) or batch.location or "Unlocated",
         "quality_status": batch.quality_status}
        for batch in db.scalars(statement).all()
    ]
