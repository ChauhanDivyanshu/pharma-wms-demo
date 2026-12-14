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
    "rfid_tags": {
        "tag_type": "VARCHAR(20) NOT NULL DEFAULT 'CARTON'",
        "quantity": "INTEGER NOT NULL DEFAULT 0",
        "location_id": "INTEGER REFERENCES warehouse_locations(id)",
        "source_carton_id": "INTEGER REFERENCES grn_cartons(id)",
    },
    "sales_orders": {
        "allocation_strategy": "VARCHAR(8) NOT NULL DEFAULT 'FEFO'",
        "document_number": "VARCHAR(60) NOT NULL DEFAULT ''",
        "customer_id": "INTEGER REFERENCES customers(id)",
        "customer_address_snapshot": "VARCHAR(300) NOT NULL DEFAULT ''",
        "document_date": "DATE",
        "warehouse_id": "INTEGER REFERENCES warehouses(id)",
        "source_type": "VARCHAR(16) NOT NULL DEFAULT 'LEGACY'",
        "source_document_id": "INTEGER",
        "reference": "VARCHAR(120) NOT NULL DEFAULT ''",
        "remarks": "TEXT NOT NULL DEFAULT ''",
        "version": "INTEGER NOT NULL DEFAULT 1",
        "created_by": "INTEGER REFERENCES users(id)",
        "updated_by": "INTEGER REFERENCES users(id)",
        "updated_at": "TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP",
        "billing_status": "VARCHAR(16) NOT NULL DEFAULT 'PENDING'",
        "invoice_number": "VARCHAR(80) NOT NULL DEFAULT ''",
        "invoice_snapshot_json": "TEXT NOT NULL DEFAULT '{}'",
        "billed_by": "VARCHAR(80) NOT NULL DEFAULT ''",
        "billed_at": "TIMESTAMP",
    },
    "sales_order_lines": {
        "line_number": "INTEGER NOT NULL DEFAULT 1",
        "product_code_snapshot": "VARCHAR(40) NOT NULL DEFAULT ''",
        "product_name_snapshot": "VARCHAR(180) NOT NULL DEFAULT ''",
        "pack_snapshot": "VARCHAR(60) NOT NULL DEFAULT ''",
        "batch_constraint": "VARCHAR(60)",
        "hsn_snapshot": "VARCHAR(30) NOT NULL DEFAULT ''",
        "mrp_paise": "INTEGER NOT NULL DEFAULT 0",
        "rate_paise": "INTEGER NOT NULL DEFAULT 0",
        "discount_bps": "INTEGER NOT NULL DEFAULT 0",
        "cgst_bps": "INTEGER NOT NULL DEFAULT 0",
        "sgst_bps": "INTEGER NOT NULL DEFAULT 0",
    },
    "documents": {
        "expected_cartons": "INTEGER NOT NULL DEFAULT 0",
        "carton_mode": "VARCHAR(16) NOT NULL DEFAULT 'MANUAL'",
        "creation_key": "VARCHAR(64)",
        "invoice_identity": "VARCHAR(64)",
    },
    "grn_cartons": {
        "grn_line_id": "INTEGER REFERENCES grn_line_items(id)",
        "expected_quantity": "INTEGER NOT NULL DEFAULT 0",
        "actual_quantity": "INTEGER",
        "physically_present": "BOOLEAN",
        "verification_status": "VARCHAR(24) NOT NULL DEFAULT 'PENDING'",
        "quantity_verified_at": "TIMESTAMP",
        "verification_reason": "VARCHAR(500) NOT NULL DEFAULT ''",
        "epc": "VARCHAR(24)",
        "location_id": "INTEGER REFERENCES warehouse_locations(id)",
        "status": "VARCHAR(24) NOT NULL DEFAULT 'PENDING'",
        "mixed": "BOOLEAN NOT NULL DEFAULT FALSE",
    },
    "putaway_tasks": {
        "carton_id": "INTEGER REFERENCES grn_cartons(id)",
    },
    "stock_reservations": {
        "location_id": "INTEGER REFERENCES warehouse_locations(id)",
        "carton_id": "INTEGER REFERENCES grn_cartons(id)",
    },
    "dispatches": {
        "dispatched_by": "VARCHAR(80) NOT NULL DEFAULT ''",
        "client_operation_id": "VARCHAR(120)",
        "payload_hash": "VARCHAR(64) NOT NULL DEFAULT ''",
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

        # Existing non-null identities are kept; nulls remain valid for older records.
        if inspector.has_table("documents"):
            connection.exec_driver_sql("CREATE UNIQUE INDEX IF NOT EXISTS uq_documents_creation_key ON documents (creation_key)")
            connection.exec_driver_sql("CREATE UNIQUE INDEX IF NOT EXISTS uq_documents_invoice_identity ON documents (invoice_identity)")
        if inspector.has_table("grn_cartons"):
            connection.exec_driver_sql("CREATE UNIQUE INDEX IF NOT EXISTS uq_grn_cartons_epc ON grn_cartons (epc)")
        if inspector.has_table("dispatches"):
            connection.exec_driver_sql(
                "CREATE UNIQUE INDEX IF NOT EXISTS uq_dispatch_client_operation_id "
                "ON dispatches (client_operation_id)"
            )
