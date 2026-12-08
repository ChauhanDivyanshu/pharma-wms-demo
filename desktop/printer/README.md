# Identium roll printer integration

## Provenance and protocol

This adapter implements the **active** SITS/HAL flow in the uploaded `SITS-Frontend.zip`: `electron/zebraPrinterBridge.js` → legacy `ZMPrintService.exe` → USB Identium iT4RL. It sends the pipe-delimited `OpenPort|255`, `ZM_SetLabelHeight`, `ZM_SetLabelWidth`, `ZM_DrawBar2D_QR`, `ZM_DrawTextTrueTypeW`, `ZM_RW_RfidFormat` and `ZM_PrintLabel` commands through `127.0.0.1:1808`. The renderer cannot override the endpoint, executable path, or raw commands.

The newer `Printer_SDK_20260930.zip` contains **ZMPrinterService** and a JSON protocol. That protocol is different. SITS also contains a disabled newer-SDK bridge. Neither is silently substituted here. The supplied legacy EXE/DLL/configuration are included under `desktop/printer-service/ZMPrintService` with hashes. Only those four required runtime files are bundled; reference-project Git history, environment files and logs are excluded.

## UI / development

1. Install normal frontend/desktop dependencies (`npm ci --prefix frontend`, `npm ci --prefix desktop`).
2. Start the WMS backend and Vite frontend as usual.
3. Start the desktop client with `npm run dev --prefix desktop`. This Electron client loads the existing Vite UI in development; a normal browser does not expose the native printer bridge.
4. Open **RFID / barcode printer** in WMS. Start the service and check USB connection.
5. Select the measured physical roll dimensions and gap. The supplied SITS setup uses 203 DPI. 300/600 must match an actually installed head; changing the software number does not change a printhead.
6. Select **RFID** for an inlay roll or **Plain** for paper labels. RFID jobs require the server's persisted 96-bit EPC. Never invent a replacement EPC each time a carton is reprinted.
7. Print one existing verified carton or tag. Check media alignment, scan the QR and independently read the EPC before relying on the setup.

Printer settings and recent attempt history are stored in separate per-workstation files in Electron userData; the warehouse API URL remains in its existing settings file. On start, vendor runtime files are copied to a writable userData folder for vendor logs. A service started by another application is reused but is never stopped by WMS.

The USB driver and Windows .NET Framework 4.5+ are vendor-runtime prerequisites. Do not start concurrent SITS and WMS print batches against one device. A local hardware service still belongs on the warehouse Windows PC even when the warehouse Python API is hosted remotely. The EXE continues to exclude the Python backend and database.

## Roll geometry

Defaults: 100 × 25 mm, 2 mm gap, 203 DPI, 2 in/s, darkness 18. Presets mirror SITS plus 100 × 75 mm for full pharmaceutical traceability labels. Custom width 20–108 mm and height 10–200 mm are validated against this model profile; those limits are not a claim that every connected printer supports every size. Gap must translate to 16–240 dots. Continuous media / black-mark calibration is not implemented by this legacy adapter.

`dots = mm × physical DPI / 25.4`. Physical height controls feed; print-area height changes only content placement. Horizontal/vertical offsets are rejected if they push content out of bounds. QR payloads are compact stable carton/tag references, never backend credentials or a dense JSON document. QR text is never truncated. Payload/geometry that will not fit fails before any batch is sent.

The compact template prints product, carton, quantity and optional batch/expiry where space permits. For small rolls (width ≤50 mm and content height ≤32 mm), it deliberately prints an abbreviated product, short carton reference and quantity; scanning resolves the full record. The preview explains this. Select the full template and a larger roll to visibly print company, product, carton, batch, expiry, quantity, section and GRN. The preview is a **geometry preview**; its QR square is explicitly not a scannable code. The printer SDK creates the actual QR on the roll.

## Result semantics

- `not_sent`: this batch item was never passed to the hardware adapter.
- `failed`: printer opening/readiness failed before label submission.
- `unknown`: commands may have been sent, but completion was not confirmed (timeout, disconnect, cancellation, unknown response or crash).
- `confirmed`: the legacy service returned exactly the documented `ZM_PrintLabel_Complete:(Print finished).` (or the active SITS alternate `Print complete`). This is a vendor-service confirmation, not an independent physical label or EPC read-back verification.
- `rfidStatus: unverified`: an EPC write was requested, but a separate reader has not independently read it back.

Every request has a stable request ID and content fingerprint. Same-request retries return the journal result. Reprinting a previously confirmed or uncertain carton requires the explicit operator reprint/retry checkbox. An uncertain result stops the rest of the batch; there is no automatic retry or transport fallback. A label already feeding may finish after cancellation.

## Integration contracts

`frontend/src/components/printing/LabelPrintDialog.tsx` accepts `jobs`, `onClose`, `onSubmitted({requestId,jobs})` and `onResult(result)`. `onSubmitted` is awaited before native submission, enabling server audit registration. `onResult` carries per-label final outcomes and the same request ID. Audit failures must be reconciled independently and must not trigger another print.

`frontend/src/services/printer.ts` contains all shared renderer-facing types. Electron exposes only the allow-listed `window.wmsDesktop.printer` methods. Top-frame sender/origin checks remain enforced with context isolation, nodeIntegration disabled, and sandbox enabled.

## Validation

Run `npm run test:printer --prefix desktop`. Tests use an in-process mock vendor WebSocket server, not a printer. They cover dimensions, strict success/failure responses, disconnects, media faults, EPC-vs-QR behavior, input injection, IPC sender validation and duplicate-request replay. Physical printing, scanner decoding, media calibration, native Windows launch and real EPC writing must be checked on the user's device.

The SITS documentation has drifted from its active bridge: its prose mentions newer service/8 in/s behavior, while the active legacy code configures 2 in/s, darkness 18 and closes the USB session per label. This adapter follows the inspected executable path and active command family, with explicit profile settings.
