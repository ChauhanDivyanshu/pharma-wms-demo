# Care Formulation Pharma WMS

Local development WMS with a FastAPI API, SQLite data store, React/TypeScript frontend, and a frontend-only Electron desktop client.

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

## 7. Demo login credentials

In the local demo environment, the login page displays credentials only when the backend confirms the configured demo account:

- Username: `admin`
- Password: `Demo@12345`

Disclosure is disabled for production environments. Normal startup does not silently reset an existing administrator password. Use the explicit backup-first `backend\scripts\setup_demo_admin.py` procedure only when a local demo account needs to be configured.

## 8. Running tests

```powershell
npm test
```

This runs the frontend TypeScript check and backend pytest suite. There is no separate frontend linter configured at present.

## 9. Production frontend build

```powershell
npm run build
```

Preview the built frontend with:

```powershell
npm run preview
```

## 10. Windows EXE build

```powershell
npm run build:exe
```

The installer is written to `desktop\release-frontend\Care Formulation Pharma WMS Setup 0.1.0.exe`. It contains the frontend and Electron shell only—not Python, the API process, or SQLite. The backend must be started separately.

## 11. Changing production API URL

Set `VITE_API_BASE_URL` in `frontend\.env` before building. The API URL is public configuration; do not put credentials, JWT secrets, or database connection strings in frontend environment variables. Production URLs must use HTTPS. The desktop client can also be configured from its API connection settings.

## 12. Troubleshooting ports 5173 and 18080

- Port `5173` is the canonical frontend port. If busy, identify the listener before stopping anything:

  ```powershell
  Get-NetTCPConnection -LocalPort 5173 -State Listen | Select-Object LocalAddress,LocalPort,OwningProcess
  ```

- Port `18080` is the backend port. Check its health before starting another instance:

  ```powershell
  Invoke-WebRequest http://127.0.0.1:18080/api/v1/health -UseBasicParsing
  ```

- Do not terminate an unknown process. If it is the WMS process you started, stop it from its terminal with **Ctrl+C**, then retry.

## Implemented live workflows

- Login, rotating access sessions, role-protected APIs, password changes, and audit records.
- Warehouse and location hierarchy, product, supplier, and customer master data.
- Batch balances with expiry and quality status, searchable in the frontend.
- Local invoice OCR with editable invoice/item tables and extracted carton count; staged GRNs require distinct carton scans and matching physical line quantities before stock and ledger movements are posted. Newly received batches remain quarantined for quality release.
- FEFO or FIFO allocation performed by the backend, order reservations, dispatch, and stock ledger movements.
- EPC/QR creation and QR label printing. Reader scans are explicitly simulated; no physical reader is connected.
- API connection status and read-only interface preview when offline.

Purchase orders, returns, expanded quality workflows, picking/checking/packing, and operational report APIs are not implemented and remain marked pending in the UI.
