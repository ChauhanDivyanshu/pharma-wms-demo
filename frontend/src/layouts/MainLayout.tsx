import type { ReactNode } from "react";
import { LogOut, Menu, Warehouse } from "lucide-react";
import { navigation } from "../config/navigation";
import type { View, ConnectionState } from "../types/navigation";

type Props = { view: View; setView: (view: View) => void; username: string; navigationVisibility: Record<string, boolean>; previewMode: boolean; sidebarCollapsed: boolean; setSidebarCollapsed: (value: boolean) => void; connectionState: ConnectionState; connectionMessage: string; logout: () => Promise<void>; children: ReactNode };
export function MainLayout({view,setView,username,navigationVisibility,previewMode,sidebarCollapsed,setSidebarCollapsed,connectionState,connectionMessage,logout,children}: Props) {
  const visibleNavigation = navigation.filter(item =>
    item.id === "account" || item.id === "settings" ||
    (item.permissionKey !== undefined && navigationVisibility[item.permissionKey] === true),
  ).filter(item => !previewMode || item.id !== "account");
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
      {children}
    </main>
  </div>;
}
