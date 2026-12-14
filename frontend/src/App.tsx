import axios from "axios";
import { useEffect, useState } from "react";

import { useLocation, useNavigate } from "react-router-dom";
import { MainLayout } from "./layouts/MainLayout";
import { api, loadApiBaseUrl, saveApiBaseUrl, setApiPreviewMode, testApiConnection } from "./services/api";

import type { View } from "./types/navigation";
import type { ConnectionState } from "./types/navigation";
import { errorMessage } from "./utils/errorMessage";
import { PendingModule } from "./components/common/PendingModule";
import { Account } from "./pages/account/Account";
import { Login } from "./pages/auth/Login";
import { ApiSettings } from "./pages/settings/ApiSettings";
import { Dashboard } from "./pages/dashboard/Dashboard";
import { Inward } from "./pages/inward/Inward";
import { Inventory } from "./pages/inventory/Inventory";
import { Batches } from "./pages/batches/Batches";
import { Rfid } from "./pages/rfid/Rfid";
import { Grn } from "./pages/grn/Grn";
import { Ledger } from "./pages/ledger/Ledger";
import { Outbound } from "./pages/outbound/Outbound";
import { HandheldPicker } from "./pages/outbound/HandheldPicker";
import { Accounting } from "./pages/accounting/Accounting";
import { MasterData } from "./pages/master-data/MasterData";
import { Storage } from "./pages/storage/Storage";
import { StorageSection } from "./pages/storage/StorageSection";
import { VarianceReports } from "./pages/variance/VarianceReports";
import { Reports } from "./pages/reports/Reports";
import { PrinterSettings } from "./pages/settings/PrinterSettings";
import { Administration } from "./pages/admin/Administration";
import { storageSectionFromPath, viewForPath, viewPaths } from "./config/navigation";
import type { AuthUser } from "./types/navigation";
import { PermissionContext } from "./contexts/PermissionContext";

function storedAuthUser(): AuthUser | null {
  try {
    const value = sessionStorage.getItem("wms_user_context");
    return value ? JSON.parse(value) as AuthUser : null;
  } catch {
    return null;
  }
}

const viewPermissions: Partial<Record<View, string>> = {
  dashboard:"dashboard.read", master:"master.read", batches:"inventory.read",
  inward:"grn.ocr", grn:"grn.read", outbound:"sales.read", handheld:"sales.read", accounting:"sales.invoice",
  inventory:"inventory.read", storage:"storage.read", variance:"variances.read",
  printer:"printer.read", rfid:"rfid.read", ledger:"inventory.read", reports:"inventory.read",
  quality:"inventory.read", adminUsers:"users.read", adminRoles:"roles.read",
  adminActivity:"audit.read", adminSystem:"system.read", adminDatabase:"database.read",
};
const reportPermissions = [
  "inventory.read", "grn.read", "sales.read", "storage.read",
  "variances.read", "rfid.read", "printer.read",
];
function App() {
  const location = useLocation();
  const navigate = useNavigate();
  const view = viewForPath(location.pathname) || "dashboard";
  const storageLetter = storageSectionFromPath(location.pathname);
  const setView = (next:View) => navigate(viewPaths[next]);
  const [authenticated, setAuthenticated] = useState(Boolean(sessionStorage.getItem("wms_access_token")));
  const [authUser, setAuthUser] = useState<AuthUser | null>(storedAuthUser);
  const [restoring, setRestoring] = useState(!authenticated);
  const [username, setUsername] = useState(()=>sessionStorage.getItem("wms_username")||"");
  const [apiBaseUrl, setApiBaseUrl] = useState("");
  const [connectionState, setConnectionState] = useState<ConnectionState>("checking");
  const [connectionMessage, setConnectionMessage] = useState("Loading saved backend settings…");
  const [configReady, setConfigReady] = useState(false);
  const [previewMode, setPreviewMode] = useState(false);
  const [sidebarCollapsed, setSidebarCollapsed] = useState(false);

  useEffect(()=>{
    if(!viewForPath(location.pathname))navigate("/",{replace:true});
  },[location.pathname,navigate]);

  useEffect(() => {
    let active = true;
    loadApiBaseUrl().then(async url => {
      if (!active) return;
      setApiBaseUrl(url);
      try {
        await testApiConnection(url);
        if (active) {
          setConnectionState("connected");
          setConnectionMessage("Backend is reachable.");
        }
      } catch (error) {
        if (active) {
          setConnectionState("disconnected");
          setConnectionMessage(errorMessage(error));
        }
      }
    }).catch(error => {
      if (active) {
        setApiBaseUrl(api.defaults.baseURL || "");
        setConnectionState("disconnected");
        setConnectionMessage(errorMessage(error));
      }
    }).finally(() => {
      if (active) setConfigReady(true);
    });
    return () => { active = false; };
  }, []);

  useEffect(() => {
    if (!configReady) return;
    let active = true;
    const accept = (data: {access_token:string;refresh_token:string;user:AuthUser}) => {
      if (!active) return;
      sessionStorage.setItem("wms_access_token", data.access_token);
      sessionStorage.setItem("wms_refresh_token", data.refresh_token);
      sessionStorage.setItem("wms_username", data.user.username);
      sessionStorage.setItem("wms_user_context", JSON.stringify(data.user));
      setUsername(data.user.username);
      setAuthUser(data.user);
      setAuthenticated(true);
    };
    const restore = async () => {
      const accessToken = sessionStorage.getItem("wms_access_token");
      const refreshToken = sessionStorage.getItem("wms_refresh_token");
      if (accessToken) {
        try {
          const current = await api.get<AuthUser>("/auth/me");
          if (!active) return;
          sessionStorage.setItem("wms_user_context", JSON.stringify(current.data));
          sessionStorage.setItem("wms_username", current.data.username);
          setUsername(current.data.username);
          setAuthUser(current.data);
          setAuthenticated(true);
          setRestoring(false);
          return;
        } catch (error) {
          const status = axios.isAxiosError(error) ? error.response?.status : undefined;
          if (status !== 401) {
            const cachedUser = storedAuthUser();
            if (cachedUser) {
              setUsername(cachedUser.username);
              setAuthUser(cachedUser);
              setAuthenticated(true);
              setRestoring(false);
              return;
            }
          }
          sessionStorage.removeItem("wms_access_token");
        }
      }
      if (refreshToken) {
        try {
          const {data} = await api.post("/auth/refresh", {refresh_token: refreshToken});
          accept(data);
        } catch {
          sessionStorage.removeItem("wms_refresh_token");
          sessionStorage.removeItem("wms_access_token");
          sessionStorage.removeItem("wms_username");
          sessionStorage.removeItem("wms_user_context");
          setAuthenticated(false);
          setAuthUser(null);
        }
      } else {
        setAuthenticated(false);
        setAuthUser(null);
      }
      if (active) setRestoring(false);
    };
    void restore();
    const expired = () => {
      setAuthenticated(false);
      setUsername("");
      setAuthUser(null);
      sessionStorage.removeItem("wms_username");
      sessionStorage.removeItem("wms_user_context");
    };
    window.addEventListener("wms-session-expired", expired);
    return () => {
      active = false;
      window.removeEventListener("wms-session-expired", expired);
    };
  }, [configReady]);

  const finishLogin = (user: AuthUser) => {
    setApiPreviewMode(false);
    sessionStorage.setItem("wms_username",user.username);
    sessionStorage.setItem("wms_user_context",JSON.stringify(user));
    setUsername(user.username);
    setAuthUser(user);
    setAuthenticated(true);
    setPreviewMode(false);
  };
  const logout = async () => {
    setApiPreviewMode(false);
    const refreshToken = sessionStorage.getItem("wms_refresh_token");
    if (refreshToken) {
      try { await api.post("/auth/logout", {refresh_token:refreshToken}); }
      catch { /* local credentials are cleared even if the server is unavailable */ }
    }
    sessionStorage.removeItem("wms_access_token");
    sessionStorage.removeItem("wms_refresh_token");
    sessionStorage.removeItem("wms_username");
    sessionStorage.removeItem("wms_user_context");
    setAuthenticated(false);
    setUsername("");
    setAuthUser(null);
    setPreviewMode(false);
    setView("dashboard");
  };
  useEffect(()=>{
    if(authUser?.must_change_password&&view!=="account") navigate(viewPaths.account,{replace:true});
  },[authUser,view,navigate]);

  const saveConnection = async (value: string) => {
    const savedUrl = await saveApiBaseUrl(value);
    if (savedUrl !== apiBaseUrl) {
      setApiPreviewMode(false);
      sessionStorage.removeItem("wms_access_token");
      sessionStorage.removeItem("wms_refresh_token");
      sessionStorage.removeItem("wms_username");
      sessionStorage.removeItem("wms_user_context");
      setAuthenticated(false);
      setUsername("");
      setAuthUser(null);
      setPreviewMode(false);
    }
    setApiBaseUrl(savedUrl);
    setConnectionState("checking");
    try {
      await testApiConnection(savedUrl);
      setConnectionState("connected");
      setConnectionMessage("Backend is reachable.");
      return true;
    } catch (error) {
      setConnectionState("disconnected");
      setConnectionMessage(errorMessage(error));
      return false;
    }
  };
  if (!configReady || restoring) return <div className="login-shell"><div className="card login-card">Loading WMS desktop client…</div></div>;
  if (!authenticated && view === "settings") {
    return <ApiSettings apiBaseUrl={apiBaseUrl} connectionState={connectionState} connectionMessage={connectionMessage} onSave={saveConnection} onBack={() => setView("dashboard")}/>;
  }
  if (!authenticated) {
    return <Login onLogin={finishLogin} connectionState={connectionState} connectionMessage={connectionMessage}/>;
  }

  const requiredPermission = viewPermissions[view];
  const isSuperAdmin = Boolean(authUser?.roles?.some(role => role.code === "super_admin")
    || ["super admin", "superadministrator", "administrator", "admin"].includes(authUser?.role?.trim().toLowerCase() || ""));
  const canAccessView = (target: View) => {
    if (isSuperAdmin || target === "account" || target === "settings") return true;
    if (target === "reports") return reportPermissions.some(permission => authUser?.permissions.includes(permission));
    const permission = viewPermissions[target];
    return Boolean(permission && authUser?.permissions.includes(permission));
  };
  const accessDenied = !isSuperAdmin && (view === "reports"
    ? !reportPermissions.some(permission => authUser?.permissions.includes(permission))
    : view === "account" || view === "settings"
      ? false
      : !requiredPermission || !authUser?.permissions.includes(requiredPermission));
  return <PermissionContext.Provider value={authUser?.permissions ?? []}><MainLayout view={view} setView={setView} username={username} permissions={authUser?.permissions ?? []} superAdmin={isSuperAdmin} previewMode={previewMode} sidebarCollapsed={sidebarCollapsed} setSidebarCollapsed={setSidebarCollapsed} connectionState={connectionState} connectionMessage={connectionMessage} logout={logout}>
      <fieldset className="page-fieldset" disabled={previewMode && view !== "settings"}>
        {accessDenied && <div className="content"><section className="card pad"><div className="eyebrow">ACCESS CONTROL</div><h1>Access denied</h1><p>Your assigned roles do not grant permission to open this page. Ask an administrator to grant the required permission.</p><button className="button secondary" onClick={()=>setView("dashboard")}>Back to dashboard</button></section></div>}
        {!accessDenied && view === "dashboard" && <Dashboard setView={setView} canAccessView={canAccessView} connectionMessage={connectionMessage}/>}
        {!accessDenied && view === "inward" && <Inward setView={setView}/>}
        {!accessDenied && view === "inventory" && <Inventory/>}
        {!accessDenied && view === "storage" && (storageLetter ? <StorageSection key={storageLetter} letter={storageLetter}/> : <Storage/>)}
        {!accessDenied && view === "variance" && <VarianceReports/>}
        {!accessDenied && view === "printer" && <PrinterSettings canConfigure={Boolean(authUser?.permissions.includes("printer.configure"))}/>}
        {!accessDenied && view === "batches" && <Batches/>}
        {!accessDenied && view === "quality" && <PendingModule title="Returns and quality" eyebrow="QUALITY OPERATIONS" description="Return, inspection, and quality-disposition APIs are not currently exposed by the connected backend." items={["Customer and supplier returns","Quality inspection decisions","Quarantine and blocked-stock register"]}/>}
        {!accessDenied && view === "reports" && <Reports permissions={authUser?.permissions ?? []}/>}
        {!accessDenied && view === "rfid" && <Rfid/>}
        {!accessDenied && view === "grn" && <Grn/>}
        {!accessDenied && view === "ledger" && <Ledger/>}
        {!accessDenied && view === "outbound" && <Outbound/>}
        {!accessDenied && view === "handheld" && <HandheldPicker/>}
        {!accessDenied && view === "accounting" && <Accounting/>}
        {!accessDenied && view === "master" && <MasterData/>}
        {!accessDenied && view === "account" && <Account username={username} onPasswordChanged={()=>void logout()}/>}
        {!accessDenied && view === "settings" && <ApiSettings apiBaseUrl={apiBaseUrl} connectionState={connectionState} connectionMessage={connectionMessage} onSave={saveConnection}/>}
        {!accessDenied && ["adminUsers","adminRoles","adminActivity","adminSystem","adminDatabase"].includes(view) && authUser && <Administration view={view} user={authUser}/>}
      </fieldset>
  </MainLayout></PermissionContext.Provider>;
}

export default App;
