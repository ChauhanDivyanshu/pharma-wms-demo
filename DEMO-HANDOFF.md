# CareForm WMS demo handoff

The ZIP contains the WMS source, built frontend, handheld picking API guide, demo seed code, and desktop printer integration. It excludes local databases, `.env` secrets, virtual environments, `node_modules`, logs, and Python bytecode. Keep the demo database isolated from operational data.

## Run the demo

1. Configure a local `.env` from `.env.example`; set `WMS_DEMO_MODE=1` and a private `WMS_DEMO_PASSWORD` for the disposable demo environment.
2. Install the project dependencies and start with `npm run dev:desktop` (or use the documented backend/frontend commands in `README.md`).
3. Sign in as `admin` to review setup. The demo seed creates `picker` and `accountant` accounts with the configured demo password.
4. The seeded `DEMO-CH-001` order requests 10 packs of `DEMO EYE DROP 10X10` while only 6 released packs are available. In Sales & dispatch, reserve the order, then sign in as `picker`, search for the challan, count each allocation, and submit. The confirmed 6 packs dispatch and 4 remain as a shortage.
5. Sign in as `accountant`, find the updated order, review rate and GST copied from the challan review, issue a bill, and download its PDF. The uploaded original challan can also be downloaded from the accounting view.

See [HANDHELD-API.md](HANDHELD-API.md) for authentication, endpoints, request and response examples, idempotency, error behavior, and accounting API details.

## Safety and verification

Demo data is seeded only when demo mode is enabled and is not copied from this computer's live database. Do not run demo cleanup against a production database. Frontend typecheck and production build were run for this handoff. Backend test execution remains unavailable in this checkout because its configured Python 3.11 interpreter path does not exist; repair the backend virtual environment before running `npm run test:backend`.
