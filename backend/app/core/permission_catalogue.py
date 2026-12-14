from dataclasses import dataclass
import re


@dataclass(frozen=True)
class PermissionSpec:
    code: str
    module: str
    action: str
    display_name: str
    description: str


_PERMISSIONS = (
    ("dashboard.read", "dashboard", "read", "View dashboard", "Read warehouse summary data."),
    ("master.read", "master_data", "read", "View master data", "Read warehouses, locations, products, suppliers and customers."),
    ("master.create", "master_data", "create", "Create master data", "Create warehouse and party/product records."),
    ("master.update", "master_data", "update", "Update master data", "Edit eligible master records."),
    ("master.delete", "master_data", "delete", "Delete unused master data", "Delete master data only when no history depends on it."),
    ("inventory.read", "inventory", "read", "View inventory", "Read batch, stock and inventory balances."),
    ("inventory.create_batch", "inventory", "create", "Create batch", "Create a batch record."),
    ("inventory.update_batch", "inventory", "update", "Update batch", "Update eligible batch metadata and quality status."),
    ("inventory.delete_batch", "inventory", "delete", "Delete unused batch", "Delete only a zero-stock batch without dependent history."),
    ("inventory.adjust", "inventory", "adjust", "Adjust inventory", "Post an authorized stock adjustment with ledger evidence."),
    ("inventory.release_quality", "inventory", "approve", "Release quality hold", "Release eligible batches from quarantine."),
    ("grn.read", "grn", "read", "View receiving", "Read GRNs, carton contents and receiving history."),
    ("grn.ocr", "grn", "other", "Extract invoice", "Upload and extract supplier invoice data for review."),
    ("grn.create", "grn", "create", "Create GRN", "Create an inbound receipt draft."),
    ("grn.verify_quantity", "grn", "approve", "Verify quantity", "Verify actual received quantities and record variances."),
    ("grn.receive", "grn", "other", "Post receipt", "Post a verified receipt into inventory."),
    ("grn.repair_cartons", "grn", "other", "Repair carton mapping", "Repair legacy carton and line mappings with audit history."),
    ("grn.print_qr", "grn", "other", "Print carton QR", "Request a QR label for an eligible verified carton."),
    ("grn.delete_draft", "grn", "delete", "Delete eligible GRN draft", "Delete an unposted receipt draft without stock history."),
    ("grn.delete_test_data", "grn", "delete", "Delete test invoice and receipt", "Superadmin only: remove a test invoice and safely reversible receipt data."),
    ("storage.read", "storage", "read", "View storage", "Read locations, putaway tasks and movements."),
    ("storage.putaway", "storage", "other", "Confirm putaway", "Assign received cartons to a valid storage location."),
    ("storage.move_carton", "storage", "other", "Move carton", "Relocate an intact mapped carton and its stock balances."),
    ("sales.read", "sales", "read", "View sales orders", "Read orders, allocations, picks and dispatch history."),
    ("sales.invoice", "sales", "approve", "Issue sales invoice", "Review picked quantities and issue an invoice from challan rate and tax fields."),
    ("sales.ocr", "sales", "other", "Extract delivery challan", "Upload and extract a delivery challan for review."),
    ("sales.create", "sales", "create", "Create sales draft", "Create a manual or reviewed sales draft."),
    ("sales.update", "sales", "update", "Edit sales draft", "Edit an eligible unreserved sales draft."),
    ("sales.delete_draft", "sales", "delete", "Delete sales draft", "Delete an eligible unreserved draft."),
    ("sales.reserve", "sales", "other", "Reserve stock", "Reserve eligible stock for a sales order."),
    ("sales.pick", "sales", "other", "Record picks", "Record allocation-specific picking events."),
    ("sales.correct_pick", "sales", "other", "Correct picks", "Append an audited compensating pick correction."),
    ("sales.cancel", "sales", "other", "Cancel order", "Cancel eligible orders and release reservations."),
    ("sales.dispatch", "sales", "approve", "Dispatch to party", "Finalize a completely picked order and post stock once."),
    ("sales.export", "sales", "other", "Export challans", "Export authorized order registers and challans."),
    ("rfid.read", "rfid", "read", "View RFID and QR", "Read tag and carton identifiers."),
    ("rfid.create", "rfid", "create", "Create RFID identity", "Create a persisted EPC/tag identity."),
    ("rfid.scan", "rfid", "other", "Resolve scan", "Resolve an EPC or QR identity against authorized warehouse records."),
    ("rfid.print", "rfid", "other", "Print label", "Request a QR/RFID label print."),
    ("rfid.encode", "rfid", "other", "Encode RFID", "Request EPC encoding through the trusted local print path."),
    ("rfid.reprint", "rfid", "other", "Reprint label", "Authorize explicit reprint/retry after reviewing prior outcome."),
    ("variances.read", "variances", "read", "View variances", "Read receiving variance reports."),
    ("variances.resolve", "variances", "approve", "Resolve variances", "Record a reasoned variance resolution."),
    ("variances.export", "variances", "other", "Export variances", "Export filtered variance reports."),
    ("audit.read", "audit", "read", "View activity logs", "Read immutable security and operational activity logs."),
    ("audit.export", "audit", "other", "Export activity logs", "Export filtered activity records."),
    ("users.read", "users", "read", "View users", "Read account administration data."),
    ("users.create", "users", "create", "Create users", "Create company user accounts."),
    ("users.update", "users", "update", "Update users", "Edit account profile and status."),
    ("users.delete", "users", "delete", "Archive users", "Archive eligible accounts without erasing actor history."),
    ("users.assign_roles", "users", "other", "Assign user roles", "Assign roles within the actor's administrative authority."),
    ("users.reset_password", "users", "other", "Reset user password", "Issue a temporary password and revoke old sessions."),
    ("roles.read", "roles", "read", "View roles", "Read role, permission and navigation configuration."),
    ("roles.create", "roles", "create", "Create roles", "Create custom roles."),
    ("roles.update", "roles", "update", "Update roles", "Edit eligible custom roles."),
    ("roles.delete", "roles", "delete", "Delete roles", "Delete an unused custom role."),
    ("roles.assign_permissions", "roles", "other", "Assign permissions", "Grant catalogue permissions to eligible roles."),
    ("system.read", "system", "read", "View system status", "Read non-secret application and service health."),
    ("system.configure", "system", "update", "Configure system", "Update authorized system configuration."),
    ("printer.read", "printer", "read", "View printer", "Read printer integration status and job history."),
    ("printer.configure", "printer", "update", "Configure printer", "Edit local printer profile settings in the trusted desktop."),
    ("database.read", "database", "read", "View database status", "Read database identity, schema and record counts."),
    ("database.backup", "database", "other", "Create database backup", "Create and download a verified private database backup."),
    ("database.reset_preview", "database", "other", "Preview database reset", "Preview destructive scope without modifying data."),
    ("database.reset_warehouse", "database", "delete", "Reset warehouse data", "Execute an explicitly confirmed offline warehouse reset."),
    ("database.factory_reset", "database", "delete", "Factory reset", "Execute an explicitly confirmed offline factory reset."),
)

PERMISSIONS = tuple(PermissionSpec(*item) for item in _PERMISSIONS)
PERMISSIONS_BY_CODE = {permission.code: permission for permission in PERMISSIONS}

NAVIGATION = (
    {"key": "dashboard", "label": "Dashboard", "permission": "dashboard.read", "group": "Warehouse Operations"},
    {"key": "master", "label": "Warehouses & products", "permission": "master.read", "group": "Warehouse Operations"},
    {"key": "batches", "label": "Batches & stock", "permission": "inventory.read", "group": "Warehouse Operations"},
    {"key": "inward", "label": "Invoice OCR & GRN", "permission": "grn.ocr", "group": "Warehouse Operations"},
    {"key": "grn", "label": "GRN history", "permission": "grn.read", "group": "Warehouse Operations"},
    {"key": "outbound", "label": "Sales & dispatch", "permission": "sales.read", "group": "Warehouse Operations"},
    {"key": "handheld", "label": "Handheld picking", "permission": "sales.read", "group": "Warehouse Operations"},
    {"key": "accounting", "label": "Accountant billing", "permission": "sales.invoice", "group": "Warehouse Operations"},
    {"key": "inventory", "label": "Product inventory", "permission": "inventory.read", "group": "Warehouse Operations"},
    {"key": "storage", "label": "A–Z storage & putaway", "permission": "storage.read", "group": "Warehouse Operations"},
    {"key": "rfid", "label": "RFID & QR tags", "permission": "rfid.read", "group": "Warehouse Operations"},
    {"key": "variance", "label": "Variance & Reports", "permission": "variances.read", "group": "Warehouse Operations"},
    {"key": "reports", "label": "Reports", "permission": "inventory.read", "group": "Warehouse Operations"},
    {"key": "ledger", "label": "Stock ledger", "permission": "inventory.read", "group": "Warehouse Operations"},
    {"key": "admin-users", "label": "Users", "permission": "users.read", "group": "Administration"},
    {"key": "admin-roles", "label": "Roles & Permissions", "permission": "roles.read", "group": "Administration"},
    {"key": "admin-activity", "label": "Activity Logs", "permission": "audit.read", "group": "Administration"},
    {"key": "admin-system", "label": "System Monitoring", "permission": "system.read", "group": "Administration"},
    {"key": "printer", "label": "Roll Printer Settings", "permission": "printer.read", "group": "Administration"},
    {"key": "settings", "label": "System Settings", "permission": "system.configure", "group": "Administration"},
    {"key": "admin-database", "label": "Database Management", "permission": "database.read", "group": "Administration"},
)

REPORT_ACCESS_PERMISSIONS = frozenset({
    "inventory.read", "grn.read", "sales.read", "storage.read",
    "variances.read", "rfid.read", "printer.read",
})


def navigation_permissions(item: dict) -> set[str]:
    if item["key"] == "reports":
        return REPORT_ACCESS_PERMISSIONS
    return {item["permission"]}


def has_navigation_permission(item: dict, permission_codes: set[str]) -> bool:
    return bool(navigation_permissions(item) & permission_codes)


DEFAULT_ROLE_GRANTS = {
    "warehouse_manager": {
        "dashboard.read", "master.read", "master.create", "master.update",
        "inventory.read", "inventory.update_batch", "inventory.release_quality",
        "grn.read", "grn.ocr", "grn.create", "grn.verify_quantity", "grn.receive",
        "grn.repair_cartons", "grn.print_qr", "storage.read", "storage.putaway",
        "storage.move_carton", "sales.read", "sales.create", "sales.update",
        "sales.reserve", "sales.pick", "sales.correct_pick", "sales.cancel",
        "sales.dispatch", "sales.export", "rfid.read", "rfid.scan", "rfid.print",
        "variances.read", "variances.resolve", "variances.export",
        "audit.read", "printer.read",
    },
    "receiving_operator": {
        "dashboard.read", "master.read", "grn.read", "grn.ocr", "grn.create",
        "grn.verify_quantity", "grn.receive", "grn.print_qr", "storage.read",
    },
    "quality_control": {
        "dashboard.read", "inventory.read", "inventory.release_quality",
        "grn.read", "variances.read", "variances.resolve",
    },
    "store_operator": {
        "dashboard.read", "inventory.read", "storage.read", "storage.putaway",
        "storage.move_carton", "rfid.read", "rfid.scan",
    },
    "sales_operator": {
        "dashboard.read", "master.read", "inventory.read", "sales.read",
        "sales.ocr", "sales.create", "sales.update", "sales.reserve",
    },
    "picking_operator": {
        "dashboard.read", "inventory.read", "sales.read", "sales.pick",
        "sales.dispatch", "rfid.read", "rfid.scan",
    },
    "dispatch_operator": {
        "dashboard.read", "sales.read", "sales.dispatch", "sales.export",
    },
    "accountant": {"dashboard.read", "sales.invoice"},
    "rfid_operator": {
        "dashboard.read", "rfid.read", "rfid.create", "rfid.scan",
        "rfid.print", "rfid.encode", "rfid.reprint", "grn.read", "grn.print_qr",
    },
    "auditor": {
        "dashboard.read", "master.read", "inventory.read", "grn.read",
        "storage.read", "sales.read", "rfid.read", "variances.read",
        "variances.export", "audit.read", "audit.export", "printer.read",
        "database.read",
    },
}

DEFAULT_ROLE_NAMES = {
    "super_admin": ("Super Admin", "Protected system administrator with all registered permissions"),
    "warehouse_manager": ("Warehouse Manager", "Warehouse operations manager"),
    "receiving_operator": ("Receiving Operator", "Invoice review, carton verification and receiving"),
    "quality_control": ("Quality Control", "Quality and variance review"),
    "store_operator": ("Store Operator", "Inventory location and carton movement"),
    "sales_operator": ("Sales Operator", "Sales challan drafting and reservation"),
    "picking_operator": ("Picking Operator", "Allocation-level order picking"),
    "dispatch_operator": ("Dispatch Operator", "Final dispatch of completely picked orders"),
    "accountant": ("Accountant", "Review picked order quantities and issue customer invoices"),
    "rfid_operator": ("RFID Operator", "QR/RFID identity and authorized printing"),
    "auditor": ("Auditor", "Read-only operational and audit visibility"),
}

_ROUTES = (
    ("GET", r"^/api/v1/health$", None),
    ("GET", r"^/api/v1/openapi\.json$", None),
    ("GET", r"^/docs(?:/oauth2-redirect)?$", None),
    ("GET", r"^/redoc$", None),
    ("POST", r"^/api/v1/auth/login$", None),
    ("POST", r"^/api/v1/auth/refresh$", None),
    ("GET", r"^/api/v1/auth/demo-accounts$", None),
    ("GET", r"^/api/v1/auth/me$", "auth.self"),
    ("POST", r"^/api/v1/auth/logout$", "auth.self"),
    ("POST", r"^/api/v1/auth/change-password$", "auth.self"),
    ("POST", r"^/api/v1/printer/authorize$", "auth.self"),
    ("GET", r"^/api/v1/dashboard/summary$", "dashboard.read"),
    ("GET", r"^/api/v1/admin/permissions(?:/catalogue)?$", "roles.read"),
    ("GET", r"^/api/v1/roles$", "roles.read"),
    ("POST", r"^/api/v1/roles$", "roles.create"),
    ("GET", r"^/api/v1/users$", "users.read"),
    ("POST", r"^/api/v1/users$", "users.create"),
    ("PATCH", r"^/api/v1/users/\d+$", "users.update"),
    ("GET", r"^/api/v1/admin/users(?:/\d+)?$", "users.read"),
    ("POST", r"^/api/v1/admin/users$", "users.create"),
    ("PATCH", r"^/api/v1/admin/users/\d+$", "users.update"),
    ("DELETE", r"^/api/v1/admin/users/\d+$", "users.delete"),
    ("POST", r"^/api/v1/admin/users/\d+/(?:activate|deactivate)$", "users.update"),
    ("POST", r"^/api/v1/admin/users/\d+/reset-password$", "users.reset_password"),
    ("PUT", r"^/api/v1/admin/users/\d+/roles$", "users.assign_roles"),
    ("GET", r"^/api/v1/admin/roles(?:/\d+)?$", "roles.read"),
    ("POST", r"^/api/v1/admin/roles$", "roles.create"),
    ("PATCH", r"^/api/v1/admin/roles/\d+$", "roles.update"),
    ("DELETE", r"^/api/v1/admin/roles/\d+$", "roles.delete"),
    ("PUT", r"^/api/v1/admin/roles/\d+/(?:permissions|navigation)$", "roles.assign_permissions"),
    ("GET", r"^/api/v1/admin/activity-logs(?:/\d+)?$", "audit.read"),
    ("GET", r"^/api/v1/admin/activity-logs/export$", "audit.export"),
    ("GET", r"^/api/v1/admin/system/status$", "system.read"),
    ("GET", r"^/api/v1/admin/database/status$", "database.read"),
    ("GET", r"^/api/v1/admin/database/backups$", "database.read"),
    ("POST", r"^/api/v1/admin/database/backup$", "database.backup"),
    ("GET", r"^/api/v1/admin/database/backups/[A-Za-z0-9._-]+/download$", "database.backup"),
    ("POST", r"^/api/v1/admin/database/reset/preview$", "database.reset_preview"),
    ("GET", r"^/api/v1/products$", "master.read"),
    ("GET", r"^/api/v1/products/\d+$", "master.read"),
    ("POST", r"^/api/v1/products$", "master.create"),
    ("PATCH", r"^/api/v1/products/\d+$", "master.update"),
    ("DELETE", r"^/api/v1/products/\d+$", "master.delete"),
    ("GET", r"^/api/v1/warehouses(?:/\d+/locations)?$", "master.read"),
    ("POST", r"^/api/v1/warehouses$", "master.create"),
    ("POST", r"^/api/v1/warehouses/\d+/locations$", "master.create"),
    ("PATCH", r"^/api/v1/warehouses/\d+$", "master.update"),
    ("GET", r"^/api/v1/(?:suppliers|customers)$", "master.read"),
    ("POST", r"^/api/v1/(?:suppliers|customers)$", "master.create"),
    ("PATCH", r"^/api/v1/(?:suppliers|customers)/\d+$", "master.update"),
    ("GET", r"^/api/v1/batches$", "inventory.read"),
    ("POST", r"^/api/v1/batches$", "inventory.create_batch"),
    ("PATCH", r"^/api/v1/batches/\d+$", "inventory.update_batch"),
    ("DELETE", r"^/api/v1/batches/\d+$", "inventory.delete_batch"),
    ("GET", r"^/api/v1/stock-movements$", "inventory.read"),
    ("GET", r"^/api/v1/reports/capabilities$", "inventory.read"),
    ("GET", r"^/api/v1/reports/(?:inventory|expiry|low-stock|stock-movements)$", "inventory.read"),
    ("GET", r"^/api/v1/reports/inward$", "grn.read"),
    ("GET", r"^/api/v1/reports/dispatches$", "sales.read"),
    ("GET", r"^/api/v1/reports/(?:location|carton)-movements$", "storage.read"),
    ("GET", r"^/api/v1/reports/variances$", "variances.read"),
    ("GET", r"^/api/v1/reports/rfid-tags$", "rfid.read"),
    ("GET", r"^/api/v1/reports/label-prints$", "printer.read"),
    ("POST", r"^/api/v1/documents/extract$", "grn.ocr"),
    ("GET", r"^/api/v1/grn(?:/\d+(?:/history)?)?$", "grn.read"),
    ("DELETE", r"^/api/v1/grn/\d+$", "grn.delete_test_data"),
    ("POST", r"^/api/v1/grn$", "grn.create"),
    ("POST", r"^/api/v1/grn/\d+/repair-cartons$", "grn.repair_cartons"),
    ("POST", r"^/api/v1/grn/\d+/cartons/\d+/verify$", "grn.verify_quantity"),
    ("POST", r"^/api/v1/grn/\d+/cartons/bulk-verify$", "grn.verify_quantity"),
    ("PATCH", r"^/api/v1/grn/\d+/carton-count$", "grn.repair_cartons"),
    ("POST", r"^/api/v1/grn/\d+/cartons/verify$", "grn.verify_quantity"),
    ("POST", r"^/api/v1/grn/\d+/lines/\d+/verify$", "grn.verify_quantity"),
    ("POST", r"^/api/v1/grn/\d+/receive$", "grn.receive"),
    ("GET", r"^/api/v1/storage/(?:suggestions|locations|floors|overview|section-balances|search|putaway|movements)$", "storage.read"),
    ("POST", r"^/api/v1/storage/putaway/\d+/confirm$", "storage.putaway"),
    ("POST", r"^/api/v1/storage/move$", "storage.move_carton"),
    ("GET", r"^/api/v1/storage/cartons$", "storage.read"),
    ("GET", r"^/api/v1/storage/cartons/\d+(?:/movements)?$", "storage.read"),
    ("GET", r"^/api/v1/storage/cartons/\d+/label$", "grn.read"),
    ("GET", r"^/api/v1/storage/cartons/\d+/(?:label|qr)$", "grn.read"),
    ("POST", r"^/api/v1/storage/cartons/\d+/move$", "storage.move_carton"),
    ("PUT", r"^/api/v1/storage/cartons/\d+/contents$", "grn.repair_cartons"),
    ("POST", r"^/api/v1/storage/cartons/\d+/location$", "storage.putaway"),
    ("GET", r"^/api/v1/rfid/tags$", "rfid.read"),
    ("GET", r"^/api/v1/rfid/loose-locations$", "rfid.read"),
    ("GET", r"^/api/v1/rfid/source-cartons$", "rfid.read"),
    ("POST", r"^/api/v1/rfid/tags$", "rfid.create"),
    ("POST", r"^/api/v1/rfid/tags/bulk$", "rfid.create"),
    ("GET", r"^/api/v1/rfid/tags/\d+/label$", "rfid.read"),
    ("GET", r"^/api/v1/rfid/tags/\d+/qr$", "rfid.read"),
    ("POST", r"^/api/v1/rfid/scans/simulate$", "rfid.scan"),
    ("GET", r"^/api/v1/sales/orders$", "sales.read"),
    ("GET", r"^/api/v1/handheld/orders$", "sales.read"),
    ("GET", r"^/api/v1/handheld/orders/search$", "sales.read"),
    ("GET", r"^/api/v1/handheld/orders/\d+/audit$", "sales.read"),
    ("GET", r"^/api/v1/sales/summary$", "sales.read"),
    ("GET", r"^/api/v1/sales/orders/export\.csv$", "sales.export"),
    ("POST", r"^/api/v1/sales/orders$", "sales.create"),
    ("PUT", r"^/api/v1/sales/orders/\d+$", "sales.update"),
    ("GET", r"^/api/v1/sales/orders/\d+(?:/events|/document\.pdf)?$", "sales.read"),
    ("GET", r"^/api/v1/handheld/orders/\d+$", "sales.read"),
    ("GET", r"^/api/v1/accounting/orders$", "sales.invoice"),
    ("GET", r"^/api/v1/sales/orders/\d+/invoice\.pdf$", "sales.invoice"),
    ("POST", r"^/api/v1/sales/orders/\d+/invoice$", "sales.invoice"),
    ("POST", r"^/api/v1/sales/orders/\d+/reserve$", "sales.reserve"),
    ("POST", r"^/api/v1/sales/orders/\d+/validate$", "sales.read"),
    ("POST", r"^/api/v1/sales/orders/\d+/picks/\d+/undo$", "sales.correct_pick"),
    ("POST", r"^/api/v1/sales/orders/\d+/picks$", "sales.pick"),
    ("POST", r"^/api/v1/handheld/orders/\d+/submit$", "sales.pick"),
    ("POST", r"^/api/v1/sales/orders/\d+/scan/resolve$", "rfid.scan"),
    ("POST", r"^/api/v1/sales/orders/\d+/dispatch$", "sales.dispatch"),
    ("POST", r"^/api/v1/sales/orders/\d+/cancel$", "sales.cancel"),
    ("POST", r"^/api/v1/sales/documents/extract$", "sales.ocr"),
    ("POST", r"^/api/v1/sales/documents/\d+/review$", "sales.create"),
    ("GET", r"^/api/v1/sales/product-matches$", "sales.ocr"),
    ("GET", r"^/api/v1/sales/documents/\d+/file$", "sales.read|sales.invoice"),
    ("GET", r"^/api/v1/variances(?:/summary|/export|/\d+)?$", "variances.read"),
    ("PATCH", r"^/api/v1/variances/\d+$", "variances.resolve"),
    ("POST", r"^/api/v1/storage/cartons/\d+/print-events$", "grn.print_qr"),
    ("POST", r"^/api/v1/rfid/tags/\d+/print-events$", "rfid.print"),
)


def permission_for_route(path: str, method: str) -> str | None:
    normalized_method = method.upper()
    for route_method, pattern, permission in _ROUTES:
        if route_method == normalized_method and re.fullmatch(pattern, path):
            return permission
    return None


LEGACY_PERMISSION_MAP = {
    "dashboard:read": {"dashboard.read"},
    "master:read": {"master.read"},
    "master:write": {"master.create", "master.update", "master.delete"},
    "inventory:read": {"inventory.read"},
    "inventory:write": {"inventory.create_batch", "inventory.update_batch", "inventory.delete_batch", "inventory.adjust", "inventory.release_quality"},
    "purchase:read": {"grn.read"},
    "purchase:write": {"grn.ocr", "grn.create", "grn.verify_quantity", "grn.receive", "grn.repair_cartons", "grn.print_qr"},
    "sales:read": {"sales.read"},
    "sales:write": {"sales.create", "sales.update", "sales.delete_draft", "sales.reserve", "sales.pick", "sales.correct_pick", "sales.cancel", "sales.dispatch", "sales.export", "sales.ocr"},
    "rfid:read": {"rfid.read"},
    "rfid:write": {"rfid.create", "rfid.scan", "rfid.print", "rfid.encode", "rfid.reprint"},
    "reports:read": {"variances.read", "variances.export", "inventory.read", "audit.read"},
    "auth:write": {"users.read", "users.create", "users.update", "users.delete", "users.assign_roles", "users.reset_password", "roles.read", "roles.create", "roles.update", "roles.delete", "roles.assign_permissions"},
}


DEFAULT_NAVIGATION = {
    item["key"]: item["key"] in {"dashboard", "account"}
    for item in NAVIGATION
}


def navigation_for_permissions(permission_codes: set[str]) -> dict[str, bool]:
    return {
        item["key"]: has_navigation_permission(item, permission_codes)
        for item in NAVIGATION
    }
