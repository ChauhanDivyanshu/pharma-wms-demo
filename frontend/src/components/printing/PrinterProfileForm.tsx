import { LABEL_ROLL_PRESETS, type PrinterProfile } from "../../services/printer";
import "../../styles/printer.css";

interface Props { value: PrinterProfile; onChange: (profile: PrinterProfile) => void; disabled?: boolean }

export function PrinterProfileForm({ value, onChange, disabled = false }: Props) {
  const set = <K extends keyof PrinterProfile>(key: K, data: PrinterProfile[K]) => onChange({ ...value, [key]: data });
  const preset = LABEL_ROLL_PRESETS.some(([width, height]) => width === value.widthMm && height === value.heightMm) ? `${value.widthMm}x${value.heightMm}` : "custom";
  return <fieldset className="printer-profile-fields" disabled={disabled}>
    <div className="field-grid">
      <label className="block-label">Loaded roll size<select value={preset} onChange={(event) => {
        if (event.target.value === "custom") return;
        const [widthMm, heightMm] = event.target.value.split("x").map(Number);
        const isRfidPreset = widthMm === 73 && heightMm === 21;
        onChange({ ...value, widthMm, heightMm, printAreaHeightMm: heightMm,
          rollType: isRfidPreset ? "RFID" : value.rollType, offsetXMm: 0, offsetYMm: 0 });
      }}>{LABEL_ROLL_PRESETS.map(([w, h]) => <option key={`${w}x${h}`} value={`${w}x${h}`}>{w} × {h} mm</option>)}<option value="custom">Custom (edit width/height)</option></select></label>
      <label className="block-label">Roll type<select value={value.rollType} onChange={(event) => set("rollType", event.target.value as PrinterProfile["rollType"])}><option value="RFID">RFID roll — print + EPC write</option><option value="PLAIN">Plain roll — QR / text only</option></select></label>
      <label className="block-label">Width (mm)<input type="number" min="20" max="108" step="0.1" value={value.widthMm} onChange={(event) => set("widthMm", Number(event.target.value))}/></label>
      <label className="block-label">Physical height (mm)<input type="number" min="10" max="200" step="0.1" value={value.heightMm} onChange={(event) => {
        const heightMm = Number(event.target.value);
        // Keep the printable area in step with the physical roll while a user
        // replaces a value (e.g. 25 -> 21, where the browser emits 2 then 21).
        onChange({ ...value, heightMm, printAreaHeightMm: heightMm });
      }}/></label>
      <label className="block-label">Gap between labels (mm)<input type="number" min="2" max="10" step="0.1" value={value.gapMm} onChange={(event) => set("gapMm", Number(event.target.value))}/></label>
      <label className="block-label">Print area height (mm)<input type="number" min="10" max={value.heightMm} step="0.1" value={value.printAreaHeightMm} onChange={(event) => set("printAreaHeightMm", Number(event.target.value))}/></label>
      <label className="block-label">Physical printhead DPI<select value={value.dpi} onChange={(event) => set("dpi", Number(event.target.value))}><option value={203}>203 DPI — SITS iT4RL default</option><option value={300}>300 DPI — matching head only</option><option value={600}>600 DPI — matching head only</option></select></label>
      <label className="block-label">Label contents<select value={value.template} onChange={(event) => set("template", event.target.value as PrinterProfile["template"])}><option value="compact">Compact carton label</option><option value="full">Full traceability label (larger roll)</option></select></label>
      <label className="block-label">Horizontal offset (mm)<input type="number" min="-10" max="10" step="0.1" value={value.offsetXMm} onChange={(event) => set("offsetXMm", Number(event.target.value))}/></label>
      <label className="block-label">Vertical offset (mm)<input type="number" min="-10" max="10" step="0.1" value={value.offsetYMm} onChange={(event) => set("offsetYMm", Number(event.target.value))}/></label>
      <label className="block-label">Darkness (0–20)<input type="number" min="0" max="20" value={value.darkness} onChange={(event) => set("darkness", Number(event.target.value))}/></label>
      <label className="block-label">Print speed (in/s)<input type="number" min="2" max="8" value={value.speed} onChange={(event) => set("speed", Number(event.target.value))}/></label>
    </div>
    <p className="printer-hint">Choose the size actually loaded in the printer. Roll changes require media calibration on the printer. Print area changes the content area; physical height + gap still controls label feed. Compact labels may abbreviate the product name; the QR retains the complete carton identity.</p>
  </fieldset>;
}
