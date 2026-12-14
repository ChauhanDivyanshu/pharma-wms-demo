import unicodedata

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import (
    Batch, InventoryLocationBalance, Product, Warehouse, WarehouseLocation,
)


def suggest_storage_letter(name: str, override: str | None = None) -> str | None:
    if override:
        letter = override.strip().upper()
        return letter if len(letter) == 1 and letter in "ABCDEFGHIJKLMNOPQRSTUVWXYZ" else None
    normalized = unicodedata.normalize("NFKD", name)
    for character in normalized:
        if character.isalpha():
            letter = character.upper()
            return letter if len(letter) == 1 and letter in "ABCDEFGHIJKLMNOPQRSTUVWXYZ" else None
    return None


def product_storage_letter(product: Product) -> str | None:
    return suggest_storage_letter(product.name, product.storage_section)


def location_path(db: Session, location: WarehouseLocation) -> list[WarehouseLocation]:
    path = []
    seen = set()
    current: WarehouseLocation | None = location
    while current is not None:
        if current.id in seen:
            raise ValueError(f"Location hierarchy contains a cycle at {current.code}")
        seen.add(current.id)
        path.append(current)
        current = db.get(WarehouseLocation, current.parent_id) if current.parent_id else None
    return list(reversed(path))


def section_for_location(db: Session, location: WarehouseLocation) -> str | None:
    for ancestor in reversed(location_path(db, location)):
        if ancestor.level == "SECTION":
            return ancestor.storage_letter
    return None


def location_dict(db: Session, location: WarehouseLocation) -> dict:
    warehouse = db.get(Warehouse, location.warehouse_id)
    path = location_path(db, location)
    names = [item.name for item in path]
    basement_section = len(path) > 1 and path[0].code.endswith("-BSMT") and path[1].level == "SECTION"
    if basement_section:
        display_path = ["Basement", f"Section {path[1].storage_letter or path[1].name.removeprefix('Section ')}"]
    else:
        display_path = []
        for item in path:
            if item.level in {"FLOOR", "SECTION"}:
                display_path.append(item.name)
            elif item.level in {"RACK", "SHELF", "BIN"}:
                display_path.append(item.name.split(" ")[-2] + " " + item.name.split(" ")[-1]
                                    if item.name.endswith(("Rack 01", "Shelf 01", "Bin 01"))
                                    else item.name)
    return {
        "id": location.id,
        "warehouse_id": location.warehouse_id,
        "warehouse": warehouse.name if warehouse else "",
        "parent_id": location.parent_id,
        "code": location.code,
        "name": location.name,
        "level": location.level,
        "storage_letter": section_for_location(db, location),
        "floor_code": path[0].code if path else "",
        "path": [item.name for item in path],
        "display_path": display_path or names,
        "active": location.active,
    }


def suggested_locations(
    db: Session,
    name: str,
    override: str | None = None,
    warehouse_id: int | None = None,
) -> dict:
    letter = suggest_storage_letter(name, override)
    if letter is None:
        return {
            "suggested_section": None,
            "suggested_location": None,
            "candidate_locations": [],
            "reason": "No A-Z letter was found; an administrator must choose a section.",
        }

    statement = select(WarehouseLocation).where(
        WarehouseLocation.level == "SECTION",
        WarehouseLocation.storage_letter == letter,
        WarehouseLocation.active.is_(True),
    )
    if warehouse_id is not None:
        statement = statement.where(WarehouseLocation.warehouse_id == warehouse_id)
    sections = db.scalars(statement.order_by(WarehouseLocation.code)).all()
    candidates: list[WarehouseLocation] = []
    for section in sections:
        locations = db.scalars(select(WarehouseLocation).where(
            WarehouseLocation.warehouse_id == section.warehouse_id,
            WarehouseLocation.active.is_(True),
        ).order_by(WarehouseLocation.code)).all()
        descendants = {section.id}
        changed = True
        while changed:
            changed = False
            for location in locations:
                if location.parent_id in descendants and location.id not in descendants:
                    descendants.add(location.id)
                    changed = True
        section_leaves = [
            location for location in locations
            if location.id in descendants and location.level in {"BIN", "LOCATION"}
        ]
        location_leaves = [item for item in section_leaves if item.level == "LOCATION"]
        candidates.extend(location_leaves or section_leaves)

    # Prefer locations already holding this medicine, then preserve deterministic rack order.
    matching_stock = set()
    if candidates:
        matching_stock = set(db.scalars(
            select(InventoryLocationBalance.location_id)
            .join(Batch, Batch.id == InventoryLocationBalance.batch_id)
            .join(Product, Product.id == Batch.product_id)
            .where(
                Product.name == name,
                InventoryLocationBalance.quantity > 0,
                InventoryLocationBalance.location_id.in_([item.id for item in candidates]),
            )
        ).all())
    candidates.sort(key=lambda item: (item.id not in matching_stock, item.code))
    return {
        "suggested_section": letter,
        "suggested_location": location_dict(db, candidates[0]) if candidates else None,
        "candidate_locations": [location_dict(db, item) for item in candidates],
        "reason": None if candidates else f"Create a rack, shelf and bin under section {letter} to enable putaway.",
    }
