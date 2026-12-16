import { useEffect, useRef, useState, type ReactNode } from "react";
import { ChevronDown, LogOut, Menu, Warehouse } from "lucide-react";
import { navigation, navigationGroups } from "../config/navigation";
import type { View, ConnectionState } from "../types/navigation";

type Props = { view: View; setView: (view: View) => void; username: string; permissions: string[]; superAdmin?: boolean; previewMode: boolean; sidebarCollapsed: boolean; setSidebarCollapsed: (value: boolean) => void; connectionState: ConnectionState; connectionMessage: string; logout: () => Promise<void>; children: ReactNode };
const viewGrant: Partial<Record<View, string>> = {
  dashboard:"dashboard.read", master:"master.read", batches:"inventory.read", inward:"grn.ocr", grn:"grn.read",
  outbound:"sales.read", handheld:"sales.read", accounting:"sales.invoice", inventory:"inventory.read",
  storage:"storage.read", rfid:"rfid.read", printer:"printer.read", variance:"variances.read",
  quality:"inventory.read", reports:"inventory.read", ledger:"inventory.read", adminUsers:"users.read",
  adminRoles:"roles.read", adminActivity:"audit.read", adminSystem:"system.read", adminDatabase:"database.read",
};
export function MainLayout({view,setView,username,permissions,superAdmin=false,previewMode,sidebarCollapsed,setSidebarCollapsed,connectionState,connectionMessage,logout,children}: Props) {
  const [profileOpen,setProfileOpen]=useState(false);
  const profileMenuRef=useRef<HTMLDivElement>(null);
  useEffect(()=>{
    if(!profileOpen)return;
    const closeOnOutside=(event:PointerEvent)=>{if(!profileMenuRef.current?.contains(event.target as Node))setProfileOpen(false);};
    const closeOnEscape=(event:KeyboardEvent)=>{if(event.key==="Escape")setProfileOpen(false);};
    document.addEventListener("pointerdown",closeOnOutside);
    document.addEventListener("keydown",closeOnEscape);
    return()=>{document.removeEventListener("pointerdown",closeOnOutside);document.removeEventListener("keydown",closeOnEscape);};
  },[profileOpen]);
  const activeGroupId = navigationGroups.find(group => group.children.includes(view))?.id;
  const [expandedGroups,setExpandedGroups] = useState<Set<string>>(() => new Set(activeGroupId ? [activeGroupId] : []));
  useEffect(()=>{
    if(activeGroupId)setExpandedGroups(current=>new Set(current).add(activeGroupId));
  },[activeGroupId]);
  const isNavigationVisible = (item: (typeof navigation)[number]) => superAdmin ||
    item.id === "account" || item.id === "settings" ||
    (item.id === "reports" && ["inventory.read","grn.read","sales.read","storage.read","variances.read","rfid.read","printer.read"].some(code => permissions.includes(code))) ||
    Boolean(viewGrant[item.id] && permissions.includes(viewGrant[item.id]!));
  const visibleGroups = navigationGroups.map(group => ({
    ...group,
    items: group.children
      .map(id => navigation.find(item => item.id === id))
      .filter((item): item is (typeof navigation)[number] => Boolean(item && isNavigationVisible(item) && (!previewMode || item.id !== "account"))),
  })).filter(group => group.items.length > 0);
  const initials = username.split(/[\s@.-]+/).filter(Boolean).slice(0, 2).map(part => part[0].toUpperCase()).join("");
  return <div className={`${previewMode ? "shell readonly-preview" : "shell"}${sidebarCollapsed ? " sidebar-collapsed" : ""}`}>
    <aside className="sidebar">
      <button className="brand" onClick={()=>setView("dashboard")} aria-label="Go to dashboard"><span className="brand-icon">CF</span><span><strong>CareForm WMS</strong><small>Pharmaceutical warehouse</small></span></button>
      <nav aria-label="Main navigation">{visibleGroups.map(group => {
        const expanded=sidebarCollapsed||expandedGroups.has(group.id);
        const itemsId=`nav-group-${group.id}`;
        return <section className="nav-group" key={group.id}>
        <button type="button" className="nav-group-title" aria-expanded={expanded} aria-controls={itemsId} onClick={()=>setExpandedGroups(current=>{
          const next=new Set(current);
          if(next.has(group.id))next.delete(group.id);else next.add(group.id);
          return next;
        })}><group.icon size={15}/><span>{group.label}</span><ChevronDown size={14} className="nav-group-chevron"/></button>
        <div className="nav-group-items" id={itemsId} hidden={!expanded}>{group.items.map(({ id, label, icon: Icon }) => <button key={id} onClick={() => setView(id)} className={view === id ? "nav-item selected" : "nav-item"}><Icon size={18}/>{label}</button>)}</div>
      </section>;
      })}</nav>
      <div className="sidebar-bottom"><span className={connectionState === "connected" ? "health-dot" : "health-dot disconnected"}/><span>{previewMode ? "Read-only UI preview" : `Signed in as ${username}`}</span><button className="logout-button" onClick={()=>void logout()} aria-label={previewMode ? "Exit preview" : "Log out"}><LogOut size={15}/></button></div>
    </aside>
    <main className="main">
      <header className="topbar">
        <div className="topbar-leading"><button className="sidebar-toggle" onClick={()=>setSidebarCollapsed(!sidebarCollapsed)} aria-label={sidebarCollapsed?"Expand navigation":"Collapse navigation"}><Menu size={17}/></button><div className="crumb"><button className="crumb-home" onClick={()=>setView("dashboard")} aria-label="Go to dashboard"><Warehouse size={16}/> Care Formulation</button><span>/</span> {navigation.find(n => n.id === view)?.label}</div></div>
        <div className="top-actions">
          <span className={`connection-pill ${connectionState}`} title={connectionMessage}><span className="health-dot"/>{connectionState === "connected" ? "Backend connected" : connectionState === "checking" ? "Checking backend…" : "Backend not connected"}</span>
          <div className="profile-menu" ref={profileMenuRef}>
            <button className="user-avatar" onClick={()=>setProfileOpen(open=>!open)} aria-label="Open user menu" aria-haspopup="menu" aria-expanded={profileOpen}>{initials || "WMS"}</button>
            {profileOpen&&<div className="profile-dropdown" role="menu" aria-label="User menu">
              <div className="profile-dropdown-user">Signed in as <strong>{username}</strong></div>
              <button role="menuitem" onClick={()=>{setProfileOpen(false);setView("account");}}>My account</button>
              <button role="menuitem" onClick={()=>{setProfileOpen(false);setView("settings");}}>API connection</button>
              <div className="profile-dropdown-divider"/>
              <button className="profile-logout" role="menuitem" onClick={()=>{setProfileOpen(false);void logout();}}><LogOut size={15}/>Log out</button>
            </div>}
          </div>
        </div>
      </header>
      {previewMode && <div className="preview-banner">Read-only UI preview. No sample data is shown and all write actions are disabled. Configure and connect a backend to use live WMS workflows.</div>}
      {children}
    </main>
  </div>;
}
