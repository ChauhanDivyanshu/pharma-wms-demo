from fastapi import Depends
from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session
from fastapi.responses import JSONResponse
from app.database.session import get_db
from app.models import Batch, Document, Product, RfidTag, Warehouse
from fastapi import APIRouter

router = APIRouter()

@router.get("/api/v1/health")
def health(db: Session = Depends(get_db)):
    try:
        db.execute(select(1))
    except SQLAlchemyError:
        return JSONResponse(
            status_code=503,
            content={
                "service": "careform-wms",
                "ok": False,
                "status": "not_ready",
                "database": "unavailable",
            },
        )
    return {
        "service": "careform-wms",
        "ok": True,
        "status": "healthy",
        "database": "connected",
    }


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
