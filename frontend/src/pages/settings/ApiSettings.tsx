import { useEffect, useState } from "react";
import type { FormEvent } from "react";

import { RotateCcw } from "lucide-react";

import type { ConnectionState } from "../../types/navigation";
import { PageTitle } from "../../components/common/PageTitle";
import { errorMessage } from "../../utils/errorMessage";

export function ApiSettings({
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
