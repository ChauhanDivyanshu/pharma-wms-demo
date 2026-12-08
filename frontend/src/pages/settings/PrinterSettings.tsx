import { useEffect, useState } from "react";
import { PageTitle } from "../../components/common/PageTitle";
import { PrinterProfileForm } from "../../components/printing/PrinterProfileForm";
import { DEFAULT_PRINTER_PROFILE, DESKTOP_PRINTER_MESSAGE, getPrinter, printerError, type PrintBatchResult, type PrinterProfile, type PrinterStatus } from "../../services/printer";

export function PrinterSettings({ canConfigure = false }: { canConfigure?: boolean }) {
  const printer = getPrinter();
  const [profile, setProfile] = useState<PrinterProfile>({ ...DEFAULT_PRINTER_PROFILE });
  const [status, setStatus] = useState<PrinterStatus | null>(null);
  const [history, setHistory] = useState<PrintBatchResult[]>([]);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  useEffect(() => {
    let active = true;
    if (printer) Promise.all([printer.getProfile(), printer.getHistory()])
      .then(([saved, jobs]) => { if (active) { setProfile(saved); setHistory(jobs); } })
      .catch((error) => { if (active) setMessage(printerError(error)); });
    return () => { active = false; };
  }, [printer]);
  const action = async (kind: "save" | "start" | "check") => {
    if (!printer) return;
    setBusy(true); setMessage("");
    try {
      if (kind === "save") { setProfile(await printer.saveProfile(profile)); setMessage("Printer profile saved on this workstation."); }
      if (kind === "start") setMessage((await printer.startService()).message);
      if (kind === "check") { const value = await printer.checkStatus(); setStatus(value); setMessage(value.message); }
      setHistory(await printer.getHistory());
    } catch (error) { setMessage(printerError(error)); }
    finally { setBusy(false); }
  };
  return <section className="content printer-settings"><PageTitle eyebrow="WORKSTATION HARDWARE" title="RFID / barcode printer" caption="Identium iT4RL · SITS legacy USB service · label rolls"/>
    {!printer && <div className="printer-note warning">{DESKTOP_PRINTER_MESSAGE}</div>}
    <div className="printer-settings-grid"><article className="card pad"><h2 className="printer-profile-title">Loaded media profile</h2><PrinterProfileForm value={profile} onChange={setProfile} disabled={busy || !canConfigure}/><div className="printer-actions"><button className="button primary" disabled={!printer || busy || !canConfigure} onClick={() => void action("save")}>Save profile</button><button className="button secondary" disabled={!printer || busy || !canConfigure} onClick={() => void action("start")}>Start service</button><button className="button secondary" disabled={!printer || busy} onClick={() => void action("check")}>Check connection</button></div>{!canConfigure&&<div className="notice">Printer configuration permission is required to change media settings or start the local service.</div>}{message && <div className="notice" role="status">{message}</div>}</article>
    <article className="card pad"><h2 className="printer-profile-title">Connection & media</h2><p className="printer-hint">Local USB printer service: 127.0.0.1:1808. Warehouse API settings remain separate.</p><p>Service: {status ? status.serviceOnline ? "Online" : "Offline" : "Not checked"}</p><p>Printer: {status ? status.printerConnected === true ? "Ready" : status.busy ? "Busy" : "Check hardware" : "Not checked"}</p><div className="printer-note">Load the correct roll, select its measured dimensions, calibrate the printer's media sensor, and print one carton from receiving. Then scan its QR and, for RFID media, independently read the EPC. Test results here cannot substitute for that hardware check.</div><p className="printer-hint">Use one application at a time for the same printer. The newer ZMPrinterService JSON SDK must not replace the SITS legacy service on this port.</p></article></div>
    <article className="card pad" style={{ marginTop: 18 }}><h2 className="printer-profile-title">Recent local print attempts</h2>{history.length === 0 ? <div className="empty">No local print attempts recorded.</div> : <div className="table-scroll"><table><thead><tr><th>Time</th><th>Label</th><th>Outcome</th><th>RFID</th><th>Details</th></tr></thead><tbody>{history.flatMap((run) => run.results.map((item) => <tr key={`${run.requestId}:${item.id}`}><td>{new Date(run.createdAt).toLocaleString()}</td><td>{item.id}</td><td>{item.status}</td><td>{item.rfidStatus}</td><td style={{ whiteSpace: "normal", minWidth: 220 }}>{item.message}</td></tr>))}</tbody></table></div>}</article>
  </section>;
}
