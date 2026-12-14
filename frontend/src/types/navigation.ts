export type View = "dashboard" | "inventory" | "inward" | "grn" | "rfid" | "ledger" | "outbound" | "handheld" | "accounting" | "master" | "account" | "batches" | "quality" | "reports" | "settings" | "storage" | "variance" | "printer" | "adminUsers" | "adminRoles" | "adminActivity" | "adminSystem" | "adminDatabase";
export type ConnectionState = "checking" | "connected" | "disconnected";
export type DemoAccount = { username: string; password: string; display_name: string; role: string };
export type DemoAccountsResponse = { enabled: boolean; setup_required: boolean; accounts: DemoAccount[] };
export type AuthUser = {
  id: number;
  username: string;
  display_name: string;
  full_name: string;
  email: string;
  phone: string;
  role: string;
  roles: {id:number; code:string; name:string}[];
  permissions: string[];
  navigation: Record<string, boolean>;
  must_change_password: boolean;
  authorization_version: number;
};
