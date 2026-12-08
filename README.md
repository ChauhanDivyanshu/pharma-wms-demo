# Care Formulation Pharma WMS

WMS demo with a FastAPI API, SQLite data store, React/TypeScript frontend, and an Electron desktop client with the supplied SITS/HAL Identium USB roll-printer adapter.

## Carton and roll-printer update — 7 December 2026

Start with [the Windows update and printer guide](docs/ROLL_PRINTER_UPDATE_GUIDE.md), especially the **backup-first migration before starting the updated backend**. See [validation results](docs/VALIDATION.md) and [the complete Copilot/ChatGPT master prompt](docs/COPILOT_MASTER_PROMPT.md).

- Default receiving creates one carton for every invoice product/batch line; 12 lines create 12 cartons.
- Verify actual quantities with shortage/excess acknowledgement and reasons. Verified cartons expose **Print QR**; empty/missing cartons cannot print.
- **Variance & Reports** records discrepancies and review history. `/storage/A` through `/storage/Z` show section detail and physical putaway.
- Desktop printing uses the active SITS legacy `ZMPrintService.exe`, with measured roll dimensions/DPI and optional RFID EPC encoding. The newer JSON `ZMPrinterService` SDK uses a different protocol.
- The backup-first SQLite migration retains legacy receiving tables and shows earlier variance and carton-label events in GRN history; legacy print confirmations remain historical records, not hardware-confirmed results.
- Printing runs locally through Electron while the warehouse API may be remote. Ordinary browser pages show the desktop requirement.
- No real printer, Windows vendor executable or Windows installer was run for this update; hardware acceptance remains separate from software tests.

## 1. Prerequisites

- Windows 10/11
- Python 3.11+
- Node.js and npm

## 2. Project folder structure

- `backend/` — FastAPI application, SQLite database, and backend tests
- `frontend/` — React + TypeScript + Vite browser application
- `desktop/` — frontend-only Electron client
- `scripts/` — setup, development runner, and desktop build scripts

## 3. Environment setup

From the project root, install project dependencies once:

```powershell
.\scripts\setup.ps1
```

The backend reads `backend\.env`. Copy `backend\.env.example` to that path and configure `DATABASE_URL`, `WMS_SECRET_KEY`, `WMS_ENV`, `APP_ENV`, and `CORS_ORIGINS`. The local SQLite database defaults to `backend\data\care_formulation_wms.db`; normal startup does not reset existing records.

The frontend reads `frontend\.env`. Copy `frontend\.env.example` there to configure `VITE_API_BASE_URL`. This is a public API URL only; never place backend secrets in a `VITE_` variable. The default local API is `http://127.0.0.1:18080/api/v1`.

For production, set a unique `WMS_SECRET_KEY` of at least 32 characters and `CORS_ORIGINS` to explicit trusted frontend origins. Wildcard CORS origins are rejected. Use HTTPS for deployed API URLs.

## 4. Backend-only startup

From the project root:

```powershell
npm run dev:backend
```

Backend API: `http://127.0.0.1:18080/api/v1`
Health: `http://127.0.0.1:18080/api/v1/health`
Swagger: `http://127.0.0.1:18080/docs`

## 5. Frontend-only startup

From the project root:

```powershell
npm run dev
```

Frontend: `http://127.0.0.1:5173`. Vite is configured with `strictPort`; it exits with an error if that port is occupied instead of silently switching to 5174.

## 6. Full application startup

From the project root:

```powershell
npm run dev:full
```

The runner reuses an already healthy WMS service instead of launching a duplicate. It refuses to take over an occupied port if the service cannot be confirmed as this WMS. Press **Ctrl+C** to stop only services started by this command.

Backend readiness is the public, data-minimal `GET /api/v1/health` contract:
`{"service":"careform-wms","ok":true,"status":"healthy","database":"connected"}`.
An unavailable database returns HTTP 503 with `status:"not_ready"`; the endpoint does not require a login and does not depend on warehouse records being present.

## 7. Desktop app and printer testing

From the project root:

```powershell
npm run dev:desktop
```

This starts or reuses the local WMS backend and frontend, then opens the Electron desktop app with its native printer bridge enabled. The ordinary browser app does not expose local printer access. Close the desktop app to stop only backend/frontend services started by this command; services already running beforehand are left untouched. Physical printing still requires the Windows USB driver, vendor service, and connected printer.

## 8. Demo login credentials

In the local demo environment, the login page displays credentials only when the backend confirms the configured demo account:

- Username: `admin`
- Password: the value you configure in `WMS_DEMO_PASSWORD` for this local demo; use an existing account's actual credentials when reusing a database.

Disclosure is disabled for production environments. Normal startup does not silently reset an existing administrator password. Use the explicit backup-first `backend\scripts\setup_demo_admin.py` procedure only when a local demo account needs to be configured.

## 9. Running tests

```powershell
npm test
```

This runs the frontend TypeScript check and backend pytest suite. The backend test runner isolates its bootstrap and tests from your warehouse database. There is no separate frontend linter configured at present.

## 10. Accounts, roles and database safety

The Administration navigation is permission-filtered from the authenticated backend session. Use **Users** to create, deactivate, reactivate, archive or reset accounts; **Roles & Permissions** to manage custom grants; and **Activity Logs** to review/export audit events. Password and role changes revoke active sessions. A protected Super Admin account cannot be removed or deactivated when it is the last active administrator.

**Database Management** can create integrity-checked SQLite backups and show a read-only reset preview. Backups are stored outside the database in `backups\` beside the SQLite file by default; `WMS_BACKUP_DIR` can override that location. Reset execution is intentionally unavailable over HTTP. Stop the WMS backend and Electron app first, then run one of these commands from the repository root and provide the active Super Admin password when prompted:

```powershell
python backend\scripts\reset_database.py --mode warehouse --confirm "RESET WAREHOUSE DATA"
python backend\scripts\reset_database.py --mode factory --confirm "FACTORY RESET"
```

The warehouse reset clears receipt, batch, stock, sales, RFID and movement data while retaining master data and accounts. Factory reset additionally clears master data and other user accounts, retaining the executing Super Admin, role/permission configuration, audit history, verified backups, and printer/vendor files outside SQLite. Both modes create and integrity-check a pre-reset backup before making changes. A reset marker prevents demo fixtures from silently repopulating the database on startup; set `WMS_FORCE_DEMO_SEED_AFTER_RESET=true` only when intentionally restoring demo fixtures.

Run hardware-independent roll-printer tests separately:

```powershell
npm run test:printer --prefix desktop
```

## 11. Production frontend build

```powershell
npm run build
```

Preview the built frontend with:

```powershell
npm run preview
```

## 11. Windows EXE build

```powershell
npm run build:exe
```

The installer is written to `desktop\release-frontend\Care Formulation Pharma WMS Setup 0.1.0.exe`. It contains the frontend, Electron shell and matching local USB printer runtime. Python, the warehouse API and the database stay on the backend server. This update has not built or executed a new Windows installer; run this build on the Windows development PC.

## 12. Changing production API URL

Set `VITE_API_BASE_URL` in `frontend\.env` before building. The API URL is public configuration; do not put credentials, JWT secrets, or database connection strings in frontend environment variables. Production URLs must use HTTPS. Configure the desktop client through its **API connection** settings: its saved desktop URL has priority, with localhost as its initial default. A remote backend should allow the packaged client origin `wms://app`.

## 13. Troubleshooting ports 5173 and 18080

- Port `5173` is the canonical frontend port. If busy, identify the listener before stopping anything:

  ```powershell
  Get-NetTCPConnection -LocalPort 5173 -State Listen | Select-Object LocalAddress,LocalPort,OwningProcess
  ```

- Port `18080` is the backend port. Check its health before starting another instance:

  ```powershell
  Invoke-RestMethod http://127.0.0.1:18080/api/v1/health | ConvertTo-Json
  ```

- If an earlier runner reports **“WMS backend did not become ready within 30 seconds”** while the health URL returns HTTP 200, the old endpoint said `database:"ready"` but the runner required `database:"connected"`. The endpoint, browser connection check, PowerShell launcher and development runner now share the explicit contract above. Check the returned service identity and database status; do not kill an unknown process or increase the timeout to hide a contract mismatch.
- Do not terminate an unknown process. If it is the WMS process you started, stop it from its terminal with **Ctrl+C**, then retry.

## Implemented live workflows

- Login, rotating access sessions, role-protected APIs, password changes, and audit records.
- Warehouse and location hierarchy, product, supplier, and customer master data.
- Batch balances with expiry and quality status, searchable in the frontend.
- Local invoice OCR with editable fields, default line-per-carton receiving, optional manual split/mixed allocation, acknowledged shortages/excesses, and actual stock posting once after verification. Newly received batches remain quarantined for quality release.
- Outbound delivery challans can be entered manually or extracted locally from PDF/image for review. Drafts do not hold stock; FEFO/FIFO reservation, persisted allocation-level picking and corrections, final confirmation, idempotent dispatch, and stock-ledger updates are handled by the backend.
- Stored cartons can be relocated as a unit with the stock balances and traceability history updated together; generic stock moves cannot split mapped cartons or consume reserved stock.
- Persisted EPC/QR identity and direct roll label printing from Electron; RFID media requests EPC writing. Reader simulation remains explicitly marked; device-service confirmation is not independent physical RFID readback.
- Receiving variance reports with filtered CSV, review/resolution history, and A–Z dedicated storage pages with carton putaway.
- API connection status and read-only interface preview when offline.

Purchase orders, returns, expanded quality workflows, checking/packing and broader operational reports remain pending. Receiving variance reports are included. The inherited demo seed still runs on startup; review initialization and actual master data before any real warehouse go-live.
