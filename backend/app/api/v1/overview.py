from fastapi import Depends
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from app.database.session import get_db
from app.models import Batch, Document, Product, RfidTag, Warehouse
from fastapi import APIRouter

router = APIRouter()

@router.get("/api/v1/health")
def health(db: Session = Depends(get_db)):
    return {"ok": True, "database": "connected", "products": db.scalar(select(func.count(Product.id)))}


@router.get("/api/v1/dashboard/summary")
def dashboard(db: Session = Depends(get_db)):
    return {
        "products": db.scalar(select(func.count(Product.id))) or 0,
        "warehouses": db.scalar(select(func.count(Warehouse.id))) or 0,
        "batches": db.scalar(select(func.count(Batch.id))) or 0,
        "physical_stock": db.scalar(select(func.coalesce(func.sum(Batch.quantity), 0))) or 0,
        "pending_documents": db.scalar(select(func.count(Document.id)).where(Document.status == "REVIEW")) or 0,
        "generated_tags": db.scalar(select(func.count(RfidTag.id))) or 0,
    }
