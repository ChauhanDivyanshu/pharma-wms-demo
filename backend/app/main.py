from pathlib import Path
import os
from contextlib import asynccontextmanager
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from app.api.v1.admin_rbac import compat_router as legacy_admin_router
from app.api.v1.admin_rbac import router as admin_rbac_router
from app.api.v1.admin_ops import router as admin_ops_router
from app.api.v1.auth import router as auth_router
from app.api.v1.master_data import router as master_data_router
from app.api.v1.storage import router as storage_router
from app.core.auth_middleware import ApiAuthMiddleware
from app.core.rbac import bootstrap_rbac
from app.database.legacy_schema import apply_additive_legacy_schema
from app.database.rbac_migration import apply_rbac_migration
from app.database.session import SessionLocal, acquire_database_lock, engine
from app.services.demo_seed import seed_demo
from app.services.receiving_service import migrate_pending_grn_putaway_to_basement
from app.api.v1.overview import router as overview_router
from app.api.v1.inventory import router as inventory_router
from app.api.v1.receiving import router as receiving_router
from app.api.v1.ledger import router as ledger_router
from app.api.v1.sales import router as sales_router
from app.api.v1.rfid import router as rfid_router
from app.api.v1.variances import router as variance_router
from app.api.v1.labels import router as labels_router
from app.api.v1.reports import router as reports_router

acquire_database_lock()
apply_rbac_migration(engine)
apply_additive_legacy_schema(engine)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    session_factory = getattr(_app.state, "session_factory", None) or SessionLocal
    with session_factory() as db:
        bootstrap_rbac(db)
        if os.getenv("WMS_SEED_DEMO_DATA", "true").strip().lower() not in {"0", "false", "no", "off"}:
            seed_demo(db)
        migrate_pending_grn_putaway_to_basement(db)
        db.commit()
    yield


app = FastAPI(title="Care Formulation Pharma WMS", version="0.1.0", lifespan=lifespan)
app.add_middleware(ApiAuthMiddleware)
production_environment = any(
    os.getenv(key, "").strip().lower() in {"prod", "production"}
    for key in ("WMS_ENV", "APP_ENV", "ENVIRONMENT")
)
configured_cors_origins = os.getenv("CORS_ORIGINS", "").strip()
if production_environment and not configured_cors_origins:
    raise RuntimeError("Set CORS_ORIGINS to the exact trusted frontend origins in production.")
cors_origins = [
    origin.strip()
    for origin in (
        configured_cors_origins
        or "http://127.0.0.1:5173,http://localhost:5173,wms://app"
    ).split(",")
    if origin.strip()
]
if "*" in cors_origins:
    raise RuntimeError("CORS_ORIGINS must list explicit origins; wildcard origins are not allowed.")
app.add_middleware(
    CORSMiddleware,
    allow_origins=cors_origins,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.include_router(auth_router, prefix="/api/v1/auth", tags=["authentication"])
app.include_router(admin_rbac_router)
app.include_router(admin_ops_router)
app.include_router(legacy_admin_router)
app.include_router(master_data_router, prefix="/api/v1", tags=["warehouse and master data"])
app.include_router(storage_router, prefix="/api/v1", tags=["alphabetical storage and putaway"])


app.include_router(overview_router)
app.include_router(inventory_router)
app.include_router(receiving_router)
app.include_router(ledger_router)
app.include_router(sales_router)
app.include_router(rfid_router)
app.include_router(variance_router)
app.include_router(labels_router)
app.include_router(reports_router)


frontend_dir = Path(os.getenv("WMS_FRONTEND_DIR", "")).expanduser()
if frontend_dir.is_dir() and (frontend_dir / "index.html").is_file():
    app.mount("/", StaticFiles(directory=frontend_dir, html=True), name="frontend")
