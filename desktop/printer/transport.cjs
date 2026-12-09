"use strict";

// Protocol is the legacy ZMPrintService shipped with the user's SITS project.
// It is NOT the JSON protocol implemented by the newer ZMPrinterService SDK.
const net = require("node:net");
const crypto = require("node:crypto");

function frame(text, opcode = 1) {
  const data = Buffer.from(text), mask = crypto.randomBytes(4);
  const header = Buffer.alloc(data.length < 126 ? 6 : 8);
  header[0] = 0x80 | opcode;
  if (data.length < 126) { header[1] = 0x80 | data.length; mask.copy(header, 2); }
  else { header[1] = 0xfe; header.writeUInt16BE(data.length, 2); mask.copy(header, 4); }
  const encoded = Buffer.from(data);
  for (let i = 0; i < data.length; i++) encoded[i] ^= mask[i % 4];
  return Buffer.concat([header, encoded]);
}

function readFrames(buffer) {
  const frames = []; let pos = 0;
  while (pos + 2 <= buffer.length) {
    const a = buffer[pos], b = buffer[pos + 1];
    let size = b & 127, header = 2;
    if (size === 126) { if (pos + 4 > buffer.length) break; size = buffer.readUInt16BE(pos + 2); header = 4; }
    if (size === 127) {
      if (pos + 10 > buffer.length) break;
      const large = buffer.readBigUInt64BE(pos + 2);
      if (large > 65536n) throw new Error("Printer service sent an oversized response.");
      size = Number(large); header = 10;
    }
    const masked = (b & 128) !== 0, total = header + (masked ? 4 : 0) + size;
    if (size > 65536) throw new Error("Printer service response is too large.");
    if (pos + total > buffer.length) break;
    const payload = Buffer.from(buffer.subarray(pos + header + (masked ? 4 : 0), pos + total));
    if (masked) for (let i = 0; i < payload.length; i++) payload[i] ^= buffer[pos + header + i % 4];
    frames.push({ opcode: a & 15, final: (a & 128) !== 0, payload });
    pos += total;
  }
  return { frames, rest: buffer.subarray(pos) };
}

class PrinterSocket {
  constructor({ host = "127.0.0.1", port = 1808, timeoutMs = 6000 } = {}) {
    this.host = host; this.port = port; this.timeoutMs = timeoutMs;
    this.socket = null; this.pending = null; this.closed = false;
    this.buffer = Buffer.alloc(0); this.fragment = []; this.upgraded = false;
  }
  connect() {
    return new Promise((resolve, reject) => {
      const key = crypto.randomBytes(16).toString("base64");
      const expected = crypto.createHash("sha1").update(key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").digest("base64");
      let settled = false;
      const finish = (error) => {
        if (settled) return; settled = true; clearTimeout(timer);
        if (error) { this.close(); reject(error); } else resolve(this);
      };
      const timer = setTimeout(() => finish(new Error("The local printer service did not respond.")), this.timeoutMs);
      this.socket = net.createConnection({ host: this.host, port: this.port });
      this.socket.on("connect", () => this.socket.write(`GET / HTTP/1.1\r\nHost: ${this.host}:${this.port}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Key: ${key}\r\nSec-WebSocket-Version: 13\r\nOrigin: http://127.0.0.1\r\n\r\n`));
      this.socket.on("error", (error) => { const e = new Error(`Printer service connection failed: ${error.message}`); finish(e); this.fail(e); });
      this.socket.on("close", () => { const e = new Error("The printer service disconnected. Check the last label before retrying."); finish(e); this.fail(e); });
      this.socket.on("data", (chunk) => {
        try {
          this.buffer = Buffer.concat([this.buffer, chunk]);
          if (this.buffer.length > 131072) throw new Error("Printer service response exceeded its size limit.");
          if (!this.upgraded) {
            const end = this.buffer.indexOf("\r\n\r\n"); if (end < 0) return;
            const headers = this.buffer.subarray(0, end).toString("ascii");
            if (!/^HTTP\/1\.1 101\b/.test(headers) || !headers.split(/\r\n/).some((line) => /^Sec-WebSocket-Accept:/i.test(line) && line.split(":").slice(1).join(":").trim() === expected)) {
              throw new Error("Port 1808 is not the supported SITS WebSocket printer service.");
            }
            this.buffer = this.buffer.subarray(end + 4); this.upgraded = true; finish();
          }
          const parsed = readFrames(this.buffer); this.buffer = parsed.rest;
          for (const message of parsed.frames) {
            if (message.opcode === 8) { this.close(); this.fail(new Error("Printer service closed the session.")); break; }
            if (message.opcode === 9) { this.socket.write(frame(message.payload, 10)); continue; }
            if (message.opcode !== 0 && message.opcode !== 1) continue;
            this.fragment.push(message.payload);
            if (!message.final) continue;
            const value = Buffer.concat(this.fragment).toString("utf8").trim(); this.fragment = [];
            if (this.pending) {
              const result = this.pending.parse(value);
              if (result !== undefined) {
                const current = this.pending; this.pending = null; clearTimeout(current.timer);
                if (result instanceof Error) current.reject(result); else current.resolve(result);
              }
            }
          }
        } catch (error) { finish(error); this.fail(error); this.close(); }
      });
    });
  }
  fail(error) {
    if (this.pending) { const p = this.pending; this.pending = null; clearTimeout(p.timer); p.reject(error); }
  }
  request(commands, parse, timeoutMs = this.timeoutMs) {
    if (this.pending) return Promise.reject(new Error("Printer operation already in progress."));
    if (this.closed || !this.upgraded) return Promise.reject(new Error("Printer connection is not open."));
    return new Promise((resolve, reject) => {
      const timer = setTimeout(() => { this.fail(new Error("Printer response timed out. Inspect the last label before retrying.")); this.close(); }, timeoutMs);
      this.pending = { parse, resolve, reject, timer };
      for (const command of commands) this.socket.write(frame(command), (error) => { if (error) this.fail(error); });
    });
  }
  async openPort() {
    return this.request(["OpenPort|255"], (message) => {
      if (/No USB printer/i.test(message)) return new Error("USB printer not found. Check the cable and power.");
      if (!message.startsWith("OpenPort:")) return undefined;
      return /^OpenPort:0$/.test(message) ? true : new Error(`Could not open the USB printer (${message}).`);
    });
  }
  async ready() {
    return this.request(["ZM_GetPrinterStatus_USB|500"], (message) => {
      if (!message.startsWith("PrinterStatus_USB:")) return undefined;
      const value = Number(message.slice("PrinterStatus_USB:".length));
      if (value === 0) return true;
      const problems = { 1: "Printer is busy", 4: "Printer is processing", 88: "Printer is paused", 96: "Remove the previous label from the peel sensor", 82: "Check ribbon", 83: "Check label roll", 89: "Load labels", 90: "RFID write failed; check the RFID roll", 91: "RFID/media calibration required", 92: "RFID/media calibration required", [-1007]: "Printer is disconnected" };
      return new Error(`${problems[value] || "Printer fault"} (status ${value}). Clear the printer fault and retry only after checking the last label.`);
    });
  }
  print(commands) {
    return this.request(commands, (message) => {
      if (/^ZM_PrintLabel_Complete:/.test(message)) {
        if (/fail|error|\bfalse\b/i.test(message)) return new Error(message);
        // The installed SITS service can return Chinese completion text and duplicate trailing periods.
        const completion = message.replace(/[.。]+$/u, "").trim();
        if (/^ZM_PrintLabel_Complete:\s*(?:\(\s*Print finished\s*\)|打印完成(?:\s*\(\s*Print finished\s*\))?)$/iu.test(completion)) return { vendorMessage: message };
        return new Error(`Unrecognized completion response: ${message}. Physical outcome is unknown; inspect the label before retrying.`);
      }
      if (/^Print complete[.!。]?$/i.test(message)) return { vendorMessage: message };
      if (/^PrinterStatus_USB:/.test(message)) {
        const code = Number(message.slice("PrinterStatus_USB:".length));
        return code && ![1, 4].includes(code) ? new Error(`Printer fault during printing (${code}).`) : undefined;
      }
      if (/No USB printer|RFID write failed|^Error:/i.test(message)) return new Error(message);
      return undefined;
    }, 30000);
  }
  close() {
    if (this.closed) return; this.closed = true;
    if (this.socket && !this.socket.destroyed) {
      if (this.upgraded) this.socket.end(frame("ClosePort")); else this.socket.destroy();
      const socket = this.socket;
      const timer = setTimeout(() => socket.destroy(), 500); timer.unref();
    }
  }
  cancel() { this.fail(new Error("Print cancelled. A label already feeding may finish; inspect it before retrying.")); this.close(); }
}

module.exports = { PrinterSocket, frame, readFrames };
