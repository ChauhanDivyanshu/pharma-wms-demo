"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const crypto = require("node:crypto");
const net = require("node:net");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const { DEFAULT_PROFILE, buildCommands, buildLayout, validateProfile } = require("../label.cjs");
const { PrinterSocket, readFrames, frame } = require("../transport.cjs");
const { registerPrinterIpc } = require("../index.cjs");

const JOB = { id: "carton-12", qrData: "GRN-00004-CTN-012", epc: "E3133378058EBDA2FC81AA97", productName: "LINADIA-DZ 5/10 TAB", cartonCode: "GRN-00004-CTN-012", batchNumber: "MHT2601861", expiryDate: "2028-06-30", quantity: 24, unit: "packets", section: "L", grnNumber: "GRN-00004" };

test("all provided roll presets preserve dot geometry and content bounds", () => {
  for (const dpi of [203, 300, 600]) for (const [widthMm, heightMm] of [[100, 25], [100, 75], [73, 21], [50, 50], [80, 25], [80, 32], [30, 15], [38, 55], [50, 25], [45, 20], [45, 45], [50, 32]]) {
    const result = buildCommands(JOB, { widthMm, heightMm, dpi, printAreaHeightMm: heightMm });
    assert.equal(result.layout.widthDots, Math.round(widthMm * dpi / 25.4));
    assert.equal(result.layout.heightDots, Math.round(heightMm * dpi / 25.4));
    assert.ok(result.layout.qr.x + result.layout.qr.size <= result.layout.widthDots);
    assert.ok(result.layout.qr.y + result.layout.qr.size <= result.layout.heightDots);
    assert.ok(result.layout.qr.moduleSize >= 2);
    assert.ok(result.commands.includes(`ZM_SetLabelHeight|${Math.round(heightMm * dpi / 25.4)}|${Math.round(2 * dpi / 25.4)}`));
  }
});

test("RFID chip write is explicit and matches the EPC in the JSON QR", () => {
  const qrPayload = JSON.stringify({ type: "CARTON", code: JOB.cartonCode, epc: JOB.epc });
  const job = { ...JOB, qrData: qrPayload };
  const rfid = buildCommands(job, { rollType: "RFID" }).commands;
  const plain = buildCommands({ ...job, epc: undefined }, { rollType: "PLAIN" }).commands;
  assert.ok(rfid.includes(`ZM_RW_RfidFormat|1|0|0|12|1|${JOB.epc}`));
  assert.ok(!plain.some((value) => value.startsWith("ZM_RW_RfidFormat")));
  assert.ok(rfid.find((value) => value.startsWith("ZM_DrawBar2D_QR")).endsWith(qrPayload));
  assert.ok(rfid.find((value) => value.startsWith("ZM_DrawBar2D_QR")).includes(JOB.epc));
  assert.throws(() => buildCommands({ ...JOB, epc: "123" }, {}), /24-hex/);
});

test("JSON QR payloads preserve quotes and allow EPC detail within the compact roll limit", () => {
  const payload = JSON.stringify({ type: "CARTON", id: 12, code: JOB.cartonCode, epc: JOB.epc,
    grn: JOB.grnNumber, invoice: "CO2627/5211", items: [{ product: JOB.productName, code: "CF-001",
      batch: JOB.batchNumber, expiry: JOB.expiryDate, qty: JOB.quantity, unit: JOB.unit }], location: "Basement" });
  assert.ok(payload.length <= 287);
  assert.equal(JSON.parse(payload).epc, JOB.epc);
  const prepared = buildCommands({ ...JOB, qrData: payload }, { widthMm: 73, heightMm: 21, printAreaHeightMm: 21 });
  assert.ok(prepared.commands.find((command) => command.startsWith("ZM_DrawBar2D_QR")).endsWith(payload));
  assert.ok(prepared.layout.qr.moduleSize >= 2);
  assert.throws(() => buildCommands({ ...JOB, qrData: `${payload}|ZM_PrintLabel|1|1` }, {}), /separator/);
  assert.equal(DEFAULT_PROFILE.darkness, 20);
});

test("physical label height stays independent of print area and DPI", () => {
  const result = buildLayout(JOB, { heightMm: 50, printAreaHeightMm: 25, dpi: 300 });
  assert.equal(result.heightDots, Math.round(50 * 300 / 25.4));
  assert.ok(result.qr.y > 0);
  assert.throws(() => validateProfile({ dpi: 200 }), /DPI/);
  assert.throws(() => validateProfile({ widthMm: 300 }), /width/);
  assert.throws(() => validateProfile({ host: "10.0.0.1" }), /Unsupported/);
  assert.throws(() => validateProfile({ gapMm: Infinity }), /Gap/);
  assert.throws(() => validateProfile({ gapMm: 1 }), /Gap/);
  assert.throws(() => buildLayout(JOB, { offsetXMm: -10 }), /outside/);
});

test("reject command injection and preserve validated QR references without truncation", () => {
  assert.throws(() => buildCommands({ ...JOB, qrData: "foo|ZM_PrintLabel|100|1" }, {}), /separator/);
  assert.throws(() => buildCommands({ ...JOB, qrData: "x".repeat(288) }, {}), /287/);
  assert.throws(() => buildCommands({ ...JOB, quantity: -1 }, {}), /quantity/);
  const commands = buildCommands({ ...JOB, productName: "Name\nZM_PrintLabel|100|1" }, {}).commands;
  assert.equal(commands.filter((value) => value.startsWith("ZM_PrintLabel")).length, 1);
});

test("full traceability layout fits a large label", () => {
  const result = buildLayout(JOB, { widthMm: 100, heightMm: 75, printAreaHeightMm: 75, template: "full" });
  assert.ok(result.lines.some((line) => line.text.includes(JOB.batchNumber)));
  assert.ok(result.lines.some((line) => line.text.includes(JOB.expiryDate)));
  assert.ok(result.lines.some((line) => line.text.includes(JOB.grnNumber)));
});

test("WebSocket frames handle masking and split payloads", () => {
  const packet = frame("PrinterStatus_USB:0");
  assert.equal(readFrames(packet.subarray(0, 4)).frames.length, 0);
  assert.equal(readFrames(packet).frames[0].payload.toString(), "PrinterStatus_USB:0");
});

async function fakeService(mode, run) {
  let physicalCommands = 0;
  const sockets = new Set();
  const server = net.createServer((socket) => {
    sockets.add(socket); socket.on("close", () => sockets.delete(socket));
    let upgraded = false, buffer = Buffer.alloc(0);
    socket.on("data", (chunk) => {
      buffer = Buffer.concat([buffer, chunk]);
      if (!upgraded) {
        const end = buffer.indexOf("\r\n\r\n"); if (end < 0) return;
        const key = /Sec-WebSocket-Key: (.+)\r\n/i.exec(buffer.toString())[1];
        const accept = crypto.createHash("sha1").update(key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").digest("base64");
        socket.write(`HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Accept: ${accept}\r\n\r\n`);
        upgraded = true; buffer = buffer.subarray(end + 4);
      }
      const parsed = readFrames(buffer); buffer = parsed.rest;
      for (const item of parsed.frames) {
        const command = item.payload.toString();
        if (command === "OpenPort|255") socket.write(frame("OpenPort:0"));
        if (command.startsWith("ZM_GetPrinterStatus")) socket.write(frame(`PrinterStatus_USB:${mode === "paper_fault" ? 89 : 0}`));
        if (command === "ZM_PrintLabel|1|1") {
          physicalCommands++;
          if (mode === "disconnect") socket.destroy();
          else if (mode === "failure") socket.write(frame("ZM_PrintLabel_Complete:(RFID write failed)."));
          else if (mode === "ambiguous") socket.write(frame("ZM_PrintLabel_Complete:0"));
          else socket.write(frame(mode === "chinese_success" ? "ZM_PrintLabel_Complete:打印完成(Print finished).." : "ZM_PrintLabel_Complete:(Print finished)."));
        }
        if (command === "ClosePort") socket.end();
      }
    });
  });
  await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
  try { await run(server.address().port, () => physicalCommands); }
  finally { for (const socket of sockets) socket.destroy(); await new Promise((resolve) => server.close(resolve)); }
}

test("protocol waits for explicit completion, not just a connected socket", async () => {
  await fakeService("success", async (port, count) => {
    const socket = new PrinterSocket({ port });
    await socket.connect(); await socket.openPort(); await socket.ready();
    const completion = await socket.print(buildCommands(JOB, {}).commands);
    assert.match(completion.vendorMessage, /Print finished/); assert.equal(count(), 1); socket.close();
  });
});

test("Chinese SITS completion response confirms a completed label", async () => {
  await fakeService("chinese_success", async (port) => {
    const socket = new PrinterSocket({ port });
    await socket.connect(); await socket.openPort(); await socket.ready();
    const completion = await socket.print(buildCommands(JOB, {}).commands);
    assert.match(completion.vendorMessage, /打印完成/); socket.close();
  });
});

test("RFID failure is not recorded as successful printing", async () => {
  await fakeService("failure", async (port) => {
    const socket = new PrinterSocket({ port });
    await socket.connect(); await socket.openPort(); await socket.ready();
    await assert.rejects(socket.print(buildCommands(JOB, {}).commands), /RFID write failed/); socket.close();
  });
});

test("printer disconnect produces a rejected, uncertain physical outcome", async () => {
  await fakeService("disconnect", async (port, count) => {
    const socket = new PrinterSocket({ port });
    await socket.connect(); await socket.openPort(); await socket.ready();
    await assert.rejects(socket.print(buildCommands(JOB, {}).commands), /disconnected/); assert.equal(count(), 1); socket.close();
  });
});

test("an undocumented completion code is not treated as print confirmation", async () => {
  await fakeService("ambiguous", async (port) => {
    const socket = new PrinterSocket({ port });
    await socket.connect(); await socket.openPort(); await socket.ready();
    await assert.rejects(socket.print(buildCommands(JOB, {}).commands), /outcome is unknown/); socket.close();
  });
});

test("media faults prevent sending a physical print", async () => {
  await fakeService("paper_fault", async (port, count) => {
    const socket = new PrinterSocket({ port }); await socket.connect(); await socket.openPort();
    await assert.rejects(socket.ready(), /Load labels/); assert.equal(count(), 0); socket.close();
  });
});

test("IPC rejects untrusted/child frames and persists printer profile separately", async () => {
  const directory = fs.mkdtempSync(path.join(os.tmpdir(), "wms-printer-test-"));
  const handlers = new Map();
  const authorizations = [];
  const bridge = registerPrinterIpc({
    app: { getPath: () => directory, isPackaged: true },
    ipcMain: { handle: (channel, handler) => handlers.set(channel, handler) },
    devServerUrl: "http://127.0.0.1:5173",
    authorize: async (token, action) => {
      if (token !== "authorized-test-token") throw new Error("Backend permission denied");
      authorizations.push(action);
    },
  });
  const frame = { url: "wms://app/index.html" };
  const event = { senderFrame: frame, sender: { mainFrame: frame, isDestroyed: () => false } };
  try {
    await assert.rejects(
      handlers.get("wms:printer:save-profile")(event, { widthMm: 80, heightMm: 25 }),
      /Backend permission denied/,
    );
    assert.ok(!fs.existsSync(path.join(directory, "printer-profile.json")));
    const saved = await handlers.get("wms:printer:save-profile")(event, { widthMm: 80, heightMm: 25 }, "authorized-test-token");
    assert.equal(saved.widthMm, 80);
    assert.equal((await handlers.get("wms:printer:profile")(event, "authorized-test-token")).widthMm, 80);
    assert.ok(!fs.existsSync(path.join(directory, "settings.json")));
    await assert.rejects(handlers.get("wms:printer:profile")({ ...event, senderFrame: { url: "https://example.com" } }, "authorized-test-token"), /trusted/);
    await assert.rejects(handlers.get("wms:printer:profile")({ ...event, senderFrame: { url: "wms://app/frame" } }, "authorized-test-token"), /trusted/);
    const profile = await handlers.get("wms:printer:profile")(event, "authorized-test-token");
    const prepared = buildCommands(JOB, profile);
    const hash = crypto.createHash("sha256").update(JSON.stringify({ profile, jobs: [prepared.layout.job] })).digest("hex");
    fs.writeFileSync(path.join(directory, "printer-jobs.json"), JSON.stringify([{ requestId: "request-already-done", hash, results: [{ id: JOB.id, status: "confirmed" }] }]));
    const replay = await handlers.get("wms:printer:print")(event, { requestId: "request-already-done", jobs: [JOB], profile }, "authorized-test-token");
    assert.equal(replay.replay, true); // no socket is opened
    await assert.rejects(handlers.get("wms:printer:print")(event, { requestId: "request-different-id", jobs: [JOB], profile }, "authorized-test-token"), /already sent/);
    await assert.rejects(handlers.get("wms:printer:print")(event, { requestId: "request-duplicate-epc", jobs: [JOB, {...JOB, id: "carton-13"}], profile }, "authorized-test-token"), /different persisted EPC/);
    await assert.rejects(handlers.get("wms:printer:print")(event, { requestId: "request-invalid-ver", jobs: [{...JOB, labelVersion:"not-a-fingerprint"}], profile }, "authorized-test-token"), /version fingerprint/);
    await assert.rejects(
      handlers.get("wms:printer:print")(event, { requestId: "request-unauthorized", jobs: [JOB], profile }, "unauthorized-token"),
      /Backend permission denied/,
    );
    assert.ok(authorizations.includes("print"));
  } finally { bridge.shutdown(); fs.rmSync(directory, { recursive: true, force: true }); }
});
