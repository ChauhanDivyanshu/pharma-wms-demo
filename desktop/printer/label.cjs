"use strict";

// Adapted from the supplied SITS Identium iT4RL label geometry. All dimensions
// cross this boundary in mm and are converted to printer dots exactly once.
const DEFAULT_PROFILE = Object.freeze({
  driver: "IDENTIUM_LEGACY_USB", widthMm: 100, heightMm: 25, gapMm: 2,
  printAreaHeightMm: 25, dpi: 203, offsetXMm: 0, offsetYMm: 0,
  rollType: "RFID", template: "compact", darkness: 20, speed: 2,
});

function finite(value, name, min, max) {
  if (typeof value !== "number" || !Number.isFinite(value) || value < min || value > max) {
    throw new Error(`${name} must be between ${min} and ${max}.`);
  }
  return value;
}

function validateProfile(raw = {}) {
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) throw new Error("Invalid printer profile.");
  // Host, native executable paths, and arbitrary commands are never renderer inputs.
  for (const key of Object.keys(raw)) if (!Object.hasOwn(DEFAULT_PROFILE, key)) throw new Error(`Unsupported printer setting: ${key}`);
  const p = { ...DEFAULT_PROFILE, ...raw };
  if (p.driver !== "IDENTIUM_LEGACY_USB") throw new Error("Select the configured Identium printer driver.");
  finite(p.widthMm, "Roll width (mm)", 20, 108);
  finite(p.heightMm, "Roll height (mm)", 10, 200);
  finite(p.printAreaHeightMm, "Print area height (mm)", 10, p.heightMm);
  finite(p.gapMm, "Gap (mm)", 2, 10);
  finite(p.offsetXMm, "Horizontal offset (mm)", -10, 10);
  finite(p.offsetYMm, "Vertical offset (mm)", -10, 10);
  if (![203, 300, 600].includes(p.dpi)) throw new Error("DPI must match a 203, 300, or 600 DPI physical printhead.");
  if (!["RFID", "PLAIN"].includes(p.rollType)) throw new Error("Select RFID or plain roll media.");
  if (!["compact", "full"].includes(p.template)) throw new Error("Select the compact or full label template.");
  if (!Number.isInteger(p.darkness)) throw new Error("Darkness must be an integer.");
  finite(p.darkness, "Darkness", 0, 20);
  if (!Number.isInteger(p.speed)) throw new Error("Speed must be an integer.");
  finite(p.speed, "Speed (in/s)", 2, 8);
  const gapDots = Math.round(p.gapMm * p.dpi / 25.4);
  if (gapDots < 16 || gapDots > 240) throw new Error("The selected media gap must convert to 16–240 dots for this SDK.");
  return p;
}

function text(value, limit = 96) {
  return String(value ?? "").replace(/[\x00-\x1f\x7f|"\\]/g, " ").trim().slice(0, limit);
}

function validateJob(raw, profile) {
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) throw new Error("Invalid label job.");
  const id = String(raw.id ?? "");
  if (!/^[a-zA-Z0-9:._-]{1,100}$/.test(id)) throw new Error("The print job needs a stable carton/tag ID.");
  const qrData = String(raw.qrData ?? "");
  if (!/^[\x20-\x7e]{1,287}$/.test(qrData) || qrData.includes("|")) {
    throw new Error("Use a printable JSON QR payload of up to 287 ASCII characters; command separators are not allowed.");
  }
  const productName = text(raw.productName);
  if (!productName) throw new Error("Product name is required on the label.");
  const epc = String(raw.epc ?? "").trim().toUpperCase();
  if (raw.labelVersion !== undefined && (typeof raw.labelVersion !== "string" || !/^[a-f0-9]{64}$/i.test(raw.labelVersion))) throw new Error("Invalid label version fingerprint. Reload the carton label.");
  if (profile.rollType === "RFID" && !/^[A-F0-9]{24}$/.test(epc)) {
    throw new Error("An RFID label requires its persisted 24-hex-character EPC. Select Plain for a paper-only label.");
  }
  if (raw.quantity !== undefined && (!Number.isSafeInteger(raw.quantity) || raw.quantity < 0)) throw new Error("Label quantity must be a non-negative integer.");
  return {
    id, labelVersion: raw.labelVersion, qrData, epc, productName, batchNumber: text(raw.batchNumber, 50),
    expiryDate: text(raw.expiryDate, 20), quantity: raw.quantity,
    unit: text(raw.unit || "units", 20), cartonCode: text(raw.cartonCode || id, 64),
    grnNumber: text(raw.grnNumber, 40), section: text(raw.section, 20),
  };
}

function buildLayout(rawJob, rawProfile) {
  const profile = validateProfile(rawProfile);
  const job = validateJob(rawJob, profile);
  const dpm = profile.dpi / 25.4;
  const width = Math.round(profile.widthMm * dpm);
  const height = Math.round(profile.heightMm * dpm);
  const areaHeight = Math.round(profile.printAreaHeightMm * dpm);
  const offsetX = Math.round(profile.offsetXMm * dpm);
  const offsetY = Math.round((profile.heightMm - profile.printAreaHeightMm) * dpm / 2 + profile.offsetYMm * dpm);
  const margin = Math.max(4, Math.round(dpm));
  const gap = Math.max(4, Math.round(dpm));
  // Conservative byte-mode M capacity (the SDK auto-selects its QR version).
  const capacity = [14, 26, 42, 62, 84, 106, 122, 152, 180, 213, 251, 287];
  const version = capacity.findIndex((n) => job.qrData.length <= n) + 1;
  const modules = 17 + version * 4;
  // Reserve four quiet-zone modules on every side in the actual label box.
  // The legacy QR SDK may add its own four-module quiet zone to the symbol.
  // Size the module against both cases, so neither SDK behavior can push the
  // printed symbol past the previewed box or the physical label edge.
  const quietZoneModules = 4;
  const modulesWithQuietZone = modules + quietZoneModules * 2;
  const sdkQuietZoneAllowance = quietZoneModules * 2;
  const safeQrExtentModules = modulesWithQuietZone + sdkQuietZoneAllowance;
  const smallCompact = profile.template === "compact" && profile.widthMm <= 50 && profile.printAreaHeightMm <= 32;
  const compactReference = /CTN-\d+$/i.exec(job.cartonCode)?.[0] || job.id;
  const lines = smallCompact
    ? [job.productName, compactReference, `${job.quantity ?? ""} ${job.unit}${job.section ? ` ${job.section}` : ""}`]
    : profile.template === "full"
    ? ["CARE FORMULATION LABS", job.productName, job.cartonCode,
      `Batch ${job.batchNumber || "—"}`, `Exp ${job.expiryDate || "—"}`,
      `${job.quantity ?? ""} ${job.unit}  Section ${job.section || "—"}`, job.grnNumber].filter(Boolean)
    : [job.productName, `${job.cartonCode}  ${job.quantity ?? ""} ${job.unit}`,
      [job.batchNumber && `B ${job.batchNumber}`, job.expiryDate && `E ${job.expiryDate}`].filter(Boolean).join(" ")].filter(Boolean);
  const stacked = profile.widthMm / profile.printAreaHeightMm < 1.3;
  const preferredFont = Math.round(profile.dpi * 8 / 72);
  const minFont = Math.max(9, Math.round(profile.dpi * 5 / 72));
  let qrMaxSide, textWidth, font, qrX, qrY, textX, startY, lineGap;
  lineGap = Math.max(2, Math.round(dpm * 0.35));
  if (!stacked) {
    qrMaxSide = Math.min(areaHeight - margin * 2, Math.floor((width - margin * 2 - gap) * 0.40));
  } else {
    qrMaxSide = Math.min(width - margin * 2, areaHeight - margin * 2 - gap - lines.length * minFont - (lines.length - 1) * lineGap);
  }
  const moduleSize = Math.min(8, Math.floor(qrMaxSide / safeQrExtentModules));
  if (moduleSize < 2) throw new Error("The QR and label details do not fit this roll/print area. Select a larger roll or a shorter QR reference.");
  // Center the symbol with its four-module quiet zone plus an allowance for a
  // second four-module quiet zone added internally by the printer SDK. The
  // command starts four modules inside this conservative footprint.
  const qrSize = safeQrExtentModules * moduleSize;
  if (!stacked) {
    qrX = margin; qrY = Math.round((areaHeight - qrSize) / 2);
    textX = qrX + qrSize + gap; textWidth = width - textX - margin;
    font = Math.min(preferredFont, Math.floor((areaHeight - 2 * margin - (lines.length - 1) * lineGap) / lines.length));
    startY = Math.round((areaHeight - lines.length * font - (lines.length - 1) * lineGap) / 2);
  } else {
    textX = margin; textWidth = width - 2 * margin;
    font = Math.min(preferredFont, Math.floor((areaHeight - 2 * margin - qrSize - gap - (lines.length - 1) * lineGap) / lines.length));
    const total = qrSize + gap + lines.length * font + (lines.length - 1) * lineGap;
    qrX = Math.round((width - qrSize) / 2); qrY = Math.round((areaHeight - total) / 2);
    startY = qrY + qrSize + gap;
  }
  if (font < minFont || textWidth < minFont * 5) throw new Error("Label text is too small for this roll. Use a larger roll or Compact template.");
  const maxChars = Math.max(1, Math.floor(textWidth / (font * 0.65)));
  const printableLines = lines.map((line, index) => {
    // Product names may be abbreviated; all other fields must remain readable in full.
    const isProduct = index === (profile.template === "full" ? 1 : 0);
    if (line.length > maxChars && !isProduct) {
      // Fit data by shrinking to the configured readable minimum before rejecting.
      const requiredFont = Math.floor(textWidth / (line.length * 0.65));
      if (requiredFont < minFont) throw new Error("Carton/batch details do not fit this roll. Select a wider roll or Compact template.");
    }
    const lineFont = isProduct ? font : Math.min(font, Math.floor(textWidth / (Math.max(1, line.length) * 0.65)));
    return { text: line.length > maxChars && isProduct ? `${line.slice(0, maxChars - 3)}...` : line,
      x: textX + offsetX, y: startY + index * (font + lineGap) + offsetY, font: lineFont };
  });
  const qr = { x: qrX + offsetX, y: qrY + offsetY, size: qrSize, moduleSize, modules };
  if (qr.x < 0 || qr.y < 0 || qr.x + qr.size > width || qr.y + qr.size > height || printableLines.some((line) => line.x < 0 || line.y < 0 || line.y + line.font > height || line.x + line.text.length * line.font * .65 > width)) {
    throw new Error("Print offsets move content outside the physical roll. Reduce the offsets.");
  }
  return { profile, job, widthDots: width, heightDots: height, gapDots: Math.round(profile.gapMm * dpm), qr, lines: printableLines, abbreviated: printableLines.some((line) => line.text.endsWith("...")), warnings: smallCompact ? ["Small-roll compact label prints product, short carton/tag reference and quantity. Scan the QR for full GRN, batch and expiry details; use Full template on a larger roll to print those fields."] : [] };
}

function buildCommands(job, profile) {
  const layout = buildLayout(job, profile);
  const { qr, lines, widthDots, heightDots, gapDots } = layout;
  const commands = ["ZM_ClearBuffer", `ZM_SetPrintSpeed|${layout.profile.speed}`, `ZM_SetDarkness|${layout.profile.darkness}`,
    `ZM_SetLabelHeight|${heightDots}|${gapDots}`, `ZM_SetLabelWidth|${widthDots}`, "ZM_ClearBuffer",
    `ZM_DrawBar2D_QR|${qr.x + 4 * qr.moduleSize}|${qr.y + 4 * qr.moduleSize}|0|0|0|${qr.moduleSize}|4|1|0|${layout.job.qrData}`];
  lines.forEach((line, index) => commands.push(`ZM_DrawTextTrueTypeW|${line.x}|${line.y}|${line.font}|0|Arial|1|700|0|0|0|A${index + 1}|${line.text}`));
  if (layout.profile.rollType === "RFID") commands.push(`ZM_RW_RfidFormat|1|0|0|12|1|${layout.job.epc}`);
  commands.push("ZM_PrintLabel|1|1");
  return { commands, layout };
}

module.exports = { DEFAULT_PROFILE, validateProfile, validateJob, buildLayout, buildCommands };
