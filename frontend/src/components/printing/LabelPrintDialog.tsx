import { useEffect, useRef, useState } from "react";
import { useCurrentPermissions } from "../../contexts/PermissionContext";
import { PrinterProfileForm } from "./PrinterProfileForm";
import { DEFAULT_PRINTER_PROFILE, DESKTOP_PRINTER_MESSAGE, getPrinter, printerError, type LabelLayout, type PrintBatchResult, type PrintLabelJob, type PrinterProfile, type PrintStatusEvent } from "../../services/printer";

interface Props {
  jobs: PrintLabelJob[];
  onClose: () => void;
  onSubmitted?: (request: { requestId: string; jobs: PrintLabelJob[]; rfidEncodingRequested: boolean; reprintRequested: boolean }) => Promise<void> | void;
  onResult?: (result: PrintBatchResult) => Promise<void> | void;
  onComplete?: () => Promise<void> | void;
}

export function LabelPrintDialog({ jobs, onClose, onSubmitted, onResult, onComplete }: Props) {
  const printer = getPrinter();
  const permissions = useCurrentPermissions();
  const canConfigure = permissions.includes("printer.configure");
  const [profile, setProfile] = useState<PrinterProfile>({ ...DEFAULT_PRINTER_PROFILE });
  const [ready, setReady] = useState(false);
  const [layout, setLayout] = useState<LabelLayout | null>(null);
  const [layoutError, setLayoutError] = useState("");
  const [message, setMessage] = useState("");
  const [working, setWorking] = useState(false);
  const [printing, setPrinting] = useState(false);
  const [reprint, setReprint] = useState(false);
  const [result, setResult] = useState<PrintBatchResult | null>(null);
  const [events, setEvents] = useState<Record<string, PrintStatusEvent>>({});
  const requestId = useRef("");

  useEffect(() => {
    const previousOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    return () => { document.body.style.overflow = previousOverflow; };
  }, []);
  const canReadPrinter = ["printer.read", "grn.print_qr", "rfid.print"]
    .some((permission) => permissions.includes(permission));
  const canPrintLabels = jobs.length > 0 && jobs.every((job) =>
    permissions.includes(job.id.startsWith("carton-") ? "grn.print_qr" : "rfid.print"),
  ) && (profile.rollType !== "RFID" || permissions.includes("rfid.encode"))
    && (!reprint || permissions.includes("rfid.reprint"));

  useEffect(() => {
    let active = true;
    if (!printer) { setReady(true); return; }
    printer.getProfile().then((saved) => { if (active) setProfile(saved); })
      .catch((error) => { if (active) setMessage(printerError(error)); })
      .finally(() => { if (active) setReady(true); });
    const unsubscribe = printer.onStatus((event) => {
      if (event.requestId === requestId.current) setEvents((current) => ({ ...current, [event.id]: event }));
    });
    return () => { active = false; unsubscribe(); };
  }, [printer]);

  useEffect(() => {
    let active = true;
    setLayout(null); setLayoutError("");
    if (printer && ready && jobs.length) {
      // Validate every label before sending any of the batch to physical hardware.
      printer.preview(jobs, profile).then((layouts) => { if (active) setLayout(layouts[0]); })
        .catch((error) => { if (active) setLayoutError(printerError(error)); });
    }
    return () => { active = false; };
  }, [printer, ready, profile, jobs]);

  const check = async (start = false) => {
    if (!printer) return;
    setWorking(true); setMessage("");
    try { setMessage(start ? (await printer.startService()).message : (await printer.checkStatus()).message); }
    catch (error) { setMessage(printerError(error)); }
    finally { setWorking(false); }
  };

  const print = async () => {
    if (!printer || !layout || printing) return;
    setPrinting(true); setMessage(""); setResult(null); setEvents({});
    requestId.current = crypto.randomUUID();
    let auditStarted = false;
    let hardwareRequested = false;
    try {
      const saved = canConfigure ? await printer.saveProfile(profile) : await printer.getProfile();
      if (onSubmitted) {
        auditStarted = true;
        await onSubmitted({
          requestId: requestId.current,
          jobs,
          rfidEncodingRequested: profile.rollType === "RFID",
          reprintRequested: reprint,
        });
      }
      hardwareRequested = true;
      const printed = await printer.printLabels({ requestId: requestId.current, jobs, profile: saved, reprint });
      setResult(printed);
      setMessage(printed.ok ? "The vendor service confirmed completion. Verify alignment and scan the label; RFID read-back is a separate check." : "The batch stopped. Review each outcome before a manual retry; no automatic retry was sent.");
      if (onResult) {
        try { await onResult(printed); }
        catch (error) { setMessage(`Printer result is retained locally, but server audit saving failed: ${printerError(error)}. Do not print again to repair the audit.`); }
      }
    } catch (error) {
      const detail = printerError(error);
      setMessage(detail);
      // An IPC rejection may have happened after hardware submission. Never
      // silently leave a server attempt pending, or assume it is safe to retry.
      if (auditStarted && onResult) {
        const uncertain: PrintBatchResult = {
          requestId: requestId.current, createdAt: new Date().toISOString(), reprint, ok: false,
          results: jobs.map((job) => ({ id: job.id, status: hardwareRequested ? "unknown" : "not_sent",
            rfidStatus: hardwareRequested && profile.rollType === "RFID" ? "unverified" : "not_requested",
            message: hardwareRequested ? `${detail} Outcome not confirmed; inspect the last label before retrying.` : `No hardware request was sent: ${detail}` })),
        };
        setResult(uncertain);
        try { await onResult(uncertain); }
        catch (auditError) { setMessage(`${detail} The server audit also could not be updated: ${printerError(auditError)}. Inspect recent local print history before retrying.`); }
      }
    }
    finally { setPrinting(false); }
  };

  const completeReceipt = async () => {
    if (!onComplete || working || printing) return;
    setWorking(true); setMessage("");
    try { await onComplete(); }
    catch (error) { setMessage(printerError(error)); }
    finally { setWorking(false); }
  };

  return <div className="printer-modal-backdrop"><section className="printer-modal" role="dialog" aria-modal="true" aria-labelledby="label-print-title">
    <header className="printer-modal-header"><div><div className="eyebrow">IDENTIUM RFID / BARCODE ROLL PRINTER</div><h2 id="label-print-title">Print {jobs.length === 1 ? "carton label" : `${jobs.length} labels`}</h2></div><button type="button" className="button light" onClick={onClose} disabled={printing}>Close</button></header>
    {!printer && <div className="printer-note warning" role="status">{DESKTOP_PRINTER_MESSAGE}</div>}
    <div className="printer-modal-columns"><div>
      <PrinterProfileForm value={profile} onChange={setProfile} disabled={printing || !ready || !canConfigure}/>
      <div className="printer-actions"><button className="button secondary" disabled={!printer || working || printing || !canConfigure} onClick={() => void check(true)}>Start printer service</button><button className="button secondary" disabled={!printer || working || printing || !canReadPrinter} onClick={() => void check()}>Check USB connection</button></div>
      <label className="printer-checkbox"><input type="checkbox" checked={reprint} disabled={printing || !permissions.includes("rfid.reprint")} onChange={(event) => setReprint(event.target.checked)}/><span>Reprint / retry: I checked the previous label and its RFID tag. Reuse the same carton identity; avoid leaving duplicate encoded tags in use.</span></label>
    </div><div>
      <div className="printer-label-preview">
        {layout ? <svg viewBox={`0 0 ${layout.widthDots} ${layout.heightDots}`} role="img" aria-label="Label position preview; the square reserves the machine-generated QR and is not itself scannable">
          <rect x={layout.qr.x} y={layout.qr.y} width={layout.qr.size} height={layout.qr.size} fill="#edf5f0" stroke="#185f51" strokeDasharray="4 3"/>
          <text x={layout.qr.x + layout.qr.size / 2} y={layout.qr.y + layout.qr.size / 2} fontSize={Math.max(10, layout.qr.size / 6)} textAnchor="middle" fill="#185f51">QR</text>
          {layout.lines.map((line, index) => <text key={index} x={line.x} y={line.y + line.font * .8} fontFamily="Arial" fontWeight="700" fontSize={line.font}>{line.text}</text>)}
        </svg> : <p className="printer-hint">{layoutError || (printer ? "Checking label geometry…" : "Open Desktop to validate the layout and print.")}</p>}
        <p className="printer-hint">Position preview only. The printer SDK generates the scannable QR. {profile.widthMm} × {profile.heightMm} mm · gap {profile.gapMm} mm · {profile.dpi} DPI.</p>
        {layout?.warnings?.map((warning) => <p className="printer-note warning" key={warning}>{warning}</p>)}
      </div>
      {layoutError && <div className="notice error" role="alert">{layoutError}</div>}
      <p className="printer-hint">{profile.rollType === "RFID" ? "RFID mode requests an EPC write to the tag chip as well as printing. A completion message does not independently prove the EPC was read back." : "Plain mode prints the QR and text without writing RFID memory."}</p>
      <ul className="printer-status-list">{jobs.map((job) => {
        const final = result?.results.find((item) => item.id === job.id), event = events[job.id];
        return <li key={job.id}><strong>{job.cartonCode || job.id} — {job.productName}</strong><span>{final?.status || event?.status || "Ready for validation"}</span>{profile.rollType === "RFID" && job.epc && <code className="printer-epc">EPC to encode: {job.epc}</code>}{final?.message && <p>{final.message}</p>}</li>;
      })}</ul>
    </div></div>
    {message && <div className="notice" role="status">{message}</div>}
    {!canPrintLabels && <div className="notice" role="status">Your role does not have all permissions required for this label, the selected roll mode, or reprint.</div>}
    <div className="printer-actions"><button type="button" className="button primary" disabled={!printer || !layout || !!layoutError || !ready || working || printing || !canPrintLabels} onClick={() => void print()}>{printing ? "Printing…" : reprint ? "Reprint on roll printer" : "Print on roll printer"}</button>{printing && <button type="button" className="button secondary" disabled={!canReadPrinter} onClick={() => void printer?.cancelPrint().then((response) => setMessage(response.message)).catch((error) => setMessage(printerError(error)))}>Stop remaining labels</button>}{onComplete && result?.ok && result.results.length === jobs.length && result.results.every((item) => item.status === "confirmed") && <button type="button" className="button primary" disabled={printing || working} onClick={() => void completeReceipt()}>{working ? "Submitting receipt…" : "Submit GRN & post stock"}</button>}</div>
  </section></div>;
}
