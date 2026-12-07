# Project status

## Live local setup

- Frontend default API: `http://127.0.0.1:18080/api/v1`; local API health check and Electron-origin CORS were verified.
- Current SQLite database reports 14 products, 18 batches, 42,983 physical units, two suppliers, two customers, and six warehouse locations. Its stock-ledger net reconciles to the batch balances. Added seed records are fictional and idempotent; existing records are not reset.
- Sales-order allocation runs in the API: FEFO is the default; FIFO uses earliest recorded inbound receipt. Both strategies have passing workflow tests.

## Validation and desktop package

- Backend: 15 tests passed.
- Frontend: TypeScript check and production build passed.
- Electron: installer build passed; unpacked packaged app opened at `wms://app/`.
- Installer: `desktop\release-frontend\Care Formulation Pharma WMS Setup 0.1.0.exe` (~116 MiB). Frontend/Electron only; no Python, backend, or SQLite bundled. Unsigned. ASAR is enabled; ASAR integrity calculation and executable resource editing remain disabled because of Windows file-lock failures.

## Not complete

The local API is live-tested, but no deployed-server integration has been run. Purchase orders, returns, expanded quality operations, picking/checking/packing, and report APIs remain pending. RFID reader events are simulated; QR generation and printing are implemented.
