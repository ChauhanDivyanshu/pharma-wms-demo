"use strict";

const fs = require("node:fs");
const path = require("node:path");
const crypto = require("node:crypto");
const { spawn } = require("node:child_process");
const { DEFAULT_PROFILE, validateProfile, buildLayout, buildCommands } = require("./label.cjs");
const { PrinterSocket } = require("./transport.cjs");

const CHANNEL = "wms:printer:";
const delay = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

function registerPrinterIpc({ app, ipcMain, devServerUrl, authorize }) {
  if (typeof authorize !== "function") throw new Error("Trusted backend printer authorization is required.");
  let busy = false, currentRun = null, serviceChild = null, starting = null;
  const profilePath = () => path.join(app.getPath("userData"), "printer-profile.json");
  const journalPath = () => path.join(app.getPath("userData"), "printer-jobs.json");
  function readJson(file, fallback) {
    if (!fs.existsSync(file)) return fallback;
    try { return JSON.parse(fs.readFileSync(file, "utf8")); }
    catch { throw new Error(`Cannot read ${path.basename(file)}. Restore the local printer settings/history before continuing.`); }
  }
  function writeJson(file, value) {
    fs.mkdirSync(path.dirname(file), { recursive: true });
    const temp = `${file}.tmp`;
    fs.writeFileSync(temp, JSON.stringify(value, null, 2), { encoding: "utf8", mode: 0o600 });
    fs.renameSync(temp, file);
  }
  function trusted(event) {
    if (!event.senderFrame || event.senderFrame !== event.sender.mainFrame || event.sender.isDestroyed()) return false;
    try {
      const url = new URL(event.senderFrame.url);
      return app.isPackaged
        ? url.protocol === "wms:" && url.host === "app"
        : url.origin === new URL(devServerUrl).origin;
    } catch { return false; }
  }
  function handle(name, fn) {
    ipcMain.handle(CHANNEL + name, async (event, ...args) => {
      if (!trusted(event)) throw new Error("Printer access requires the trusted WMS desktop window.");
      return fn(event, ...args);
    });
  }
  const getProfile = () => {
    let profile = validateProfile(readJson(profilePath(), DEFAULT_PROFILE));
    const darknessMigration = path.join(app.getPath("userData"), "printer-darkness-default-v1.json");
    if (!fs.existsSync(darknessMigration)) {
      if (profile.darkness === 18) {
        profile = validateProfile({ ...profile, darkness: 20 });
        writeJson(profilePath(), profile);
      }
      writeJson(darknessMigration, { migrated: true });
    }
    return profile;
  };
  const getJournal = () => readJson(journalPath(), []);
  function emit(event, value) { if (!event.sender.isDestroyed()) event.sender.send(CHANNEL + "status", value); }
  async function status() {
    if (busy) return { serviceOnline: true, printerConnected: null, busy: true, message: "Printer in use; connection probes are paused." };
    busy = true; const session = new PrinterSocket({ timeoutMs: 2000 });
    let serviceOnline = false;
    try {
      await session.connect(); serviceOnline = true;
      await session.openPort(); await session.ready();
      return { serviceOnline: true, printerConnected: true, busy: false, message: "SITS legacy service and USB printer are ready." };
    } catch (error) {
      return { serviceOnline, printerConnected: false, busy: false, message: error.message };
    } finally { session.close(); busy = false; }
  }
  function serviceSource() {
    const base = app.isPackaged ? process.resourcesPath : path.resolve(__dirname, "..");
    return path.join(base, "printer-service", "ZMPrintService");
  }
  async function startService() {
    if (starting) return starting;
    starting = (async () => {
      const existing = await status();
      if (existing.serviceOnline || existing.busy) return { ok: true, message: "An existing local service is running. Use Check connection to verify the USB printer." };
      if (process.platform !== "win32") return { ok: false, message: "The supplied Identium service runs on Windows. Source/geometry tests remain available on this computer." };
      if (serviceChild && !serviceChild.killed && serviceChild.exitCode === null) return { ok: false, message: "The local service is starting or its port is occupied. Check the service window." };
      const target = path.join(app.getPath("userData"), "printer-runtime", "legacy-1808");
      fs.mkdirSync(target, { recursive: true });
      for (const name of ["ZMPrintService.exe", "ZMPrintService.exe.config", "ZMPrintService.ini", "ZMPCL.dll"]) {
        const source = path.join(serviceSource(), name);
        if (!fs.existsSync(source)) return { ok: false, message: `Missing vendor runtime ${name}. Restore desktop/printer-service/ZMPrintService from the supplied SITS bundle.` };
        const destination = path.join(target, name);
        const bytes = fs.readFileSync(source);
        if (!fs.existsSync(destination) || !fs.readFileSync(destination).equals(bytes)) fs.writeFileSync(destination, bytes);
      }
      serviceChild = spawn(path.join(target, "ZMPrintService.exe"), [], { cwd: target, windowsHide: true, stdio: "ignore" });
      let launchError;
      serviceChild.once("error", (error) => { launchError = error; });
      const ownChild = serviceChild;
      serviceChild.once("exit", () => { if (serviceChild === ownChild) serviceChild = null; });
      for (let i = 0; i < 12; i++) {
        await delay(500);
        if (launchError) return { ok: false, message: launchError.message };
        const probe = new PrinterSocket({ timeoutMs: 500 });
        try { await probe.connect(); return { ok: true, message: "SITS legacy printer service started. Check the printer connection." }; }
        catch { /* startup not ready yet */ }
        finally { probe.close(); }
      }
      return { ok: false, message: "Service startup was not confirmed. Check Windows .NET 4.5+, the USB driver, and port 1808. Do not start the newer JSON service on that port." };
    })().finally(() => { starting = null; });
    return starting;
  }

  handle("profile", async (_event, accessToken) => {
    await authorize(accessToken, "read");
    return getProfile();
  });
  handle("save-profile", async (_event, raw, accessToken) => {
    await authorize(accessToken, "configure");
    const profile = validateProfile(raw);
    writeJson(profilePath(), profile);
    return profile;
  });
  handle("preview", async (_event, jobs, rawProfile, accessToken) => {
    await authorize(accessToken, "read");
    if (!Array.isArray(jobs) || jobs.length < 1 || jobs.length > 250) throw new Error("Choose between 1 and 250 labels.");
    const savedProfile = getProfile();
    const profile = validateProfile(rawProfile || savedProfile);
    if (JSON.stringify(profile) !== JSON.stringify(savedProfile)) {
      await authorize(accessToken, "configure");
    }
    return jobs.map((job) => buildLayout(job, profile));
  });
  handle("check", async (_event, accessToken) => {
    await authorize(accessToken, "read");
    return status();
  });
  handle("start", async (_event, accessToken) => {
    await authorize(accessToken, "configure");
    return startService();
  });
  handle("history", async (_event, accessToken) => {
    await authorize(accessToken, "read");
    return getJournal().slice(-100).reverse();
  });
  handle("cancel", async (_event, accessToken) => {
    await authorize(accessToken, "cancel");
    if (!currentRun) return { ok: false, message: "There is no active print batch." };
    currentRun.cancelled = true; currentRun.session?.cancel();
    return { ok: true, message: "Remaining labels stopped. A label already feeding may finish; inspect it." };
  });
  handle("print", async (event, request, accessToken) => {
    if (!request || !/^[a-zA-Z0-9-]{10,100}$/.test(request.requestId || "")) throw new Error("A unique print request ID is required.");
    if (!Array.isArray(request.jobs) || request.jobs.length < 1 || request.jobs.length > 250) throw new Error("Choose between 1 and 250 labels.");
    if (busy) throw new Error("The printer is busy. Wait for the active check or print to finish.");
    const profile = getProfile();
    if (JSON.stringify(validateProfile(request.profile || profile)) !== JSON.stringify(profile)) {
      throw new Error("The requested printer profile differs from the saved profile. Save it with printer configuration permission first.");
    }
    const prepared = request.jobs.map((job) => buildCommands(job, profile));
    if (new Set(prepared.map((p) => p.layout.job.id)).size !== prepared.length) throw new Error("A batch cannot contain the same carton/tag twice.");
    if (profile.rollType === "RFID" && new Set(prepared.map((p) => p.layout.job.epc)).size !== prepared.length) throw new Error("Every RFID carton/tag in a batch must have a different persisted EPC.");
    const hash = crypto.createHash("sha256").update(JSON.stringify({ profile, jobs: prepared.map((p) => p.layout.job) })).digest("hex");
    const journal = getJournal();
    const previous = journal.find((record) => record.requestId === request.requestId);
    if (previous) {
      await authorize(accessToken, "read");
      if (previous.hash !== hash) throw new Error("This print request ID was already used for different label data.");
      return { ...previous, replay: true };
    }
    await authorize(accessToken, "print", { ...request, profile });
    const alreadySent = prepared.filter((p) => journal.some((record) => record.results?.some((result) => result.id === p.layout.job.id && ["confirmed", "unknown", "submitted"].includes(result.status))));
    if (alreadySent.length && request.reprint !== true) throw new Error("This carton/tag was already sent or its outcome is unknown. Inspect the previous label, then explicitly select Reprint/retry.");
    busy = true;
    currentRun = { cancelled: false, session: null };
    const run = currentRun;
    const record = { requestId: request.requestId, hash, createdAt: new Date().toISOString(), profile, reprint: request.reprint === true, results: prepared.map((p) => ({ id: p.layout.job.id, status: "not_sent", rfidStatus: "not_requested", message: "Not sent to printer." })) };
    journal.push(record);
    const persist = () => writeJson(journalPath(), journal.slice(-1000));
    try {
      persist();
      for (let i = 0; i < prepared.length; i++) {
        if (run.cancelled) break;
        const item = prepared[i], result = record.results[i];
        emit(event, { requestId: request.requestId, id: result.id, status: "queued" });
        let submitted = false;
        try {
          run.session = new PrinterSocket(); await run.session.connect(); await run.session.openPort(); await run.session.ready();
          // Persist uncertain status BEFORE crossing the hardware boundary. An app crash
          // cannot cause an automatic duplicate of a label which may already have printed.
          result.status = "unknown"; result.message = "Sending label; final outcome has not been confirmed.";
          result.rfidStatus = profile.rollType === "RFID" ? "unverified" : "not_requested";
          persist(); submitted = true;
          emit(event, { requestId: request.requestId, id: result.id, status: "submitted" });
          const completion = await run.session.print(item.commands);
          result.status = "confirmed";
          result.message = `Vendor service confirmed label completion. ${profile.rollType === "RFID" ? "EPC write was requested; RFID read-back has not been independently verified." : "Paper label; no RFID write requested."}`;
          result.vendorMessage = completion.vendorMessage; result.completedAt = new Date().toISOString();
          persist(); emit(event, { requestId: request.requestId, ...result });
        } catch (error) {
          result.status = submitted ? "unknown" : "failed";
          result.message = error.message;
          persist(); emit(event, { requestId: request.requestId, ...result });
          break; // Never automatically retry or continue after an uncertain physical outcome.
        } finally { run.session?.close(); run.session = null; }
        if (i + 1 < prepared.length) await delay(Math.max(600, Math.ceil((profile.heightMm + profile.gapMm) / (profile.speed * 25.4) * 1000 + 350)));
      }
      record.ok = record.results.every((result) => result.status === "confirmed");
      record.cancelled = run.cancelled; persist();
      return record;
    } finally { run.session?.close(); busy = false; if (currentRun === run) currentRun = null; }
  });
  return {
    shutdown() {
      if (currentRun) { currentRun.cancelled = true; currentRun.session?.cancel(); }
      // Never stop a vendor service started by HAL/SITS or another application.
      if (serviceChild && !serviceChild.killed && serviceChild.exitCode === null) serviceChild.kill();
    },
  };
}

module.exports = { registerPrinterIpc };
