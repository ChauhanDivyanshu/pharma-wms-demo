import { AlertTriangle, BarChart3, Building2, ClipboardCheck, ClipboardList, Database, FileScan, KeyRound, LayoutDashboard, Package, PackageSearch, Printer, Radio, Settings, ShieldCheck, ShoppingCart, Truck, Users, Warehouse, Activity, Server, ScanLine, ReceiptText } from "lucide-react";

import type { View } from "../types/navigation";
export const navigation: { id: View; label: string; icon: typeof LayoutDashboard; permissionKey?: string }[] = [
  { id: "dashboard", label: "Dashboard", icon: LayoutDashboard, permissionKey: "dashboard" },
  { id: "master", label: "Warehouses & products", icon: Building2, permissionKey: "master" },
  { id: "batches", label: "Batches & stock", icon: PackageSearch, permissionKey: "batches" },
  { id: "inward", label: "Invoice OCR & GRN", icon: FileScan, permissionKey: "inward" },
  { id: "grn", label: "GRN history", icon: Truck, permissionKey: "grn" },
  { id: "outbound", label: "Sales & dispatch", icon: ShoppingCart, permissionKey: "outbound" },
  { id: "handheld", label: "Handheld picking", icon: ScanLine, permissionKey: "handheld" },
  { id: "accounting", label: "Accountant billing", icon: ReceiptText, permissionKey: "accounting" },
  { id: "inventory", label: "Product inventory", icon: Package, permissionKey: "inventory" },
  { id: "storage", label: "A–Z storage & putaway", icon: Warehouse, permissionKey: "storage" },
  { id: "rfid", label: "RFID & QR tags", icon: Radio, permissionKey: "rfid" },
  { id: "printer", label: "Roll Printer Settings", icon: Printer, permissionKey: "printer" },
  { id: "variance", label: "Variance & Reports", icon: AlertTriangle, permissionKey: "variance" },
  { id: "quality", label: "Returns & quality", icon: ClipboardCheck, permissionKey: "quality" },
  { id: "reports", label: "Reports", icon: BarChart3, permissionKey: "reports" },
  { id: "ledger", label: "Stock ledger", icon: ClipboardList, permissionKey: "ledger" },
  { id: "adminUsers", label: "Users", icon: Users, permissionKey: "admin-users" },
  { id: "adminRoles", label: "Roles & Permissions", icon: ShieldCheck, permissionKey: "admin-roles" },
  { id: "adminActivity", label: "Activity Logs", icon: Activity, permissionKey: "admin-activity" },
  { id: "adminSystem", label: "System Monitoring", icon: Server, permissionKey: "admin-system" },
  { id: "adminDatabase", label: "Database Management", icon: Database, permissionKey: "admin-database" },
  { id: "settings", label: "API connection", icon: Settings },
  { id: "account", label: "My account", icon: KeyRound },
];
// Groups are permanently visible parent sections; child links stay expanded
// underneath and are filtered individually by the user's permissions.
export const navigationGroups: { id: string; label: string; icon: typeof Warehouse; children: View[] }[] = [
  { id: "operations", label: "Warehouse Operations", icon: PackageSearch, children: ([
    "dashboard", "batches", "inventory", "variance", "quality", "reports", "ledger",
  ] as View[]) },
  { id: "master-data", label: "Master Data", icon: Database, children: ["master"] as View[] },
  { id: "storage", label: "Storage", icon: Warehouse, children: ["storage"] as View[] },
  { id: "receiving-operations", label: "Receiving Operations", icon: Truck, children: ["inward", "grn"] as View[] },
  { id: "printer-operations", label: "Printer Operations", icon: Printer, children: ["rfid", "printer"] as View[] },
  { id: "sales-operations", label: "Sales Operations", icon: ShoppingCart, children: ["outbound", "handheld"] as View[] },
  { id: "accounting", label: "Accounting", icon: ReceiptText, children: ["accounting"] as View[] },
  { id: "administration", label: "Administration", icon: ShieldCheck, children: ([
    "adminUsers", "adminRoles", "adminActivity", "adminSystem", "adminDatabase",
  ] as View[]) },
  { id: "account-settings", label: "System & account", icon: Settings, children: ["settings", "account"] as View[] },
];
export const viewPaths: Record<View,string> = {
  dashboard:"/", inventory:"/inventory", inward:"/inward", grn:"/grn", rfid:"/rfid",
  ledger:"/ledger", outbound:"/outbound", handheld:"/handheld", accounting:"/accounting", master:"/master", account:"/account",
  batches:"/batches", quality:"/quality", reports:"/reports", settings:"/settings",
  storage:"/storage", variance:"/variance-reports", printer:"/printer-settings",
  adminUsers:"/admin/users", adminRoles:"/admin/roles", adminActivity:"/admin/activity-logs",
  adminSystem:"/admin/system", adminDatabase:"/admin/database",
};

export function storageSectionFromPath(pathname: string): string | null {
  return /^\/storage\/([a-z])\/?$/i.exec(pathname)?.[1].toUpperCase() ?? null;
}

export function viewForPath(pathname: string): View | null {
  if (storageSectionFromPath(pathname)) return "storage";
  return (Object.entries(viewPaths).find(([, path]) => path === pathname)?.[0] as View | undefined) ?? null;
}
