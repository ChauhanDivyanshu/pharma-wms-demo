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
import { MasterData } from "./pages/master-data/MasterData";
import { Storage } from "./pages/storage/Storage";
import { StorageSection } from "./pages/storage/StorageSection";
import { VarianceReports } from "./pages/variance/VarianceReports";
import { PrinterSettings } from "./pages/settings/PrinterSettings";
import { storageSectionFromPath, viewForPath, viewPaths } from "./config/navigation";
function App() {
  const location = useLocation();
  const navigate = useNavigate();
  const view = viewForPath(location.pathname) || "dashboard";
  const storageLetter = storageSectionFromPath(location.pathname);
  const setView = (next:View) => navigate(viewPaths[next]);
  const [authenticated, setAuthenticated] = useState(Boolean(sessionStorage.getItem("wms_access_token")));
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
    const refreshToken = sessionStorage.getItem("wms_refresh_token");
    if (sessionStorage.getItem("wms_access_token")) {
      if (sessionStorage.getItem("wms_username")) {
        setRestoring(false);
      } else if (refreshToken) {
        api.post("/auth/refresh", {refresh_token: refreshToken}).then(({data}) => {
          sessionStorage.setItem("wms_access_token", data.access_token);
          sessionStorage.setItem("wms_refresh_token", data.refresh_token);
          sessionStorage.setItem("wms_username", data.user.username);
          setUsername(data.user.username);
          setAuthenticated(true);
        }).catch(() => {
          sessionStorage.removeItem("wms_refresh_token");
          sessionStorage.removeItem("wms_access_token");
          setAuthenticated(false);
        }).finally(() => setRestoring(false));
      } else {
        setAuthenticated(false);
        setRestoring(false);
      }
    } else if (refreshToken) {
      api.post("/auth/refresh", {refresh_token: refreshToken}).then(({data}) => {
        sessionStorage.setItem("wms_access_token", data.access_token);
        sessionStorage.setItem("wms_refresh_token", data.refresh_token);
        sessionStorage.setItem("wms_username", data.user.username);
        setUsername(data.user.username);
        setAuthenticated(true);
      }).catch(() => {
        sessionStorage.removeItem("wms_refresh_token");
      }).finally(() => setRestoring(false));
    } else {
      setRestoring(false);
    }
    const expired = () => {
      setAuthenticated(false);
      setUsername("");
      sessionStorage.removeItem("wms_username");
    };
    window.addEventListener("wms-session-expired", expired);
    return () => window.removeEventListener("wms-session-expired", expired);
  }, [configReady]);

  const finishLogin = (user: {username:string}) => {
    setApiPreviewMode(false);
    sessionStorage.setItem("wms_username",user.username);
    setUsername(user.username);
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
    setAuthenticated(false);
    setUsername("");
    setPreviewMode(false);
    setView("dashboard");
  };

  const saveConnection = async (value: string) => {
    const savedUrl = await saveApiBaseUrl(value);
    if (savedUrl !== apiBaseUrl) {
      setApiPreviewMode(false);
      sessionStorage.removeItem("wms_access_token");
      sessionStorage.removeItem("wms_refresh_token");
      sessionStorage.removeItem("wms_username");
      setAuthenticated(false);
      setUsername("");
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

  return <MainLayout view={view} setView={setView} username={username} previewMode={previewMode} sidebarCollapsed={sidebarCollapsed} setSidebarCollapsed={setSidebarCollapsed} connectionState={connectionState} connectionMessage={connectionMessage} logout={logout}>
      <fieldset className="page-fieldset" disabled={previewMode && view !== "settings"}>
        {view === "dashboard" && <Dashboard setView={setView} connectionMessage={connectionMessage}/>}
        {view === "inward" && <Inward setView={setView}/>}
        {view === "inventory" && <Inventory/>}
        {view === "storage" && (storageLetter ? <StorageSection key={storageLetter} letter={storageLetter}/> : <Storage/>)}
        {view === "variance" && <VarianceReports/>}
        {view === "printer" && <PrinterSettings/>}
        {view === "batches" && <Batches/>}
        {view === "purchasing" && <PendingModule title="Purchase orders" eyebrow="PROCUREMENT" description="Purchase-order APIs are not currently exposed by the connected backend. No local or sample order data is displayed." items={["Purchase-order register and approval status","Create and edit purchase orders","Supplier order lines and receipt tracking"]}/>}
        {view === "quality" && <PendingModule title="Returns and quality" eyebrow="QUALITY OPERATIONS" description="Return, inspection, and quality-disposition APIs are not currently exposed by the connected backend." items={["Customer and supplier returns","Quality inspection decisions","Quarantine and blocked-stock register"]}/>}
        {view === "reports" && <PendingModule title="Reports" eyebrow="OPERATIONAL REPORTING" description="Reporting and export APIs are not currently exposed by the connected backend. Reports are intentionally not populated with fabricated data." items={["Inventory and warehouse-wise stock","Expiry and low-stock reports","Stock movement, purchase, and sales reports"]}/>}
        {view === "rfid" && <Rfid/>}
        {view === "grn" && <Grn/>}
        {view === "ledger" && <Ledger/>}
        {view === "outbound" && <Outbound/>}
        {view === "master" && <MasterData/>}
        {view === "account" && <Account username={username} onPasswordChanged={()=>void logout()}/>}
        {view === "settings" && <ApiSettings apiBaseUrl={apiBaseUrl} connectionState={connectionState} connectionMessage={connectionMessage} onSave={saveConnection}/>}
      </fieldset>
  </MainLayout>;
}

export default App;
