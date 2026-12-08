import { useState } from "react";

import { useMutation, useQuery } from "@tanstack/react-query";

import { Boxes, Eye, EyeOff, LockKeyhole, Package, Radio, ShieldCheck, UserRound, Warehouse } from "lucide-react";
import { api } from "../../services/api";

import type { ConnectionState } from "../../types/navigation";
import type { DemoAccountsResponse } from "../../types/navigation";
import type { AuthUser } from "../../types/navigation";
import { errorMessage } from "../../utils/errorMessage";

export function Login({
  onLogin,
  connectionState,
  connectionMessage,
}: {
  onLogin:(user:AuthUser)=>void;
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
    access_token:string;refresh_token:string;user:AuthUser;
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
