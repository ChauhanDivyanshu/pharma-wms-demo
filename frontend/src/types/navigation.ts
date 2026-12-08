export type View = "dashboard" | "inventory" | "inward" | "grn" | "rfid" | "ledger" | "outbound" | "master" | "account" | "batches" | "purchasing" | "quality" | "reports" | "settings" | "storage" | "variance" | "printer";
export type ConnectionState = "checking" | "connected" | "disconnected";
export type DemoAccount = { username: string; password: string; display_name: string; role: string };
export type DemoAccountsResponse = { enabled: boolean; setup_required: boolean; accounts: DemoAccount[] };
