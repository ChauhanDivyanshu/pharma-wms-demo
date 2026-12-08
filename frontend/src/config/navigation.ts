import { AlertTriangle, BarChart3, Building2, ClipboardCheck, ClipboardList, FileScan, KeyRound, LayoutDashboard, Package, PackageSearch, Printer, Radio, Settings, ShoppingCart, Truck, Warehouse } from "lucide-react";

import type { View } from "../types/navigation";
export const navigation: { id: View; label: string; icon: typeof LayoutDashboard }[] = [
  { id: "dashboard", label: "Dashboard", icon: LayoutDashboard },
  { id: "master", label: "Warehouses & products", icon: Building2 },
  { id: "batches", label: "Batches & stock", icon: PackageSearch },
  { id: "purchasing", label: "Purchase orders", icon: ShoppingCart },
  { id: "inward", label: "Invoice OCR & GRN", icon: FileScan },
  { id: "grn", label: "GRN history", icon: Truck },
  { id: "outbound", label: "Sales & dispatch", icon: ShoppingCart },
  { id: "inventory", label: "Product inventory", icon: Package },
  { id: "storage", label: "A–Z storage & putaway", icon: Warehouse },
  { id: "rfid", label: "RFID & QR tags", icon: Radio },
  { id: "printer", label: "Roll printer settings", icon: Printer },
  { id: "variance", label: "Variance & Reports", icon: AlertTriangle },
  { id: "quality", label: "Returns & quality", icon: ClipboardCheck },
  { id: "reports", label: "Reports", icon: BarChart3 },
  { id: "ledger", label: "Stock ledger", icon: ClipboardList },
  { id: "settings", label: "API connection", icon: Settings },
  { id: "account", label: "My account", icon: KeyRound },
];
export const viewPaths: Record<View,string> = {
  dashboard:"/", inventory:"/inventory", inward:"/inward", grn:"/grn", rfid:"/rfid",
  ledger:"/ledger", outbound:"/outbound", master:"/master", account:"/account",
  batches:"/batches", purchasing:"/purchasing", quality:"/quality", reports:"/reports", settings:"/settings",
  storage:"/storage", variance:"/variance-reports", printer:"/printer-settings",
};

export function storageSectionFromPath(pathname: string): string | null {
  return /^\/storage\/([a-z])\/?$/i.exec(pathname)?.[1].toUpperCase() ?? null;
}

export function viewForPath(pathname: string): View | null {
  if (storageSectionFromPath(pathname)) return "storage";
  return (Object.entries(viewPaths).find(([, path]) => path === pathname)?.[0] as View | undefined) ?? null;
}
