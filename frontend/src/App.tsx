import { useEffect, useState } from "react";
import type { FormEvent, ReactNode } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useLocation, useNavigate } from "react-router-dom";
import {
  Activity, BarChart3, Boxes, Building2, ClipboardCheck, ClipboardList, Eye, EyeOff, FileScan, KeyRound, LockKeyhole,
  LayoutDashboard, LogOut, Menu, Package, PackageSearch, Plus, Printer, Radio, RotateCcw, Search, Settings,
  ShieldCheck, ShoppingCart, Truck, Upload, UserRound, Warehouse,
} from "lucide-react";
import {
  api, loadApiBaseUrl, saveApiBaseUrl, setApiPreviewMode, testApiConnection, type Batch, type Contact,
  type DashboardSummary, type ExtractedInvoice, type GrnReceiving, type Product, type RfidTag, type SalesOrder,
  type Warehouse as WarehouseRecord, type WarehouseLocation,
} from "./services/api";

type View = "dashboard" | "inventory" | "inward" | "grn" | "rfid" | "ledger" | "outbound" | "master" | "account" | "batches" | "purchasing" | "quality" | "reports" | "settings" | "storage";
type ConnectionState = "checking" | "connected" | "disconnected";
type DemoAccount = { username: string; password: string; display_name: string; role: string };
type DemoAccountsResponse = { enabled: boolean; setup_required: boolean; accounts: DemoAccount[] };
const navigation: { id: View; label: string; icon: typeof LayoutDashboard }[] = [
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
  { id: "quality", label: "Returns & quality", icon: ClipboardCheck },
  { id: "reports", label: "Reports", icon: BarChart3 },
  { id: "ledger", label: "Stock ledger", icon: ClipboardList },
  { id: "settings", label: "API connection", icon: Settings },
  { id: "account", label: "My account", icon: KeyRound },
];
const viewPaths: Record<View,string> = {
  dashboard:"/", inventory:"/inventory", inward:"/inward", grn:"/grn", rfid:"/rfid",
  ledger:"/ledger", outbound:"/outbound", master:"/master", account:"/account",
  batches:"/batches", purchasing:"/purchasing", quality:"/quality", reports:"/reports", settings:"/settings",
  storage:"/storage",
};

function App() {
  const location = useLocation();
  const navigate = useNavigate();
  const view = (Object.entries(viewPaths).find(([,path])=>path===location.pathname)?.[0] as View|undefined) || "dashboard";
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
    if(!Object.values(viewPaths).includes(location.pathname))navigate("/",{replace:true});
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

  const visibleNavigation = navigation.filter(item => !previewMode || item.id !== "account");
  const initials = username.split(/[\s@.-]+/).filter(Boolean).slice(0, 2).map(part => part[0].toUpperCase()).join("");
  return <div className={`${previewMode ? "shell readonly-preview" : "shell"}${sidebarCollapsed ? " sidebar-collapsed" : ""}`}>
    <aside className="sidebar">
      <button className="brand" onClick={()=>setView("dashboard")} aria-label="Go to dashboard"><span className="brand-icon">CF</span><span><strong>CareForm WMS</strong><small>Pharmaceutical warehouse</small></span></button>
      <div className="workspace-label">WAREHOUSE OPERATIONS</div>
      <nav>{visibleNavigation.map(({ id, label, icon: Icon }) => <button key={id} onClick={() => setView(id)} className={view === id ? "nav-item selected" : "nav-item"}><Icon size={18}/>{label}</button>)}</nav>
      <div className="sidebar-bottom"><span className={connectionState === "connected" ? "health-dot" : "health-dot disconnected"}/><span>{previewMode ? "Read-only UI preview" : `Signed in as ${username}`}</span><button className="logout-button" onClick={()=>void logout()} aria-label={previewMode ? "Exit preview" : "Log out"}><LogOut size={15}/></button></div>
    </aside>
    <main className="main">
      <header className="topbar">
        <div className="topbar-leading"><button className="sidebar-toggle" onClick={()=>setSidebarCollapsed(!sidebarCollapsed)} aria-label={sidebarCollapsed?"Expand navigation":"Collapse navigation"}><Menu size={17}/></button><div className="crumb"><Warehouse size={16}/> Care Formulation <span>/</span> {navigation.find(n => n.id === view)?.label}</div></div>
        <div className="top-actions">
          <span className={`connection-pill ${connectionState}`} title={connectionMessage}><span className="health-dot"/>{connectionState === "connected" ? "Backend connected" : connectionState === "checking" ? "Checking backend…" : "Backend not connected"}</span>
          <button className="user-avatar" onClick={()=>setView("account")} aria-label="Open account settings">{initials || "WMS"}</button>
        </div>
      </header>
      {previewMode && <div className="preview-banner">Read-only UI preview. No sample data is shown and all write actions are disabled. Configure and connect a backend to use live WMS workflows.</div>}
      <fieldset className="page-fieldset" disabled={previewMode && view !== "settings"}>
        {view === "dashboard" && <Dashboard setView={setView} connectionMessage={connectionMessage}/>}
        {view === "inward" && <Inward setView={setView}/>}
        {view === "inventory" && <Inventory/>}
        {view === "storage" && <Storage/>}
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
    </main>
  </div>;
}

function Account({username,onPasswordChanged}:{username:string;onPasswordChanged:()=>void}) {
  const [currentPassword,setCurrentPassword]=useState("");
  const [newPassword,setNewPassword]=useState("");
  const [confirmPassword,setConfirmPassword]=useState("");
  const [message,setMessage]=useState("");
  const change=useMutation({mutationFn:async()=>api.post("/auth/change-password",{current_password:currentPassword,new_password:newPassword}),onSuccess:()=>{setMessage("Password changed. Please sign in again with your new password.");setCurrentPassword("");setNewPassword("");setConfirmPassword("");window.setTimeout(onPasswordChanged,1200);},onError:e=>setMessage(errorMessage(e))});
  return <section className="content"><PageTitle eyebrow="USER SECURITY" title="My account" caption={`Signed in as ${username}. Update your password regularly.`}/>
    <article className="card pad company-card"><div className="eyebrow">WAREHOUSE OWNER</div><h2>Care Formulation Labs Pvt. Ltd.</h2><p>Pharmaceutical distribution and healthcare products · serving customers since 2010.</p><address>E-673, DSIIDC Industrial Area, Narela, Delhi 110040, India</address><div className="company-links"><a href="mailto:cfllabs@gmail.com">cfllabs@gmail.com</a>{["+91 11 4787 8729","+91 81787 27347","+91 98108 80627","+91 88827 92648"].map(phone=><a key={phone} href={`tel:${phone.replace(/[^\d+]/g,"")}`}>{phone}</a>)}</div></article>
    <article className="card pad account-card"><form onSubmit={event=>{event.preventDefault();if(newPassword!==confirmPassword){setMessage("New password and confirmation must match.");return;}if(newPassword.length<12){setMessage("Use at least 12 characters for the new password.");return;}change.mutate();}}>
      <label className="block-label">Current password<input type="password" autoComplete="current-password" value={currentPassword} onChange={event=>setCurrentPassword(event.target.value)} required/></label>
      <label className="block-label">New password<input type="password" autoComplete="new-password" minLength={12} value={newPassword} onChange={event=>setNewPassword(event.target.value)} required/></label>
      <label className="block-label">Confirm new password<input type="password" autoComplete="new-password" minLength={12} value={confirmPassword} onChange={event=>setConfirmPassword(event.target.value)} required/></label>
      <button className="button primary" disabled={change.isPending}>{change.isPending?"Updating…":"Change password"}</button>
      {message&&<div className={message.startsWith("Current password")||message.startsWith("Request")?"notice error":"notice"}>{message}</div>}
    </form></article>
  </section>;
}

function Login({
  onLogin,
  connectionState,
  connectionMessage,
}: {
  onLogin:(user:{username:string})=>void;
  connectionState:ConnectionState;
  connectionMessage:string;
}) {
  const [username,setUsername]=useState("");
  const [password,setPassword]=useState("");
  const [showPassword,setShowPassword]=useState(false);
  const [error,setError]=useState("");
  const demoAccounts=useQuery({
    queryKey:["login-demo-accounts"],
    queryFn:async()=> (await api.get<DemoAccountsResponse>("/auth/demo-accounts")).data,
    enabled:connectionState==="connected",
    retry:false,
    refetchOnWindowFocus:false,
  });
  const login=useMutation({mutationFn:async()=> (await api.post<{
    access_token:string;refresh_token:string;user:{username:string};
  }>("/auth/login",{username,password})).data,onSuccess:data=>{
    sessionStorage.setItem("wms_access_token",data.access_token);
    sessionStorage.setItem("wms_refresh_token",data.refresh_token);
    sessionStorage.setItem("wms_username",data.user.username);
    setError("");
    onLogin(data.user);
  },onError:e=>setError(errorMessage(e))});
  return <main className="login-shell"><div className="login-layout">
    <aside className="login-brand-panel">
      <div className="login-brand-content">
        <div className="login-brand-header">
          <div className="brand-icon" aria-hidden="true">CF</div>
          <div><div className="eyebrow">CARE FORMULATION LABS PVT. LTD.</div><div className="login-product-name">Care Formulation Pharma WMS</div></div>
        </div>
        <h1>Care for every medicine movement.</h1>
        <p>Pharmaceutical warehouse operations with accountable receiving, batch traceability and controlled stock handling.</p>
      </div>
      <div className="login-brand-showcase">
        <div className="login-capabilities" aria-label="Warehouse capabilities">
          <div><span className="login-capability-icon"><Package size={23}/></span><span className="login-capability-copy"><small>RECEIVING</small><strong>Accountable intake</strong></span></div>
          <div><span className="login-capability-icon"><Radio size={23}/></span><span className="login-capability-copy"><small>TRACEABILITY</small><strong>Batch-level records</strong></span></div>
          <div><span className="login-capability-icon"><Boxes size={23}/></span><span className="login-capability-copy"><small>STOCK HANDLING</small><strong>Controlled operations</strong></span></div>
          <div><span className="login-capability-icon"><ShieldCheck size={23}/></span><span className="login-capability-copy"><small>ACCESS</small><strong>Company accounts</strong></span></div>
        </div>
        <div className="login-warehouse-scene" role="img" aria-label="Illustration of pharmaceutical cartons and medicines in a warehouse">
          <svg viewBox="0 0 640 220" preserveAspectRatio="xMidYMid slice" aria-hidden="true">
            <defs>
              <linearGradient id="warehouse-wall" x1="0" x2="0" y1="0" y2="1"><stop stopColor="#154b45"/><stop offset="1" stopColor="#0b3834"/></linearGradient>
              <linearGradient id="warehouse-floor" x1="0" x2="1" y1="0" y2="0"><stop stopColor="#0b5046"/><stop offset=".55" stopColor="#24786a"/><stop offset="1" stopColor="#0c5148"/></linearGradient>
              <linearGradient id="carton" x1="0" x2="1" y1="0" y2="1"><stop stopColor="#f1d7ad"/><stop offset="1" stopColor="#c89d6c"/></linearGradient>
              <linearGradient id="bottle" x1="0" x2="1" y1="0" y2="0"><stop stopColor="#e9f1e7"/><stop offset=".5" stopColor="#fff"/><stop offset="1" stopColor="#bfd0c5"/></linearGradient>
            </defs>
            <rect width="640" height="220" fill="url(#warehouse-wall)"/>
            <g opacity=".43" stroke="#7ea69a" strokeWidth="5">
              <path d="M25 14v144M145 14v144M265 14v144M385 14v144M505 14v144M615 14v144"/>
              <path d="M18 45h604M18 96h604M18 147h604"/>
            </g>
            <g opacity=".55" fill="#a87d51">
              <path d="M42 20h70v23H42zM166 20h76v23h-76zM287 20h82v23h-82zM410 20h78v23h-78zM529 20h73v23h-73z"/>
              <path d="M51 71h83v22H51zM176 71h74v22h-74zM299 71h88v22h-88zM424 71h78v22h-78zM535 71h69v22h-69z"/>
              <path d="M32 121h91v22H32zM161 121h84v22h-84zM286 121h78v22h-78zM402 121h92v22h-92zM526 121h78v22h-78z"/>
            </g>
            <path d="M0 166h640v54H0z" fill="url(#warehouse-floor)"/>
            <path d="M0 169c110 18 174 5 271 18s199 15 369-8v41H0z" fill="#318578" opacity=".55"/>
            <g>
              <path d="M150 140h102v62H150z" fill="#bd9467"/><path d="M150 140l17-12h102l-17 12z" fill="#e1c096"/><path d="M252 140l17-12v62l-17 12z" fill="#a77c52"/><path d="M196 140v62" stroke="#ead1ac" strokeWidth="3" opacity=".7"/>
              <path d="M246 101h142v101H246z" fill="url(#carton)"/><path d="M246 101l27-19h142l-27 19z" fill="#f3dfbf"/><path d="M388 101l27-19v101l-27 19z" fill="#b48759"/><path d="M309 101v101" stroke="#f8e6c8" strokeWidth="5" opacity=".72"/>
              <rect x="284" y="115" width="31" height="35" rx="3" fill="#f4f4e8"/><path d="M296 122h7v7h7v7h-7v7h-7v-7h-7v-7h7z" fill="#53a991"/>
              <path d="M434 151h39v48h-39z" fill="#d9e3d6"/><path d="M438 143h31v12h-31z" fill="#4a534f"/><path d="M449 143v-8h10v8" fill="none" stroke="#4a534f" strokeWidth="4"/><path d="M440 165h27" stroke="#86a79a" strokeWidth="3"/>
              <path d="M480 159h35v40h-35z" fill="url(#bottle)"/><path d="M486 151h23v9h-23z" fill="#4b6258"/><path d="M485 174h25" stroke="#71a38f" strokeWidth="3"/>
              <rect x="523" y="171" width="53" height="23" rx="8" fill="#e7eee6"/><g fill="#a7c7b5"><circle cx="534" cy="182" r="5"/><circle cx="549" cy="182" r="5"/><circle cx="564" cy="182" r="5"/></g>
            </g>
          </svg>
        </div>
      </div>
      <div className="login-brand-footer">Serving healthcare since 2010</div>
    </aside>
    <form className="card login-card" onSubmit={event=>{event.preventDefault();login.mutate();}}>
      <div className="eyebrow">SECURE WAREHOUSE ACCESS</div><h2>Sign in to your WMS</h2>
      <p>Use your assigned company account to securely access warehouse operations.</p>
      <div className={`connection-summary ${connectionState}`} role="status" aria-live="polite"><span className={connectionState==="connected"?"health-dot":"health-dot disconnected"}/><span><strong>{connectionState==="connected"?"Backend connected":connectionState==="checking"?"Checking backend":"Backend not connected"}</strong><small>{connectionMessage}</small></span></div>
      <label className="block-label login-field">Username<UserRound size={16} aria-hidden="true"/><input type="text" name="username" placeholder="Enter your username" autoComplete="username" autoCapitalize="none" autoCorrect="off" spellCheck={false} value={username} onChange={event=>setUsername(event.target.value)} required/></label>
      <label className="block-label login-field">Password<span className="password-input"><LockKeyhole size={16} aria-hidden="true"/><input name="password" type={showPassword?"text":"password"} placeholder="Enter your password" autoComplete="current-password" value={password} onChange={event=>setPassword(event.target.value)} required/><button type="button" aria-label={showPassword?"Hide password":"Show password"} aria-pressed={showPassword} onClick={()=>setShowPassword(!showPassword)}>{showPassword?<EyeOff size={16}/>:<Eye size={16}/>}</button></span></label>
      {error&&<div className="notice error login-error" role="alert">{error}</div>}
      <button className="button primary wide login-submit" disabled={login.isPending}>{login.isPending?<><span className="login-spinner" aria-hidden="true"/>Signing in…</>:"Sign In Securely"}</button>
      <div className="login-footer">For authorized company accounts only.</div>
      {demoAccounts.data?.enabled&&demoAccounts.data.accounts.length>0&&<section className="login-demo-access" aria-label="Quick demo access">
        <div className="login-demo-heading">QUICK DEMO ACCESS</div>
        <div className="login-demo-options">{demoAccounts.data.accounts.map(account=>{
          const Icon=account.role==="Super Admin"?ShieldCheck:Warehouse;
          const detail=account.role==="Super Admin"?"Administration":account.role==="Store Manager"?"Store operations":"Company account";
          return <button className="login-demo-option" type="button" key={account.username} onClick={()=>{
            setUsername(account.username);
            setPassword(account.password);
            setError("");
          }}>
            <span className="login-demo-icon"><Icon size={16} aria-hidden="true"/></span>
            <span><strong>{account.role}</strong><small>{detail}</small></span>
          </button>;
        })}</div>
        <div className="login-demo-note">Selecting a role fills the fields; sign-in is still verified by the backend.</div>
      </section>}
      {demoAccounts.isError&&connectionState==="connected"&&<div className="login-demo-error" role="status">Quick access could not be loaded: {errorMessage(demoAccounts.error)}</div>}
    </form>
  </div></main>;
}

function ApiSettings({
  apiBaseUrl,
  connectionState,
  connectionMessage,
  onSave,
  onBack,
}: {
  apiBaseUrl:string;
  connectionState:ConnectionState;
  connectionMessage:string;
  onSave:(value:string)=>Promise<boolean>;
  onBack?:()=>void;
}) {
  const [draft,setDraft]=useState(apiBaseUrl);
  const [message,setMessage]=useState("");
  const [isSaving,setIsSaving]=useState(false);
  useEffect(()=>setDraft(apiBaseUrl),[apiBaseUrl]);
  const save=async(event:FormEvent<HTMLFormElement>)=>{
    event.preventDefault();
    setMessage("");
    setIsSaving(true);
    try {
      const connected = await onSave(draft);
      setMessage(connected
        ? "Backend URL saved and the health check passed."
        : "Backend URL saved, but the backend health check failed. Verify the URL and server availability.");
    } catch (error) {
      setMessage(`Backend URL could not be saved: ${errorMessage(error)}`);
    } finally {
      setIsSaving(false);
    }
  };
  return <main className={onBack?"login-shell settings-shell":"content"}>
    <article className={`card pad connection-card ${onBack?"prelogin-settings":""}`}>
      <PageTitle eyebrow="DESKTOP CLIENT SETTINGS" title="Backend connection" caption="Connect this frontend to the local WMS API during development, then switch to your deployed server when it is ready."/>
      <form onSubmit={event=>void save(event)}>
        <label className="block-label">Backend URL
          <input type="url" value={draft} onChange={event=>setDraft(event.target.value)} placeholder="http://127.0.0.1:18080" required/>
        </label>
        <small className="field-hint">Current local API: http://127.0.0.1:18080/api/v1. The /api/v1 path is added automatically; use HTTPS for deployed servers.</small>
        <div className="connection-status"><span className={connectionState==="connected"?"health-dot":"health-dot disconnected"}/><span>{connectionState==="connected"?"Connected":connectionState==="checking"?"Checking connection":"Not connected"} · {connectionMessage}</span></div>
        {message&&<div className={message.includes("passed")?"notice":"notice error"} role="status">{message}</div>}
        <div className="form-actions"><button className="button primary" disabled={isSaving}><RotateCcw size={15}/>{isSaving?"Checking…":"Save & test connection"}</button>{onBack&&<button type="button" className="button secondary" onClick={onBack}>Back to sign in</button>}</div>
      </form>
      <div className="notice">The local API allows the desktop origin <code>wms://app</code> and development origin <code>http://127.0.0.1:5173</code>. When deploying, allow the corresponding production client origin in the server CORS policy.</div>
    </article>
  </main>;
}

function PendingModule({title,eyebrow,description,items}:{title:string;eyebrow:string;description:string;items:string[]}) {
  return <section className="content">
    <PageTitle eyebrow={eyebrow} title={title} caption="Frontend workspace available · backend integration pending"/>
    <article className="card pad pending-card">
      <div className="pending-label"><ClipboardList size={18}/> API NOT AVAILABLE</div>
      <p>{description}</p>
      <ul>{items.map(item=><li key={item}>{item}<span>Pending backend API</span></li>)}</ul>
      <small>No sample values or pretend actions are shown here.</small>
    </article>
  </section>;
}

function PageTitle({ eyebrow, title, caption, action }: {eyebrow:string;title:string;caption:string;action?:ReactNode}) {
  return <div className="page-title"><div><div className="eyebrow">{eyebrow}</div><h1>{title}</h1><p>{caption}</p></div>{action}</div>;
}

function Dashboard({setView,connectionMessage}:{setView:(view:View)=>void;connectionMessage:string}) {
  const query = useQuery({queryKey:["dashboard"],queryFn:async()=> (await api.get<DashboardSummary>("/dashboard/summary")).data});
  const summary=query.data;
  const metrics=[
    ["Products",summary?.products,Package,"inventory"],
    ["Warehouses",summary?.warehouses,Warehouse,"master"],
    ["Batch records",summary?.batches,Boxes,"batches"],
    ["Physical stock units",summary?.physical_stock,Activity,"batches"],
  ] as const;
  return <section className="content"><PageTitle eyebrow="OPERATIONS OVERVIEW" title="Warehouse dashboard" caption="Live totals from the configured WMS backend." action={<button className="button primary" onClick={()=>setView("inward")}><Upload size={16}/> Receive stock</button>}/>
    {query.isError&&<Notice error={`Live dashboard data is unavailable. ${connectionMessage} No sample totals are displayed.`}/>}
    <div className="metric-grid">{metrics.map(([label,value,Icon,target])=><button className="metric card metric-button" key={label} onClick={()=>setView(target)} aria-label={`Open ${label}`}><div className="metric-icon"><Icon size={18}/></div><div className="metric-label">{label}</div><div className="metric-value">{query.isLoading?"…":query.isError?"—":Number(value??0).toLocaleString("en-IN")}</div><div className="metric-foot">{query.isError?"No live data":"Open live records →"}</div></button>)}</div>
    <div className="dashboard-grid"><article className="card section-card"><div className="card-heading"><div><div className="eyebrow">INWARD PROCESS</div><h2>Invoice capture & stock receipt</h2></div><ShieldCheck size={18} className="teal"/></div><p>Review invoice lines, verify every physical carton and item quantity, then explicitly complete the GRN. Stock is not posted early.</p><button className="button secondary" onClick={()=>setView("inward")}>Open invoice review <span>→</span></button></article>
    <article className="card section-card"><div className="card-heading"><div><div className="eyebrow">TRACEABILITY</div><h2>RFID / QR label station</h2></div><Radio size={18} className="teal"/></div><p>Generate EPCs and QR labels for cartons. Reader events are simulated and clearly identified.</p><button className="button secondary" onClick={()=>setView("rfid")}>Open tag station <span>→</span></button></article></div>
    <article className="card section-card dashboard-pending"><div className="eyebrow">ADDITIONAL LIVE METRICS</div><h2>Operational queues</h2><p>The dashboard API exposes master-data and physical-stock totals. Use the batch, GRN, sales-order and ledger screens for their live detail records; the dashboard does not invent roll-up metrics.</p><div className="pending-metric-list"><span>Low-stock alerts · API pending</span><span>Expiry details · see Batches & stock</span><span>Purchase queue · API pending</span><span>Recent transactions · see Stock ledger</span></div></article>
    <div className="card bottom-note"><Activity size={17}/><span><strong>Backend-managed data</strong> · The desktop client does not create a local database or run the backend. RFID scans are simulation-only.</span></div>
  </section>;
}

function Notice({error}:{error:string}) { return <div className="notice error">{error}</div>; }

function alphabeticalSuggestion(name:string):string|null {
  const firstLetter=name.normalize("NFKD").match(/[A-Za-z]/)?.[0];
  return firstLetter?.toUpperCase()||null;
}

function Inward({setView}:{setView:(view:View)=>void}) {
  const location=useLocation();
  const navigate=useNavigate();
  const queryClient=useQueryClient();
  const receivingId=Number(new URLSearchParams(location.search).get("grn"))||null;
  const [file,setFile]=useState<File|null>(null);
  const [invoice,setInvoice]=useState<ExtractedInvoice|null>(null);
  const [detectedCartonCount,setDetectedCartonCount]=useState<number|null>(null);
  const [message,setMessage]=useState("");
  const receiving=useQuery({
    queryKey:["grn-receiving",receivingId],
    queryFn:async()=> (await api.get<GrnReceiving>(`/grn/${receivingId}`)).data,
    enabled:Boolean(receivingId),
  });
  const extract=useMutation({mutationFn:async()=>{
    if(!file) throw new Error("Choose a PDF or image invoice.");
    const body=new FormData();body.append("file",file);
    return (await api.post<ExtractedInvoice>("/documents/extract",body,{headers:{"Content-Type":"multipart/form-data"}})).data;
  },onSuccess:(data)=>{setInvoice(data);setDetectedCartonCount(data.expected_cartons);setMessage("Document extracted. Review and correct every item and carton count.");},onError:(e)=>setMessage(errorMessage(e))});
  const post=useMutation({mutationFn:async()=>{
    if(!invoice)throw new Error("Extract an invoice first.");
    if(!invoice.expected_cartons||invoice.expected_cartons<1)throw new Error("Enter the invoice's expected carton count.");
    if(invoice.lines.some(line=>!line.product_name.trim()||!line.expiry_date||line.quantity<1))throw new Error("Every line needs a product, valid expiry date and quantity.");
    const {data}=await api.post<{id:number}>("/grn",{document_id:invoice.document_id,invoice_number:invoice.invoice_number||`MANUAL-${Date.now()}`,invoice_date:invoice.invoice_date,party_name:invoice.party_name,total_paise:invoice.grand_total_paise,expected_cartons:invoice.expected_cartons,lines:invoice.lines});
    return data;
  },onSuccess:async(data)=>{await queryClient.invalidateQueries({queryKey:["grn"]});navigate(`/inward?grn=${data.id}`);},onError:(e)=>setMessage(errorMessage(e))});
  const scanCarton=useMutation({
    mutationFn:async(cartonCode:string)=>api.post(`/grn/${receivingId}/cartons/verify`,{carton_code:cartonCode.trim()}),
    onSuccess:async()=>{setMessage("Carton verified.");await queryClient.invalidateQueries({queryKey:["grn-receiving",receivingId]});await queryClient.invalidateQueries({queryKey:["grn"]});},
    onError:e=>setMessage(errorMessage(e)),
  });
  const verifyLine=useMutation({
    mutationFn:async(input:{id:number;quantity:number})=>api.post(`/grn/${receivingId}/lines/${input.id}/verify`,{verified_quantity:input.quantity}),
    onSuccess:async()=>{await queryClient.invalidateQueries({queryKey:["grn-receiving",receivingId]});},
    onError:e=>setMessage(errorMessage(e)),
  });
  const receive=useMutation({
    mutationFn:async()=>api.post(`/grn/${receivingId}/receive`),
    onSuccess:async()=>{setMessage("Receipt completed. Verified stock and ledger movements have been posted.");await queryClient.invalidateQueries();},
    onError:e=>setMessage(errorMessage(e)),
  });
  const [cartonCode,setCartonCode]=useState("");
  const [cartonCountDrafts,setCartonCountDrafts]=useState<Record<number,string>>({});
  const [verifiedQuantities,setVerifiedQuantities]=useState<Record<number,string>>({});
  const [cartonContents,setCartonContents]=useState<Record<number,Record<number,string>>>({});
  const updateCartonCount=useMutation({
    mutationFn:async(input:{documentId:number;count:number})=>
      (await api.patch<{id:number;expected_cartons:number}>(`/grn/${input.documentId}/carton-count`,{expected_cartons:input.count})).data,
    onSuccess:async(data)=>{setMessage(`Expected carton count updated to ${data.expected_cartons}.`);setCartonCountDrafts(current=>({...current,[data.id]:String(data.expected_cartons)}));await queryClient.invalidateQueries({queryKey:["grn-receiving",data.id]});await queryClient.invalidateQueries({queryKey:["grn"]});},
    onError:error=>setMessage(errorMessage(error)),
  });
  const saveCartonContents=useMutation({
    mutationFn:async(input:{cartonId:number;items:{grn_line_id:number;quantity:number}[]})=>
      api.put(`/storage/cartons/${input.cartonId}/contents`,{items:input.items}),
    onSuccess:async()=>{setMessage("Carton contents saved; mixed-section cartons are identified for mixed storage.");await queryClient.invalidateQueries({queryKey:["grn-receiving",receivingId]});},
    onError:error=>setMessage(errorMessage(error)),
  });
  const printCartonQr=async(carton:{id:number;carton_code:string})=>{
    try {
      const {data}=await api.get<Blob>(`/storage/cartons/${carton.id}/qr`,{responseType:"blob"});
      const imageUrl=await new Promise<string>((resolve,reject)=>{
        const reader=new FileReader();
        reader.onload=()=>typeof reader.result==="string"?resolve(reader.result):reject(new Error("QR image could not be read."));
        reader.onerror=()=>reject(new Error("QR image could not be read."));
        reader.readAsDataURL(data);
      });
      const frame=document.createElement("iframe");
      frame.title="Carton QR print preview";
      frame.className="print-frame";
      document.body.appendChild(frame);
      const doc=frame.contentDocument;
      if(!doc)throw new Error("The print preview could not be opened.");
      doc.open();
      doc.write("<!doctype html><html><head><title>Carton QR label</title><style>body{font:14px Arial;text-align:center;padding:24px;color:#111}img{width:220px;height:220px}.code{font:12px monospace;margin:10px}</style></head><body><main><h2></h2><p></p><img alt='Carton QR'><div class='code'></div></main></body></html>");
      doc.close();
      doc.querySelector("h2")!.textContent="Care Formulation Labs";
      doc.querySelector("p")!.textContent=`GRN ${receivingId} · ${carton.carton_code}`;
      doc.querySelector(".code")!.textContent=`Carton record ${carton.id}`;
      const image=doc.querySelector("img") as HTMLImageElement;
      const cleanup=()=>frame.remove();
      frame.contentWindow?.addEventListener("afterprint",cleanup,{once:true});
      window.setTimeout(()=>{if(frame.isConnected)cleanup();},60_000);
      image.onload=()=>window.setTimeout(()=>{frame.contentWindow?.focus();frame.contentWindow?.print();},100);
      image.onerror=()=>{cleanup();setMessage("Carton QR could not be loaded for printing.");};
      image.src=imageUrl;
    } catch(error) {
      setMessage(errorMessage(error));
    }
  };

  if(receivingId) {
    const grn=receiving.data;
    const cartonAllocations=new Map<number,number>();
    for(const carton of grn?.cartons||[])for(const item of carton.items)cartonAllocations.set(item.grn_line_id,(cartonAllocations.get(item.grn_line_id)||0)+item.quantity);
    const cartonsWithContents=grn?.cartons.filter(carton=>carton.items.length>0).length||0;
    const contentsMatch=Boolean(grn&&grn.lines.every(line=>line.verified&&cartonAllocations.get(line.id)===line.verified_quantity));
    const canReceive=Boolean(grn&&grn.status==="RECEIVING"&&grn.verified_cartons===grn.expected_cartons&&grn.cartons.length===grn.expected_cartons&&grn.lines.length>0&&contentsMatch&&cartonsWithContents===grn.expected_cartons);
    return <section className="content"><PageTitle eyebrow="INWARD · PHYSICAL VERIFICATION" title="Verify received cartons" caption="Compare every physical carton and invoice line before any stock is added to inventory." action={<button className="button secondary" onClick={()=>setView("grn")}>GRN history</button>}/>
      {receiving.isError&&<Notice error={`Unable to load this GRN. ${errorMessage(receiving.error)}`}/>}
      {grn&&<><article className="card pad receiving-summary"><div><div className="eyebrow">GRN-{String(grn.id).padStart(5,"0")}</div><h2>{grn.invoice_number}</h2><p>{grn.party_name||"Supplier not identified"} · {grn.invoice_date||"Date not identified"}</p></div><div className="receiving-count"><strong>{grn.verified_cartons} / {grn.expected_cartons}</strong><span>cartons verified</span></div><span className={grn.status==="POSTED"?"pill":"pill warning"}>{grn.status}</span>
        {grn.status==="RECEIVING"&&<form className="carton-count-correction" onSubmit={event=>{event.preventDefault();const count=Number(cartonCountDrafts[grn.id]??grn.expected_cartons);if(Number.isSafeInteger(count)&&count>=1)updateCartonCount.mutate({documentId:grn.id,count});}}>
          <label>Actual cartons expected<input type="number" min={Math.max(1,grn.verified_cartons)} step="1" value={cartonCountDrafts[grn.id]??String(grn.expected_cartons)} onChange={event=>setCartonCountDrafts({...cartonCountDrafts,[grn.id]:event.target.value})}/></label>
          <button className="button secondary" disabled={updateCartonCount.isPending||!Number.isSafeInteger(Number(cartonCountDrafts[grn.id]??grn.expected_cartons))||Number(cartonCountDrafts[grn.id]??grn.expected_cartons)<1||Number(cartonCountDrafts[grn.id]??grn.expected_cartons)===grn.expected_cartons}>{updateCartonCount.isPending?"Updating…":"Update carton count"}</button>
          <small>Use the physical delivery count. Product-line count and unit quantity do not determine carton count; scanned cartons cannot be removed.</small>
        </form>}
      </article>
        {grn.status==="RECEIVING"&&<article className="card pad receiving-card"><div className="section-title"><span className="step">01</span><div><h2>Verify each carton</h2><p>Scan a barcode or type the unique carton reference shown on its label.</p></div></div><form className="carton-scan-form" onSubmit={event=>{event.preventDefault();if(cartonCode.trim()){scanCarton.mutate(cartonCode);setCartonCode("");}}}><input aria-label="Carton code" autoComplete="off" placeholder="Scan or enter carton code" value={cartonCode} onChange={event=>setCartonCode(event.target.value)} required/><button className="button primary" disabled={!cartonCode.trim()||scanCarton.isPending||grn.verified_cartons>=grn.expected_cartons}>{scanCarton.isPending?"Verifying…":"Verify carton"}</button></form>
          {grn.cartons.length>0&&<div className="carton-register">{grn.cartons.map((carton,index)=><article className="carton-register-item" key={carton.id}>
            <div className="carton-register-heading"><span className="verified-carton"><ShieldCheck size={14}/><strong>{carton.carton_code}</strong><small>Carton {index+1} · {carton.status} · {carton.mixed?"MIXED":"Single section"}</small></span><button type="button" className="button light" onClick={()=>void printCartonQr(carton)}><Printer size={14}/> Print QR</button></div>
            <details><summary>Assign actual carton contents</summary><p>Enter only quantities physically verified in this carton. More than one medicine section will mark it mixed.</p>
              <div className="carton-content-grid">{grn.lines.map(line=><label key={line.id}>{line.product} · {line.batch}<input type="number" min="0" max={line.expected_quantity} value={cartonContents[carton.id]?.[line.id]??String(carton.items.find(item=>item.grn_line_id===line.id)?.quantity||"")} onChange={event=>{const current=cartonContents[carton.id]||Object.fromEntries(carton.items.map(item=>[item.grn_line_id,String(item.quantity)]));setCartonContents({...cartonContents,[carton.id]:{...current,[line.id]:event.target.value}});}}/></label>)}</div>
              <button type="button" className="button secondary" disabled={saveCartonContents.isPending||!cartonContents[carton.id]} onClick={()=>{
                const items=Object.entries(cartonContents[carton.id]||{}).filter(([,quantity])=>Number(quantity)>0).map(([lineId,quantity])=>({grn_line_id:Number(lineId),quantity:Number(quantity)}));
                saveCartonContents.mutate({cartonId:carton.id,items});
              }}>{saveCartonContents.isPending?"Saving…":"Save carton contents"}</button>
            </details>
          </article>)}</div>}
        </article>}
        <article className="card table-card receiving-lines"><div className="receiving-table-heading"><div><div className="eyebrow">INVOICE LINE ITEMS</div><h2>Physical quantity check</h2></div><div className="receiving-checks"><span>{grn.lines.filter(line=>line.verified).length} / {grn.lines.length} lines matched</span><span>{cartonsWithContents} / {grn.expected_cartons} cartons with contents saved</span></div></div>
          <div className="table-scroll"><table><thead><tr><th>Product</th><th>Batch</th><th>Expiry</th><th>Invoice qty</th><th>Counted qty</th><th>Match</th><th>Action</th></tr></thead><tbody>{grn.lines.map(line=><tr key={line.id}><td><strong>{line.product}</strong></td><td className="mono">{line.batch}</td><td>{line.expiry_date}</td><td>{line.expected_quantity.toLocaleString("en-IN")}</td><td><input aria-label={`Counted quantity for ${line.product}`} className="table-input quantity" type="number" min="0" value={verifiedQuantities[line.id]??line.verified_quantity??""} disabled={grn.status!=="RECEIVING"} onChange={event=>setVerifiedQuantities({...verifiedQuantities,[line.id]:event.target.value})}/></td><td><span className={line.verified?"pill":"pill warning"}>{line.verified?"MATCHED":line.verified_quantity===null?"PENDING":`MISMATCH · ${line.verified_quantity}`}</span></td><td>{grn.status==="RECEIVING"&&<button className="button light" disabled={verifyLine.isPending||verifiedQuantities[line.id]===undefined&&line.verified_quantity===null||verifiedQuantities[line.id]!==undefined&&verifiedQuantities[line.id]===""} onClick={()=>verifyLine.mutate({id:line.id,quantity:Number(verifiedQuantities[line.id]??line.verified_quantity)})}>{line.verified?"Update count":"Verify qty"}</button>}</td></tr>)}</tbody></table></div>
          {!grn.lines.length&&<div className="empty">This GRN has no saved product lines.</div>}
          {grn.status==="RECEIVING"&&<div className="post-row"><span>Inventory stays unchanged until every carton is scanned, its contents are assigned, and the total quantities match.</span><button className="button primary" disabled={!canReceive||receive.isPending} onClick={()=>receive.mutate()}>{receive.isPending?"Posting stock…":"Complete receipt & post stock"}</button></div>}
        </article>
      </>}
      {message&&<div className={message.startsWith("Request")||message.startsWith("Unable")?"notice error":"notice"}>{message}</div>}
    </section>;
  }
  return <section className="content"><PageTitle eyebrow="INWARD · DOCUMENT REVIEW" title="Invoice OCR & GRN" caption="Extract from searchable PDF, correct the fields, and explicitly post verified stock."/>
    <div className="notice">Review and correct OCR results. The GRN remains pending until every expected carton and item quantity is verified; stock is posted only after receipt completion.</div>
    <div className="workflow-grid"><article className="card pad"><div className="section-title"><span className="step">01</span><div><h2>Upload source invoice</h2><p>Local PDF/image OCR · maximum 20 MB</p></div></div>
      <label className="drop-area"><FileScan size={26}/><strong>{file?.name||"Choose a PDF or invoice image"}</strong><span>PDF, JPEG or PNG · nothing is posted automatically</span><input type="file" accept=".pdf,.png,.jpg,.jpeg,application/pdf,image/png,image/jpeg" onChange={e=>setFile(e.target.files?.[0]||null)}/></label>
      <button className="button primary wide" disabled={!file||extract.isPending} onClick={()=>extract.mutate()}>{extract.isPending?"Extracting…":"Extract invoice fields"}</button>
      {message&&<div className={message.startsWith("Unable")||message.startsWith("Request")||message.startsWith("Could")?"notice error":"notice"}>{message}</div>}
    </article>
    <article className="card pad"><div className="section-title"><span className="step">02</span><div><h2>Review extracted fields</h2><p>Human verification required before stock posting</p></div></div>
      {!invoice?<div className="empty">Upload a PDF to see extracted fields here.</div>:<>
        <div className="field-grid"><label>Invoice number<input value={invoice.invoice_number} onChange={e=>setInvoice({...invoice,invoice_number:e.target.value})}/></label><label>Invoice date<input value={invoice.invoice_date} onChange={e=>setInvoice({...invoice,invoice_date:e.target.value})}/></label><label className="span">Supplier / party<input value={invoice.party_name} onChange={e=>setInvoice({...invoice,party_name:e.target.value})}/></label><label>Physical cartons expected<input type="number" min="1" value={invoice.expected_cartons??""} onChange={e=>setInvoice({...invoice,expected_cartons:e.target.value?Number(e.target.value):null})}/><small className="field-hint">{detectedCartonCount===null?"OCR did not find a carton count. Count the physical cartons; product lines and unit quantity cannot determine it.":`OCR read Cases: ${detectedCartonCount}. Confirm it against the physical delivery and edit this value if they differ.`}</small></label></div>
        <div className="table-scroll"><table><thead><tr><th>Product</th><th>HSN</th><th>Batch</th><th>Pack</th><th>Manufacturer</th><th>Mfg date</th><th>Expiry</th><th>MRP ₹</th><th>Qty</th><th>OCR</th><th></th></tr></thead><tbody>{invoice.lines.map((line,i)=><tr key={`${line.product_name}-${i}`}><td><input className="table-input" value={line.product_name} aria-label={`Product line ${i+1}`} onChange={e=>setInvoice({...invoice,lines:invoice.lines.map((item,j)=>j===i?{...item,product_name:e.target.value}:item)})}/></td><td><input className="table-input small-field" value={line.hsn} aria-label="HSN" onChange={e=>setInvoice({...invoice,lines:invoice.lines.map((item,j)=>j===i?{...item,hsn:e.target.value}:item)})}/></td><td><input className="table-input mono" value={line.batch} aria-label="Batch" onChange={e=>setInvoice({...invoice,lines:invoice.lines.map((item,j)=>j===i?{...item,batch:e.target.value}:item)})}/></td><td><input className="table-input" value={line.pack} aria-label="Pack size" onChange={e=>setInvoice({...invoice,lines:invoice.lines.map((item,j)=>j===i?{...item,pack:e.target.value}:item)})}/></td><td><input className="table-input" value={line.manufacturer} aria-label="Manufacturer" onChange={e=>setInvoice({...invoice,lines:invoice.lines.map((item,j)=>j===i?{...item,manufacturer:e.target.value}:item)})}/></td><td><input className="table-input" type="date" value={line.manufacturing_date??""} aria-label="Manufacturing date" onChange={e=>setInvoice({...invoice,lines:invoice.lines.map((item,j)=>j===i?{...item,manufacturing_date:e.target.value||null}:item)})}/></td><td><input className="table-input" type="date" value={line.expiry_date} aria-label="Expiry date" onChange={e=>setInvoice({...invoice,lines:invoice.lines.map((item,j)=>j===i?{...item,expiry_date:e.target.value}:item)})}/></td><td><input className="table-input quantity" type="number" min="0" step="0.01" value={(line.mrp_paise/100).toFixed(2)} aria-label="MRP in rupees" onChange={e=>setInvoice({...invoice,lines:invoice.lines.map((item,j)=>j===i?{...item,mrp_paise:Math.round(Number(e.target.value)*100)}:item)})}/></td><td><input className="table-input quantity" type="number" min="1" value={line.quantity} aria-label="Invoice quantity" onChange={e=>setInvoice({...invoice,lines:invoice.lines.map((item,j)=>j===i?{...item,quantity:Number(e.target.value)}:item)})}/></td><td>{Math.round(line.confidence*100)}%</td><td><button className="button light line-remove" aria-label={`Remove product line ${i+1}`} onClick={()=>setInvoice({...invoice,lines:invoice.lines.filter((_,j)=>j!==i)})}>×</button></td></tr>)}</tbody></table></div>
        <div className="notice">Alphabetical section suggestions: {invoice.lines.map((line,index)=>`${line.product_name||`Line ${index+1}`} → ${alphabeticalSuggestion(line.product_name)||"administrator assignment required"}`).join(" · ")}</div>
        <button className="button secondary" onClick={()=>setInvoice({...invoice,lines:[...invoice.lines,{product_name:"",hsn:"",batch:"",quantity:1,pack:"",mrp_paise:0,manufacturing_date:null,expiry_date:"2028-06-30",manufacturer:"",confidence:0}]})}>+ Add manual product line</button>
        <details className="ocr-raw"><summary>Show local OCR text for review</summary><pre>{invoice.extracted_text||"No readable OCR text."}</pre></details>
        <div className="post-row"><span>Invoice total: <strong>₹{(invoice.grand_total_paise/100).toLocaleString("en-IN",{minimumFractionDigits:2})}</strong></span><button className="button primary" disabled={!invoice.lines.length||!invoice.expected_cartons||post.isPending} onClick={()=>{setMessage("");post.mutate();}}>{post.isPending?"Saving GRN…":"Save GRN & verify cartons"}</button></div>
      </>}
    </article></div>
  </section>;
}

function Inventory() {
  const query=useQuery({queryKey:["products"],queryFn:async()=> (await api.get<Product[]>("/products")).data});
  const [filter,setFilter]=useState("");
  const products=(query.data||[]).filter(product=>`${product.name} ${product.code} ${product.hsn}`.toLowerCase().includes(filter.trim().toLowerCase()));
  return <section className="content"><PageTitle eyebrow="STOCK CONTROL" title="Product inventory" caption="Product master records served by the configured WMS backend."/>
    <article className="card table-card">{query.isError&&<Notice error="Product inventory could not be loaded from the backend."/>}<div className="table-toolbar"><label className="table-search"><Search size={15}/><input aria-label="Search products" placeholder="Search products, codes, HSN…" value={filter} onChange={event=>setFilter(event.target.value)}/></label><span>{query.isError?"No live data":query.isLoading?"Loading…":`${products.length} products`}</span></div><div className="table-scroll"><table><thead><tr><th>Product</th><th>HSN</th><th>Pack</th><th>Manufacturer</th><th>MRP</th></tr></thead><tbody>{products.map(p=><tr key={p.id}><td><strong>{p.name}</strong><small>{p.code}</small></td><td className="mono">{p.hsn}</td><td>{p.pack}</td><td>{p.manufacturer}</td><td>₹{p.mrp.toFixed(2)}</td></tr>)}</tbody></table></div>{query.isLoading&&<div className="empty">Loading products…</div>}{query.isError&&<div className="empty">No live inventory data is available.</div>}{query.data&&!products.length&&<div className="empty">No products match this search.</div>}</article>
  </section>;
}

function Batches() {
  const query=useQuery({queryKey:["batches"],queryFn:async()=> (await api.get<Batch[]>("/batches")).data});
  const [filter,setFilter]=useState("");
  const [status,setStatus]=useState("ALL");
  const today=new Date();
  today.setHours(0,0,0,0);
  const rows=(query.data||[]).map(batch=>{
    const expiry=new Date(`${batch.expiry_date}T00:00:00`);
    const days=Math.ceil((expiry.getTime()-today.getTime())/86_400_000);
    const expiryStatus=days<0?"EXPIRED":days<=90?"EXPIRING SOON":"IN DATE";
    return {...batch,expiryStatus};
  }).filter(batch=>{
    const matchesText=`${batch.product} ${batch.batch_number} ${batch.location}`.toLowerCase().includes(filter.trim().toLowerCase());
    const matchesStatus=status==="ALL"||batch.quality_status===status||batch.expiryStatus===status;
    return matchesText&&matchesStatus;
  });
  return <section className="content"><PageTitle eyebrow="INVENTORY TRACEABILITY" title="Batches & stock" caption="Live batch balances, locations, quality and expiry dates from the connected API."/>
    <article className="card table-card">{query.isError&&<Notice error="Batch balances could not be loaded from the backend."/>}
      <div className="table-toolbar"><label className="table-search"><Search size={15}/><input aria-label="Search batches" placeholder="Search products, batches, locations…" value={filter} onChange={event=>setFilter(event.target.value)}/></label>
        <select aria-label="Filter batches by status" value={status} onChange={event=>setStatus(event.target.value)}><option value="ALL">All status</option>{["RELEASED","QUARANTINED","BLOCKED","DAMAGED","EXPIRING SOON","EXPIRED"].map(item=><option key={item}>{item}</option>)}</select>
        <span>{query.isError?"No live data":query.isLoading?"Loading…":`${rows.length} batches`}</span>
      </div>
      <div className="table-scroll"><table><thead><tr><th>Product / batch</th><th>Manufactured</th><th>Expiry</th><th>On hand</th><th>Location</th><th>Quality</th><th>Expiry status</th></tr></thead><tbody>{rows.map(batch=><tr key={batch.id}><td><strong>{batch.product}</strong><small className="mono">{batch.batch_number}</small></td><td>{batch.manufacturing_date||"—"}</td><td>{batch.expiry_date}</td><td>{batch.quantity.toLocaleString("en-IN")}</td><td>{batch.location||"—"}</td><td><span className="pill">{batch.quality_status}</span></td><td><span className={batch.expiryStatus==="EXPIRED"?"pill danger":batch.expiryStatus==="EXPIRING SOON"?"pill warning":"pill"}>{batch.expiryStatus}</span></td></tr>)}</tbody></table></div>
      {query.isLoading&&<div className="empty">Loading batch balances…</div>}
      {query.isError&&<div className="empty">No live batch data is available.</div>}
      {query.data&&!rows.length&&<div className="empty">No batches match this filter.</div>}
      {query.data?.length ? <div className="bottom-note"><Activity size={17}/><span>Quantities shown are physical on-hand balances. The current API does not expose reservation or available-to-promise balances.</span></div> : null}
    </article>
  </section>;
}

function Rfid() {
  const client=useQueryClient();
  const products=useQuery({queryKey:["products"],queryFn:async()=> (await api.get<Product[]>("/products")).data});
  const [productId,setProductId]=useState("");
  const [batchId,setBatchId]=useState("");
  const [carton,setCarton]=useState("");
  const [message,setMessage]=useState("");
  const [scanMessage,setScanMessage]=useState("");
  const productBatches=useQuery({queryKey:["batches",productId],queryFn:async()=> (await api.get<Batch[]>("/batches",{params:{product_id:productId}})).data,enabled:Boolean(productId)});
  const tags=useQuery({queryKey:["tags"],queryFn:async()=> (await api.get<RfidTag[]>("/rfid/tags")).data});
  const create=useMutation({mutationFn:async()=>api.post("/rfid/tags",{product_id:Number(productId),batch_id:Number(batchId),carton_code:carton}),onSuccess:async()=>{setMessage("Tag created. RFID reader integration is simulated.");await client.invalidateQueries({queryKey:["tags"]});},onError:e=>setMessage(errorMessage(e))});
  const simulateScan=async(epc:string)=>{
    try {
      const {data}=await api.post<{result:string;product?:string;batch?:string;location?:string}>("/rfid/scans/simulate",{epc});
      setScanMessage(data.result==="TAG_FOUND"?`SIMULATION · ${data.product} · batch ${data.batch} · ${data.location}`:"SIMULATION · Unknown EPC");
    } catch(e) { setScanMessage(errorMessage(e)); }
  };
  const printQr=async(tag:RfidTag)=>{
    try{
      const {data}=await api.get<Blob>(`/rfid/tags/${tag.id}/qr`,{responseType:"blob"});
      const imageUrl=await new Promise<string>((resolve,reject)=>{
        const reader=new FileReader();
        reader.onload=()=>typeof reader.result==="string"?resolve(reader.result):reject(new Error("QR image could not be read."));
        reader.onerror=()=>reject(new Error("QR image could not be read."));
        reader.readAsDataURL(data);
      });
      const frame=document.createElement("iframe");
      frame.title="Carton QR label print preview";
      frame.className="print-frame";
      document.body.appendChild(frame);
      const doc=frame.contentDocument;
      if(!doc)throw new Error("The print preview could not be opened.");
      doc.open();
      doc.write("<!doctype html><html><head><title>Carton QR label</title><style>body{font:14px Arial;text-align:center;padding:24px;color:#111}img{width:220px;height:220px}.epc{font:12px monospace;margin:10px}</style></head><body><main><h2></h2><p></p><img alt='Carton QR'><div class='epc'></div></main></body></html>");
      doc.close();
      doc.querySelector("h2")!.textContent=tag.product;
      doc.querySelector("p")!.textContent=`Batch ${tag.batch} · ${tag.carton_code}`;
      const image=doc.querySelector("img") as HTMLImageElement;
      doc.querySelector(".epc")!.textContent=tag.epc;
      const removeFrame=()=>frame.remove();
      frame.contentWindow?.addEventListener("afterprint",removeFrame,{once:true});
      window.setTimeout(()=>{if(frame.isConnected)removeFrame();},60_000);
      image.onload=()=>window.setTimeout(()=>{frame.contentWindow?.focus();frame.contentWindow?.print();},100);
      image.onerror=()=>{removeFrame();setScanMessage("QR image could not be loaded for printing.");};
      image.src=imageUrl;
    }catch(e){setScanMessage(errorMessage(e));}
  };
  return <section className="content"><PageTitle eyebrow="CARTON TRACEABILITY" title="RFID & QR tag station" caption="EPC generation, QR label print and simulated scan flow. No physical reader is claimed."/>
    <div className="workflow-grid rfid-grid"><article className="card pad"><div className="card-heading"><div><div className="eyebrow">ENCODE CARTON</div><h2>Create a traceable tag</h2></div><Radio size={18} className="teal"/></div>
      {products.isError&&<Notice error="Product records could not be loaded from the backend."/>}
      <label className="block-label">Product<select value={productId} onChange={e=>{setProductId(e.target.value);setBatchId("");}}><option value="">Select product</option>{products.data?.map(p=><option key={p.id} value={p.id}>{p.name}</option>)}</select></label>
      <label className="block-label">Batch<select value={batchId} onChange={e=>setBatchId(e.target.value)}><option value="">Select batch</option>{productBatches.data?.map(batch=><option key={batch.id} value={batch.id}>{batch.batch_number} · {batch.quantity} units · exp {batch.expiry_date}</option>)}</select></label>
      <label className="block-label">Carton reference<input value={carton} onChange={e=>setCarton(e.target.value)} placeholder="e.g. CARTON-0001"/></label>
      <button className="button primary wide" disabled={!productId||!batchId||create.isPending} onClick={()=>create.mutate()}>{create.isPending?"Encoding…":"Generate EPC & QR"}</button>
      <div className="sim-badge"><Activity size={15}/> RFID reader: SIMULATION MODE</div>{message&&<div className="notice">{message}</div>}
    </article><article className="card pad"><div className="card-heading"><div><div className="eyebrow">TAG REGISTER</div><h2>Generated carton labels</h2></div></div>
      {scanMessage&&<div className="notice">{scanMessage}</div>}
      {tags.isError&&<Notice error="Unable to load tag records from the backend."/>}
      {tags.data?.length?tags.data.map(tag=><div className="tag-entry" key={tag.id}><div className="tag-qr"><TagQrImage tag={tag}/></div><div className="tag-meta"><strong>{tag.product}</strong><span className="mono">{tag.epc}</span><small>Batch {tag.batch} · {tag.carton_code||"Carton not named"}</small><small className="simulation">SIMULATION · {tag.status}</small></div><button className="button light" onClick={()=>void simulateScan(tag.epc)}><Radio size={14}/> Scan</button><button className="button light" onClick={()=>void printQr(tag)}><Printer size={14}/> Print</button></div>):<div className="empty">{tags.isLoading?"Loading tag records…":"No tags available from the connected backend."}</div>}
    </article></div>
  </section>;
}

function TagQrImage({tag}:{tag:RfidTag}) {
  const query=useQuery({queryKey:["tag-qr",tag.id],queryFn:async()=> (await api.get<Blob>(`/rfid/tags/${tag.id}/qr`,{responseType:"blob"})).data});
  const [imageUrl,setImageUrl]=useState("");
  useEffect(()=>{
    if(!query.data)return;
    const url=URL.createObjectURL(query.data);
    setImageUrl(url);
    return ()=>URL.revokeObjectURL(url);
  },[query.data]);
  return imageUrl?<img src={imageUrl} alt={`QR ${tag.epc}`}/>:<span className="qr-unavailable">{query.isError?"QR unavailable":"Loading…"}</span>;
}

function Grn() {
  const navigate=useNavigate();
  const query=useQuery({queryKey:["grn"],queryFn:async()=> (await api.get<{id:number;invoice_number:string;invoice_date:string;party_name:string;total:number;status:string;expected_cartons:number;verified_cartons:number}[]>("/grn")).data});
  return <section className="content"><PageTitle eyebrow="INWARD DOCUMENTS" title="Goods receipt notes" caption="Review staged carton checks and completed stock receipts." action={<button className="button primary" onClick={()=>navigate("/inward")}><Upload size={15}/> New GRN</button>}/><article className="card table-card">{query.isError&&<Notice error="GRN history could not be loaded from the backend."/>}<div className="table-scroll"><table><thead><tr><th>GRN</th><th>Invoice</th><th>Supplier</th><th>Date</th><th>Total</th><th>Cartons</th><th>Status</th><th></th></tr></thead><tbody>{query.data?.map(d=><tr key={d.id}><td>GRN-{String(d.id).padStart(5,"0")}</td><td className="mono">{d.invoice_number}</td><td>{d.party_name}</td><td>{d.invoice_date}</td><td>₹{d.total.toFixed(2)}</td><td>{d.expected_cartons?`${d.verified_cartons}/${d.expected_cartons}`:"—"}</td><td><span className={d.status==="RECEIVING"?"pill warning":"pill"}>{d.status}</span></td><td>{d.status==="RECEIVING"&&<button className="button light" onClick={()=>navigate(`/inward?grn=${d.id}`)}>Verify cartons</button>}</td></tr>)}</tbody></table></div>{query.isLoading&&<div className="empty">Loading GRN history…</div>}{!query.data?.length&&!query.isLoading&&!query.isError&&<div className="empty">No GRNs recorded.</div>}</article></section>;
}

function Ledger() {
  const query=useQuery({queryKey:["ledger"],queryFn:async()=> (await api.get<{transaction_id:string;product:string;batch:string;quantity:number;movement_type:string;reference:string;created_at:string}[]>("/stock-movements")).data});
  return <section className="content"><PageTitle eyebrow="AUDITABLE INVENTORY" title="Stock movement ledger" caption="Append-only receipt and dispatch movements."/><article className="card table-card">{query.isError&&<Notice error="Stock movements could not be loaded from the backend."/>}<div className="table-scroll"><table><thead><tr><th>Transaction</th><th>Product</th><th>Batch</th><th>Movement</th><th>Qty</th><th>Reference</th><th>Timestamp</th></tr></thead><tbody>{query.data?.map(m=><tr key={m.transaction_id}><td className="mono">{m.transaction_id}</td><td>{m.product}</td><td className="mono">{m.batch}</td><td><span className="pill">{m.movement_type}</span></td><td>{m.quantity>0?"+":""}{m.quantity}</td><td>{m.reference}</td><td>{new Date(m.created_at).toLocaleString()}</td></tr>)}</tbody></table></div>{query.isLoading&&<div className="empty">Loading stock movements…</div>}{!query.data?.length&&!query.isLoading&&!query.isError&&<div className="empty">No stock movements recorded.</div>}</article></section>;
}

function Outbound() {
  const client=useQueryClient();
  const products=useQuery({queryKey:["products"],queryFn:async()=> (await api.get<Product[]>("/products")).data});
  const customers=useQuery({queryKey:["customers"],queryFn:async()=> (await api.get<Contact[]>("/customers")).data});
  const orders=useQuery({queryKey:["sales-orders"],queryFn:async()=> (await api.get<SalesOrder[]>("/sales/orders")).data});
  const [orderNumber,setOrderNumber]=useState(()=>`SO-${Date.now()}`);
  const [customer,setCustomer]=useState("");
  const [allocationStrategy,setAllocationStrategy]=useState<"FEFO"|"FIFO">("FEFO");
  const [lines,setLines]=useState<{product_id:string;quantity:number}[]>([{product_id:"",quantity:1}]);
  const [message,setMessage]=useState("");
  const create=useMutation({mutationFn:async()=>api.post("/sales/orders",{
    order_number:orderNumber,
    customer_name:customer,
    allocation_strategy:allocationStrategy,
    lines:lines.map(line=>({product_id:Number(line.product_id),quantity:line.quantity})),
  }),onSuccess:async()=>{setMessage(`Sales order reserved using ${allocationStrategy} batch allocation.`);setOrderNumber(`SO-${Date.now()}`);setCustomer("");setLines([{product_id:"",quantity:1}]);await client.invalidateQueries();},onError:e=>setMessage(errorMessage(e))});
  const dispatch=useMutation({mutationFn:async(orderId:number)=>api.post(`/sales/orders/${orderId}/dispatch`),onSuccess:async()=>{setMessage("Dispatch completed. Batch stock and the ledger were updated.");await client.invalidateQueries();},onError:e=>setMessage(errorMessage(e))});
  return <section className="content"><PageTitle eyebrow="OUTBOUND · FEFO / FIFO" title="Sales orders & dispatch" caption="Choose server-side FEFO or FIFO allocation; dispatch deducts the reserved batches and writes ledger movements."/>
    <div className="notice">Picking, checking, and packing workflows are not exposed by the current backend. This screen supports only the implemented order reservation and dispatch actions.</div>
    <div className="workflow-grid"><article className="card pad"><div className="section-title"><span className="step">01</span><div><h2>Create sales order</h2><p>Stock is reserved immediately; dispatch deducts it from on-hand inventory.</p></div></div>
      {products.isError&&<Notice error="Products could not be loaded from the backend."/>}
      <label className="block-label">Order number<input value={orderNumber} onChange={e=>setOrderNumber(e.target.value)}/></label>
      <label className="block-label">Customer<input list="sales-customer-options" value={customer} onChange={e=>setCustomer(e.target.value)} placeholder="Select or enter a customer name"/><datalist id="sales-customer-options">{customers.data?.filter(item=>item.active).map(item=><option key={item.id} value={item.name}/>)}</datalist></label>
      {customers.isError&&<Notice error="Customer master could not be loaded; you may enter the customer name manually."/>}
      <label className="block-label">Batch allocation strategy<select value={allocationStrategy} onChange={e=>setAllocationStrategy(e.target.value as "FEFO"|"FIFO")}><option value="FEFO">FEFO · earliest expiry first (recommended)</option><option value="FIFO">FIFO · earliest receipt first</option></select></label>
      {lines.map((line,index)=><div className="field-grid" key={index}><label className="span">Product<select value={line.product_id} onChange={e=>setLines(lines.map((item,i)=>i===index?{...item,product_id:e.target.value}:item))}><option value="">Select product</option>{products.data?.map(p=><option key={p.id} value={p.id}>{p.name}</option>)}</select></label><label>Quantity<input type="number" min="1" value={line.quantity} onChange={e=>setLines(lines.map((item,i)=>i===index?{...item,quantity:Number(e.target.value)}:item))}/></label>{lines.length>1&&<button className="button light" onClick={()=>setLines(lines.filter((_,i)=>i!==index))}>Remove line</button>}</div>)}
      <button className="button secondary" onClick={()=>setLines([...lines,{product_id:"",quantity:1}])}><Plus size={15}/> Add product line</button>
      <button className="button primary wide" disabled={!customer.trim()||!orderNumber.trim()||lines.some(line=>!line.product_id||line.quantity<1)||create.isPending} onClick={()=>create.mutate()}>{create.isPending?"Reserving…":"Create & reserve stock"}</button>
      {message&&<div className={message.startsWith("Unable")||message.startsWith("Request")||message.startsWith("Insufficient")?"notice error":"notice"}>{message}</div>}
    </article>
    <article className="card pad"><div className="section-title"><span className="step">02</span><div><h2>Order register</h2><p>Saved allocation strategy, batch reservations and dispatch status</p></div></div>
      {orders.isError&&<Notice error="Sales orders could not be loaded from the backend."/>}
      {orders.data?.length?orders.data.map(order=><div className="tag-entry" key={order.id}><div className="tag-meta"><strong>{order.order_number} · {order.customer_name}</strong><small><span className="pill">{order.status}</span> <span className="pill">{order.allocation_strategy}</span></small>{order.lines.map((line,index)=><div key={`${line.product_id}-${index}`}><small>{line.product} · required {line.quantity}</small>{line.allocations.map((allocation,i)=><small key={`${allocation.batch}-${i}`}>{order.allocation_strategy} · batch {allocation.batch} · exp {allocation.expiry_date} · pick {allocation.quantity} units{allocation.location?` · Section ${allocation.location.section||"—"} · ${allocation.location.code}`:" · location unavailable"}</small>)}</div>)}</div>{order.status==="RESERVED"&&<button className="button light" disabled={dispatch.isPending} onClick={()=>{if(window.confirm(`Dispatch order ${order.order_number}? This deducts reserved stock.`))dispatch.mutate(order.id);}}><Truck size={14}/> Dispatch</button>}</div>):<div className="empty">{orders.isLoading?"Loading orders…":orders.isError?"No live order data available.":"No sales orders yet."}</div>}
    </article></div>
  </section>;
}

type MasterTab = "warehouses" | "products" | "suppliers" | "customers";

function MasterData() {
  const [tab,setTab]=useState<MasterTab>("warehouses");
  const client=useQueryClient();
  const warehouses=useQuery({queryKey:["warehouses"],queryFn:async()=> (await api.get<WarehouseRecord[]>("/warehouses")).data});
  const products=useQuery({queryKey:["products"],queryFn:async()=> (await api.get<Product[]>("/products")).data});
  const contacts=useQuery({queryKey:[tab],queryFn:async()=> (await api.get<Contact[]>(`/${tab}`)).data,enabled:tab==="suppliers"||tab==="customers"});
  const [warehouseForm,setWarehouseForm]=useState({code:"",name:"",address:""});
  const [warehouseMessage,setWarehouseMessage]=useState("");
  const [selectedWarehouse,setSelectedWarehouse]=useState("");
  const locations=useQuery({queryKey:["locations",selectedWarehouse],queryFn:async()=> (await api.get<WarehouseLocation[]>(`/warehouses/${selectedWarehouse}/locations`)).data,enabled:Boolean(selectedWarehouse)});
  const [locationForm,setLocationForm]=useState({code:"",name:"",level:"FLOOR",parent_id:"",storage_letter:""});
  const [productForm,setProductForm]=useState({code:"",name:"",hsn:"",pack:"",manufacturer:"",category:"",subcategory:"",unit:"unit",purchase_price_paise:0,selling_price_paise:0,tax_rate_bps:0,minimum_stock:0,reorder_level:0,mrp_paise:0,storage_section:""});
  const [editingProduct,setEditingProduct]=useState<number|null>(null);
  const [productMessage,setProductMessage]=useState("");
  const [contactForm,setContactForm]=useState({code:"",name:"",gstin:"",phone:"",email:"",address:""});
  const [editingContact,setEditingContact]=useState<number|null>(null);
  const [contactMessage,setContactMessage]=useState("");

  useEffect(()=>{if(!selectedWarehouse&&warehouses.data?.length)setSelectedWarehouse(String(warehouses.data[0].id));},[selectedWarehouse,warehouses.data]);

  const createWarehouse=useMutation({mutationFn:async()=>api.post("/warehouses",warehouseForm),onSuccess:async()=>{setWarehouseForm({code:"",name:"",address:""});setWarehouseMessage("Warehouse created.");await client.invalidateQueries({queryKey:["warehouses"]});},onError:e=>setWarehouseMessage(errorMessage(e))});
  const createLocation=useMutation({mutationFn:async()=>api.post(`/warehouses/${selectedWarehouse}/locations`,{...locationForm,parent_id:locationForm.parent_id?Number(locationForm.parent_id):null,storage_letter:locationForm.storage_letter||null}),onSuccess:async()=>{setLocationForm({...locationForm,code:"",name:"",parent_id:""});setWarehouseMessage("Storage location created.");await client.invalidateQueries({queryKey:["locations",selectedWarehouse]});await client.invalidateQueries({queryKey:["all-storage-locations"]});await client.invalidateQueries({queryKey:["storage-overview"]});},onError:e=>setWarehouseMessage(errorMessage(e))});
  const archiveWarehouse=useMutation({mutationFn:async(id:number)=>api.patch(`/warehouses/${id}`,{active:false}),onSuccess:async()=>client.invalidateQueries({queryKey:["warehouses"]}),onError:e=>setWarehouseMessage(errorMessage(e))});
  const saveProduct=useMutation({mutationFn:async()=>{const payload={...productForm,storage_section:productForm.storage_section||null};return editingProduct?api.patch(`/products/${editingProduct}`,payload):api.post("/products",payload);},onSuccess:async()=>{setProductForm({code:"",name:"",hsn:"",pack:"",manufacturer:"",category:"",subcategory:"",unit:"unit",purchase_price_paise:0,selling_price_paise:0,tax_rate_bps:0,minimum_stock:0,reorder_level:0,mrp_paise:0,storage_section:""});setEditingProduct(null);setProductMessage("Product saved.");await client.invalidateQueries({queryKey:["products"]});await client.invalidateQueries({queryKey:["storage-overview"]});},onError:e=>setProductMessage(errorMessage(e))});
  const archiveProduct=useMutation({mutationFn:async(id:number)=>api.delete(`/products/${id}`),onSuccess:async()=>client.invalidateQueries({queryKey:["products"]}),onError:e=>setProductMessage(errorMessage(e))});
  const saveContact=useMutation({mutationFn:async()=>editingContact?api.patch(`/${tab}/${editingContact}`,contactForm):api.post(`/${tab}`,contactForm),onSuccess:async()=>{setContactForm({code:"",name:"",gstin:"",phone:"",email:"",address:""});setEditingContact(null);setContactMessage("Contact saved.");await client.invalidateQueries({queryKey:[tab]});},onError:e=>setContactMessage(errorMessage(e))});
  const archiveContact=useMutation({mutationFn:async(id:number)=>api.patch(`/${tab}/${id}`,{active:false}),onSuccess:async()=>client.invalidateQueries({queryKey:[tab]}),onError:e=>setContactMessage(errorMessage(e))});

  const productField=(key:keyof typeof productForm,label:string,type="text")=><label key={key} className="block-label">{label}<input type={type} min={type==="number"?0:undefined} value={productForm[key]} onChange={event=>setProductForm({...productForm,[key]:type==="number"?Number(event.target.value):event.target.value})} required={key==="code"||key==="name"}/></label>;
  const contactField=(key:keyof typeof contactForm,label:string)=><label key={key} className="block-label">{label}<input value={contactForm[key]} onChange={event=>setContactForm({...contactForm,[key]:event.target.value})} required={key==="code"||key==="name"}/></label>;
  const tabs:MasterTab[]=["warehouses","products","suppliers","customers"];

  return <section className="content"><PageTitle eyebrow="CONFIGURATION" title="Master data" caption="Configure warehouses, pharmaceutical products, suppliers and customers using the secured API."/>
    <div className="master-tabs">{tabs.map(item=><button key={item} className={tab===item?"button primary":"button secondary"} onClick={()=>setTab(item)}>{item[0].toUpperCase()+item.slice(1)}</button>)}</div>
    {warehouses.isError&&<Notice error="Warehouse records could not be loaded from the backend."/>}
    {products.isError&&<Notice error="Product records could not be loaded from the backend."/>}
    {contacts.isError&&<Notice error="Contact records could not be loaded from the backend."/>}
    {locations.isError&&<Notice error="Storage locations could not be loaded from the backend."/>}
    {tab==="warehouses"&&<div className="workflow-grid master-grid">
      <article className="card pad"><div className="section-title"><span className="step">01</span><div><h2>Warehouse register</h2><p>Create or safely deactivate a warehouse</p></div></div>
        <form onSubmit={event=>{event.preventDefault();createWarehouse.mutate();}}>
          <label className="block-label">Warehouse code<input value={warehouseForm.code} onChange={event=>setWarehouseForm({...warehouseForm,code:event.target.value})} required/></label>
          <label className="block-label">Name<input value={warehouseForm.name} onChange={event=>setWarehouseForm({...warehouseForm,name:event.target.value})} required/></label>
          <label className="block-label">Address<input value={warehouseForm.address} onChange={event=>setWarehouseForm({...warehouseForm,address:event.target.value})}/></label>
          <button className="button primary wide" disabled={createWarehouse.isPending}>{createWarehouse.isPending?"Saving…":"Create warehouse"}</button>
        </form>
        {warehouseMessage&&<div className={warehouseMessage.startsWith("Request")||warehouseMessage.startsWith("Could")||warehouseMessage.startsWith("Insufficient")?"notice error":"notice"}>{warehouseMessage}</div>}
        <div className="master-list">{warehouses.data?.map(item=><div className="master-row" key={item.id}><button className="master-select" onClick={()=>setSelectedWarehouse(String(item.id))}><strong>{item.name}</strong><small>{item.code} · {item.address||"No address"}</small></button>{item.active?<button className="button light" onClick={()=>{if(window.confirm(`Deactivate warehouse ${item.name}?`))archiveWarehouse.mutate(item.id);}}>Deactivate</button>:<span className="pill">INACTIVE</span>}</div>)}</div>
      </article>
      <article className="card pad"><div className="section-title"><span className="step">02</span><div><h2>Storage hierarchy</h2><p>Warehouse → floor → zone → rack → shelf → bin → location</p></div></div>
        <label className="block-label">Warehouse<select value={selectedWarehouse} onChange={event=>setSelectedWarehouse(event.target.value)}><option value="">Select warehouse</option>{warehouses.data?.map(item=><option key={item.id} value={item.id}>{item.name}</option>)}</select></label>
        <form onSubmit={event=>{event.preventDefault();createLocation.mutate();}}>
          <div className="field-grid"><label>Level<select value={locationForm.level} onChange={event=>setLocationForm({...locationForm,level:event.target.value,parent_id:"",storage_letter:""})}>{["FLOOR","ZONE","SECTION","RACK","SHELF","BIN","LOCATION","MIXED"].map(level=><option key={level}>{level}</option>)}</select></label>
            {locationForm.level!=="FLOOR"&&<label>Parent<select value={locationForm.parent_id} onChange={event=>setLocationForm({...locationForm,parent_id:event.target.value})} required><option value="">Select parent</option>{locations.data?.filter(item=>{
              const allowed:Record<string,string[]>={ZONE:["FLOOR"],SECTION:["FLOOR"],RACK:["ZONE","SECTION"],SHELF:["RACK"],BIN:["SHELF"],LOCATION:["BIN"],MIXED:["FLOOR"]};
              return allowed[locationForm.level]?.includes(item.level);
            }).map(item=><option key={item.id} value={item.id}>{item.code} · {item.name}</option>)}</select></label>}
          </div>
          {locationForm.level==="SECTION"&&<label className="block-label">Alphabetical section<select value={locationForm.storage_letter} onChange={event=>setLocationForm({...locationForm,storage_letter:event.target.value})} required><option value="">Select A–Z</option>{"ABCDEFGHIJKLMNOPQRSTUVWXYZ".split("").map(letter=><option key={letter}>{letter}</option>)}</select></label>}
          <label className="block-label">Code<input value={locationForm.code} onChange={event=>setLocationForm({...locationForm,code:event.target.value})} required/></label>
          <label className="block-label">Name<input value={locationForm.name} onChange={event=>setLocationForm({...locationForm,name:event.target.value})} required/></label>
          <button className="button primary wide" disabled={!selectedWarehouse||createLocation.isPending}>{createLocation.isPending?"Saving…":"Add storage location"}</button>
        </form>
        <div className="master-list">{locations.data?.map(item=><div className="master-row" key={item.id}><span><strong>{item.level} · {item.name}</strong><small>{item.code} · parent {item.parent_id??"—"}</small></span></div>)}</div>
      </article>
    </div>}
    {tab==="products"&&<div className="workflow-grid master-grid">
      <article className="card pad"><div className="section-title"><span className="step">01</span><div><h2>{editingProduct?"Edit product":"Product master"}</h2><p>Prices use paise; tax uses basis points.</p></div></div>
        <form onSubmit={event=>{event.preventDefault();saveProduct.mutate();}}>
          <div className="field-grid">{productField("code","Product code")}{productField("name","Product name")}{productField("hsn","HSN")}{productField("category","Category")}{productField("subcategory","Subcategory")}{productField("manufacturer","Manufacturer")}{productField("pack","Packaging")}{productField("unit","Stock unit")}<label className="block-label">Manual storage section override<select value={productForm.storage_section} onChange={event=>setProductForm({...productForm,storage_section:event.target.value})}><option value="">Automatic from product name</option>{"ABCDEFGHIJKLMNOPQRSTUVWXYZ".split("").map(letter=><option key={letter}>{letter}</option>)}</select></label>{productField("purchase_price_paise","Purchase price (paise)","number")}{productField("selling_price_paise","Selling price (paise)","number")}{productField("mrp_paise","MRP (paise)","number")}{productField("tax_rate_bps","Tax (basis points)","number")}{productField("minimum_stock","Minimum stock","number")}{productField("reorder_level","Reorder level","number")}</div>
          <div className="form-actions"><button className="button primary" disabled={saveProduct.isPending}>{saveProduct.isPending?"Saving…":editingProduct?"Save changes":"Create product"}</button>{editingProduct&&<button type="button" className="button secondary" onClick={()=>setEditingProduct(null)}>Cancel edit</button>}</div>
        </form>
        {productMessage&&<div className="notice">{productMessage}</div>}
      </article>
      <article className="card table-card"><div className="table-scroll"><table><thead><tr><th>Product</th><th>Category</th><th>Pack / unit</th><th>Storage section</th><th>Tax bps</th><th>Status</th><th>Actions</th></tr></thead><tbody>{products.data?.map(item=><tr key={item.id}><td><strong>{item.name}</strong><small>{item.code} · HSN {item.hsn}</small></td><td>{item.category||"—"}</td><td>{item.pack||"—"} / {item.unit}</td><td>{item.suggested_section||"Manual assignment required"}{item.storage_section?` · override ${item.storage_section}`:""}</td><td>{item.tax_rate_bps}</td><td>{item.active?"ACTIVE":"INACTIVE"}</td><td><button className="button light" onClick={()=>{setEditingProduct(item.id);setProductForm({code:item.code,name:item.name,hsn:item.hsn,pack:item.pack,manufacturer:item.manufacturer,category:item.category,subcategory:item.subcategory,unit:item.unit,purchase_price_paise:item.purchase_price_paise,selling_price_paise:item.selling_price_paise,tax_rate_bps:item.tax_rate_bps,minimum_stock:item.minimum_stock,reorder_level:item.reorder_level,mrp_paise:item.mrp_paise,storage_section:item.storage_section||""});}}>Edit</button>{item.active&&<button className="button light" onClick={()=>{if(window.confirm(`Deactivate ${item.name}?`))archiveProduct.mutate(item.id);}}>Deactivate</button>}</td></tr>)}</tbody></table></div></article>
    </div>}
    {(tab==="suppliers"||tab==="customers")&&<div className="workflow-grid master-grid">
      <article className="card pad"><div className="section-title"><span className="step">01</span><div><h2>{editingContact?"Edit contact":tab==="suppliers"?"Supplier register":"Customer register"}</h2><p>Maintain verified business contact details</p></div></div>
        <form onSubmit={event=>{event.preventDefault();saveContact.mutate();}}><div className="field-grid">{contactField("code","Code")}{contactField("name","Name")}{contactField("gstin","GSTIN")}{contactField("phone","Phone")}{contactField("email","Email")}{contactField("address","Address")}</div>
          <div className="form-actions"><button className="button primary" disabled={saveContact.isPending}>{saveContact.isPending?"Saving…":editingContact?"Save changes":"Create contact"}</button>{editingContact&&<button type="button" className="button secondary" onClick={()=>setEditingContact(null)}>Cancel edit</button>}</div>
        </form>{contactMessage&&<div className="notice">{contactMessage}</div>}
      </article>
      <article className="card table-card"><div className="table-scroll"><table><thead><tr><th>Code</th><th>Name</th><th>GSTIN</th><th>Phone</th><th>Status</th><th>Actions</th></tr></thead><tbody>{contacts.data?.map(item=><tr key={item.id}><td className="mono">{item.code}</td><td>{item.name}<small>{item.email}</small></td><td>{item.gstin||"—"}</td><td>{item.phone||"—"}</td><td>{item.active?"ACTIVE":"INACTIVE"}</td><td><button className="button light" onClick={()=>{setEditingContact(item.id);setContactForm({code:item.code,name:item.name,gstin:item.gstin,phone:item.phone,email:item.email,address:item.address});}}>Edit</button>{item.active&&<button className="button light" onClick={()=>{if(window.confirm(`Deactivate ${item.name}?`))archiveContact.mutate(item.id);}}>Deactivate</button>}</td></tr>)}</tbody></table></div>{contacts.isLoading&&<div className="empty">Loading…</div>}</article>
    </div>}
  </section>;
}

type StorageSectionSummary = {
  letter:string;products:number;cartons:number;available_stock:number;occupied_locations:number;
  empty_locations:number;low_stock_alerts:number;near_expiry_items:number;pending_putaway:number;locations:number;
};
type PutawayTaskRow = {
  id:number;document_id:number;batch_id:number;product:string;product_code:string;batch:string;
  expiry_date:string;quantity:number;suggested_section:string|null;
  suggested_location:WarehouseLocation|null;destination_location:WarehouseLocation|null;status:string;
};
type StorageCartonRow = {
  id:number;carton_code:string;grn_id:number;invoice_number:string;status:string;mixed:boolean;
  location:WarehouseLocation|null;items:{product:string;product_code:string;batch:string;expiry_date:string;quantity:number;section:string|null}[];
};
type StorageSearchResult = {
  type:string;product?:string;product_code?:string;batch?:string;expiry_date?:string;quantity?:number;
  section?:string|null;carton_code?:string;code?:string;name?:string;path?:string[];locations?:WarehouseLocation[];
};

function Storage() {
  const client=useQueryClient();
  const [selectedLetter,setSelectedLetter]=useState<string|null>(null);
  const [searchText,setSearchText]=useState("");
  const [manualLocation,setManualLocation]=useState<Record<number,string>>({});
  const [scannedCode,setScannedCode]=useState<Record<number,string>>({});
  const [overrideReason,setOverrideReason]=useState<Record<number,string>>({});
  const [cartonDestination,setCartonDestination]=useState<Record<number,string>>({});
  const [cartonOverride,setCartonOverride]=useState<Record<number,string>>({});
  const [message,setMessage]=useState("");
  const overview=useQuery({queryKey:["storage-overview"],queryFn:async()=> (await api.get<StorageSectionSummary[]>("/storage/overview")).data});
  const tasks=useQuery({queryKey:["putaway"],queryFn:async()=> (await api.get<PutawayTaskRow[]>("/storage/putaway")).data});
  const products=useQuery({queryKey:["products"],queryFn:async()=> (await api.get<Product[]>("/products")).data});
  const cartons=useQuery({queryKey:["storage-cartons"],queryFn:async()=> (await api.get<StorageCartonRow[]>("/storage/cartons")).data});
  const locations=useQuery({queryKey:["all-storage-locations"],queryFn:async()=> (await api.get<WarehouseLocation[]>("/storage/locations")).data});
  const search=useQuery({
    queryKey:["storage-search",searchText],
    enabled:searchText.trim().length>0,
    queryFn:async()=> (await api.get<StorageSearchResult[]>("/storage/search",{params:{q:searchText.trim()}})).data,
  });
  const movements=useQuery({queryKey:["location-movements"],queryFn:async()=> (await api.get<Array<{
    id:number;product:string;batch:string;quantity:number;movement_type:string;reason:string;
    from_location:WarehouseLocation|null;to_location:WarehouseLocation|null;created_at:string;
  }>>("/storage/movements")).data});
  const confirm=useMutation({
    mutationFn:async(task:PutawayTaskRow)=>{
      const locationId=manualLocation[task.id];
      const scanned=scannedCode[task.id]?.trim();
      if(!locationId&&!scanned)throw new Error("Select or scan the destination location.");
      return api.post(`/storage/putaway/${task.id}/confirm`,{
        ...(scanned?{scanned_code:scanned}:{location_id:Number(locationId)}),
        override_reason:overrideReason[task.id]||"",
      });
    },
    onSuccess:async()=>{setMessage("Putaway confirmed; the location balance and movement history were updated.");await client.invalidateQueries();},
    onError:error=>setMessage(errorMessage(error)),
  });
  const assignCarton=useMutation({
    mutationFn:async(carton:StorageCartonRow)=>{
      const locationId=cartonDestination[carton.id]||String(carton.location?.id||"");
      if(!locationId)throw new Error("Select the carton destination location.");
      return api.post(`/storage/cartons/${carton.id}/location`,{
        location_id:Number(locationId),
        override_reason:cartonOverride[carton.id]||"",
      });
    },
    onSuccess:async()=>{setMessage("Carton location saved and its location history recorded.");await client.invalidateQueries({queryKey:["storage-cartons"]});await client.invalidateQueries({queryKey:["storage-overview"]});},
    onError:error=>setMessage(errorMessage(error)),
  });
  const sections=overview.data||[];
  const selectedSummary=sections.find(item=>item.letter===selectedLetter);
  const filteredProducts=(products.data||[]).filter(item=>!selectedLetter||item.suggested_section===selectedLetter);
  const filteredLocations=(locations.data||[]).filter(item=>!selectedLetter||item.storage_letter===selectedLetter);
  const leafLocations=(locations.data||[]).filter(item=>["BIN","LOCATION","MIXED"].includes(item.level)&&item.active);
  const destinationFor=(task:PutawayTaskRow)=>{
    const scanned=scannedCode[task.id]?.trim();
    return (scanned?locations.data?.find(item=>item.code===scanned):undefined)
      ||locations.data?.find(item=>item.id===Number(manualLocation[task.id]))
      ||task.suggested_location;
  };
  const needsOverride=(task:PutawayTaskRow)=>{
    const target=destinationFor(task);
    return Boolean(target&&task.suggested_section&&target.storage_letter!==task.suggested_section);
  };
  return <section className="content">
    <PageTitle eyebrow="ALPHABETICAL WAREHOUSE" title="A–Z storage & putaway" caption="Medicine-name sections follow the existing warehouse method; exact bins and stock moves remain operator-confirmed."/>
    {(overview.isError||tasks.isError||locations.isError||cartons.isError)&&<Notice error="Storage data could not be loaded from the backend. Check your permissions and connection."/>}
    <article className="card pad storage-search-card">
      <label className="table-search storage-search"><Search size={16}/><input aria-label="Search warehouse locations" placeholder="Search medicine, product code, batch, carton, rack, shelf or bin" value={searchText} onChange={event=>setSearchText(event.target.value)}/></label>
      {searchText.trim()&&<div className="storage-search-results">
        {search.isError&&<Notice error="Warehouse search failed."/>}
        {search.data?.map((row,index)=><div className="storage-search-row" key={`${row.type}-${row.product_code||row.carton_code||row.code||index}`}>
          <strong>{row.product||row.carton_code||row.name||row.code}</strong><span>{row.type}{row.product_code?` · ${row.product_code}`:""}{row.batch?` · Batch ${row.batch}`:""}{row.section?` · Section ${row.section}`:""}</span>
          {row.locations?.map((location,i)=><small key={`${location.id}-${i}`}>{location.warehouse} · {location.path?.join(" / ")||location.name} · {location.code}</small>)}
          {row.path&&<small>{row.path.join(" / ")}</small>}
          {row.expiry_date&&<small>Expiry {row.expiry_date} · {row.quantity?.toLocaleString("en-IN")} units</small>}
        </div>)}
        {search.data&&!search.data.length&&<div className="empty">No matching products, batches, cartons or locations.</div>}
      </div>}
    </article>
    <div className="az-grid">{sections.map(item=><button type="button" className={`card az-card${selectedLetter===item.letter?" selected":""}`} key={item.letter} onClick={()=>setSelectedLetter(selectedLetter===item.letter?null:item.letter)}>
      <strong>{item.letter}</strong><span>{item.products} products · {item.cartons} cartons</span><small>{item.available_stock.toLocaleString("en-IN")} units · {item.occupied_locations}/{item.locations} locations occupied</small>
      {(item.low_stock_alerts>0||item.near_expiry_items>0||item.pending_putaway>0)&&<small className="az-alerts">{item.low_stock_alerts} low stock · {item.near_expiry_items} near expiry · {item.pending_putaway} putaway</small>}
    </button>)}</div>
    {selectedSummary&&<article className="card pad storage-detail">
      <div className="card-heading"><div><div className="eyebrow">SECTION {selectedSummary.letter}</div><h2>Products and physical locations</h2></div><button className="button light" onClick={()=>setSelectedLetter(null)}>Close section</button></div>
      <div className="storage-detail-grid"><div><h3>Medicine master</h3>{filteredProducts.length?filteredProducts.map(product=><div className="master-row" key={product.id}><span><strong>{product.name}</strong><small>{product.code} · Suggested {product.suggested_section||"manual section required"}</small></span></div>):<div className="empty">No medicine names currently suggest section {selectedLetter}.</div>}</div>
        <div><h3>Racks, shelves and bins</h3>{filteredLocations.length?filteredLocations.map(location=><div className="master-row" key={location.id}><span><strong>{location.level} · {location.name}</strong><small>{location.code} · Parent {location.parent_id??"floor"} · {location.active?"Active":"Inactive"}</small></span></div>):<div className="empty">No configured locations in section {selectedLetter}.</div>}</div>
      </div>
    </article>}
    <article className="card table-card storage-putaway">
      <div className="receiving-table-heading"><div><div className="eyebrow">INWARD · LOCATION CONFIRMATION</div><h2>Putaway queue</h2></div><span>{tasks.data?.filter(item=>item.status==="PENDING").length||0} pending</span></div>
      {tasks.data?.filter(item=>item.status==="PENDING").map(task=><div className="putaway-row" key={task.id}>
        <div className="putaway-product"><strong>{task.product}</strong><small>{task.product_code} · Batch {task.batch} · Exp {task.expiry_date} · {task.quantity.toLocaleString("en-IN")} units</small></div>
        <div className="putaway-suggestion"><span>Suggested: Section {task.suggested_section||"manual selection"}</span><small>{task.suggested_location?`${task.suggested_location.path?.join(" / ")||task.suggested_location.name} · ${task.suggested_location.code}`:"No rack/bin configured yet"}</small></div>
        <label className="block-label">Select location<select value={manualLocation[task.id]||""} onChange={event=>setManualLocation({...manualLocation,[task.id]:event.target.value})}><option value="">Use suggested location</option>{leafLocations.map(item=><option key={item.id} value={item.id}>{item.warehouse_id} · {item.path?.join(" / ")||item.name} · {item.code}</option>)}</select></label>
        <label className="block-label">Scan location QR/barcode<input value={scannedCode[task.id]||""} onChange={event=>setScannedCode({...scannedCode,[task.id]:event.target.value})} placeholder="Optional scanned location code"/></label>
        {needsOverride(task)&&<label className="block-label override-reason">Authorized override reason<input value={overrideReason[task.id]||""} onChange={event=>setOverrideReason({...overrideReason,[task.id]:event.target.value})} placeholder="Required outside the suggested section"/></label>}
        <button className="button primary" disabled={confirm.isPending||!task.suggested_location&&!manualLocation[task.id]&&!scannedCode[task.id]||needsOverride(task)&&!overrideReason[task.id]?.trim()} onClick={()=>confirm.mutate(task)}>{confirm.isPending?"Confirming…":"Confirm putaway"}</button>
      </div>)}
      {tasks.data&&!tasks.data.some(item=>item.status==="PENDING")&&<div className="empty">No pending putaway tasks.</div>}
      {message&&<div className={message.startsWith("Request")||message.startsWith("Unable")||message.startsWith("Select")?"notice error":"notice"}>{message}</div>}
    </article>
    <article className="card table-card storage-putaway">
      <div className="receiving-table-heading"><div><div className="eyebrow">CARTON TRACEABILITY</div><h2>Carton putaway</h2></div><span>{cartons.data?.length||0} scanned cartons</span></div>
      {cartons.data?.map(carton=>{
        const letters=Array.from(new Set(carton.items.map(item=>item.section)));
        const mixed=carton.mixed||letters.length>1||letters.includes(null);
        const target=locations.data?.find(item=>item.id===Number(cartonDestination[carton.id]));
        const expected=letters.length===1?letters[0]:null;
        const needsOverride=!mixed&&(!expected||Boolean(target&&target.storage_letter!==expected));
        const choices=leafLocations.filter(item=>mixed?item.level==="MIXED":item.level!=="MIXED");
        return <div className="putaway-row carton-putaway-row" key={carton.id}>
          <div className="putaway-product"><strong>{carton.carton_code}</strong><small>GRN {carton.invoice_number} · {carton.status} · {carton.mixed?"MIXED CARTON":"Single section"}</small><small>{carton.items.map(item=>`${item.product} (${item.quantity})`).join(" · ")||"Carton contents not assigned"}</small></div>
          <div className="putaway-suggestion"><span>Contents: {letters.filter(Boolean).join(", ")||"not classified"}</span><small>{carton.location?`${carton.location.path?.join(" / ")||carton.location.name} · ${carton.location.code}`:"No actual location assigned"}</small></div>
          <label className="block-label">Destination<select value={cartonDestination[carton.id]||String(carton.location?.id||"")} onChange={event=>setCartonDestination({...cartonDestination,[carton.id]:event.target.value})}><option value="">Select a {mixed?"MIXED":"section"} location</option>{choices.map(item=><option key={item.id} value={item.id}>{item.storage_letter||item.level} · {item.code}</option>)}</select></label>
          {needsOverride&&<label className="block-label override-reason">Authorized override reason<input value={cartonOverride[carton.id]||""} onChange={event=>setCartonOverride({...cartonOverride,[carton.id]:event.target.value})} placeholder="Required for unclassified or different section"/></label>}
          <button className="button primary" disabled={!(cartonDestination[carton.id]||carton.location)||assignCarton.isPending||needsOverride&&!cartonOverride[carton.id]?.trim()} onClick={()=>assignCarton.mutate(carton)}>{assignCarton.isPending?"Saving…":carton.location?"Update carton location":"Assign carton location"}</button>
        </div>;
      })}
      {cartons.data&&!cartons.data.length&&<div className="empty">No scanned cartons available for putaway.</div>}
      {cartons.isError&&<Notice error="Carton location data could not be loaded."/>}
    </article>
    <article className="card table-card"><div className="receiving-table-heading"><div><div className="eyebrow">AUDIT TRAIL</div><h2>Recent location movements</h2></div></div>
      <div className="table-scroll"><table><thead><tr><th>Product / batch</th><th>Movement</th><th>From</th><th>To</th><th>Qty</th><th>Reason</th></tr></thead><tbody>{movements.data?.map(item=><tr key={item.id}><td><strong>{item.product}</strong><small>{item.batch}</small></td><td>{item.movement_type}</td><td>{item.from_location?.code||"Unlocated"}</td><td>{item.to_location?.code||"—"}</td><td>{item.quantity.toLocaleString("en-IN")}</td><td>{item.reason}</td></tr>)}</tbody></table></div>
      {movements.isError&&<div className="empty">Movement history is unavailable.</div>}
    </article>
  </section>;
}

function errorMessage(error: unknown): string {
  if (typeof error === "object" && error !== null && "response" in error) {
    const response=(error as {response?:{data?:{detail?:string}}}).response;
    return response?.data?.detail||"The request failed.";
  }
  if (typeof error === "object" && error !== null && "code" in error) {
    const code = String((error as {code?:unknown}).code);
    if (code === "ECONNABORTED" || code === "ETIMEDOUT") return "The backend request timed out.";
  }
  if (typeof error === "object" && error !== null && "message" in error) {
    const message = String((error as {message?:unknown}).message);
    if (message === "Network Error") return "The backend could not be reached. Check the URL, server status, and CORS policy.";
    return message;
  }
  return error instanceof Error?error.message:"Unexpected error";
}

export default App;
