from sqlalchemy import Engine, inspect


_ADDITIVE_COLUMNS = {
    "products": {
        "category": "VARCHAR(100) NOT NULL DEFAULT ''",
        "subcategory": "VARCHAR(100) NOT NULL DEFAULT ''",
        "unit": "VARCHAR(30) NOT NULL DEFAULT 'unit'",
        "purchase_price_paise": "INTEGER NOT NULL DEFAULT 0",
        "selling_price_paise": "INTEGER NOT NULL DEFAULT 0",
        "tax_rate_bps": "INTEGER NOT NULL DEFAULT 0",
        "minimum_stock": "INTEGER NOT NULL DEFAULT 0",
        "reorder_level": "INTEGER NOT NULL DEFAULT 0",
        "storage_section": "VARCHAR(1)",
    },
    "warehouse_locations": {
        "storage_letter": "VARCHAR(1)",
    },
    "batches": {
        "manufacturing_date": "DATE",
    },
    "sales_orders": {
        "allocation_strategy": "VARCHAR(8) NOT NULL DEFAULT 'FEFO'",
    },
    "documents": {
        "expected_cartons": "INTEGER NOT NULL DEFAULT 0",
    },
    "grn_cartons": {
        "location_id": "INTEGER REFERENCES warehouse_locations(id)",
        "status": "VARCHAR(24) NOT NULL DEFAULT 'PENDING'",
        "mixed": "BOOLEAN NOT NULL DEFAULT 0",
    },
    "stock_reservations": {
        "location_id": "INTEGER REFERENCES warehouse_locations(id)",
    },
}


def apply_additive_legacy_schema(engine: Engine) -> None:
    inspector = inspect(engine)
    with engine.begin() as connection:
        for table_name, columns in _ADDITIVE_COLUMNS.items():
            if not inspector.has_table(table_name):
                continue
            existing_columns = {column["name"] for column in inspector.get_columns(table_name)}
            for column_name, definition in columns.items():
                if column_name not in existing_columns:
                    connection.exec_driver_sql(
                        f'ALTER TABLE "{table_name}" ADD COLUMN "{column_name}" {definition}'
                    )
