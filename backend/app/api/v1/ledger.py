from fastapi import Depends
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.database.session import get_db
from app.models import Batch, LedgerMovement, Product
from fastapi import APIRouter

router = APIRouter()

@router.get("/api/v1/stock-movements")
def stock_movements(db: Session = Depends(get_db)):
    return [{"transaction_id": m.transaction_id, "product": db.get(Product, m.product_id).name, "batch": db.get(Batch, m.batch_id).batch_number, "quantity": m.quantity, "movement_type": m.movement_type, "reference": m.reference, "created_at": m.created_at.isoformat()} for m in db.scalars(select(LedgerMovement).order_by(LedgerMovement.id.desc())).all()]
