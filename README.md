# Net2Net Local RADIUS Manager

Standalone, per-WISP RADIUS management software for MikroTik PPPoE networks. It replaces MikroTik User Manager, integrates with the WISP's local UISP CRM, and provides branded portals for Net2Net, WISP staff, and customers.

## Current milestone

The first working scaffold includes:

- FastAPI service with health, bootstrap, dashboard, package, subscriber, router and IP-pool endpoints
- PostgreSQL-first schema designed to coexist with the standard FreeRADIUS SQL tables
- React/Vite web dashboard with permanent Net2Net sub-branding
- Windows + WSL2 bootstrap scripts (no Docker)
- Explicit boundaries for UISP sync, MikroTik API, CoA and User Manager import work

## WISP administrator management (1.1.1)

Super Admins can manage WISP administrators in **Settings → WISP administrators**:
edit their name or login username, set a new password (12 characters minimum),
disable or re-enable access, and remove an account by typing `Delete`.
Leave the password field blank when editing to keep the existing password.
Password changes invalidate that administrator's sessions; disabling or deleting
an account blocks access immediately. Super Admin accounts cannot be changed
through these controls. The first sign-in after upgrading requires a fresh login.
Existing network records and the `/data` mapping are retained.

## UISP invoices and system suspension (1.2.0)

Connect **Settings → Local platform secrets** to the UISP **CRM API** base URL
(for example `https://your-crm.example/crm/api/v1.0`) and a dedicated read-only app
key. The key is encrypted in the appliance database and is never sent to customers.
Use **UISP links** to find and confirm the correct CRM customer for each PPPoE
account. Customers can then see their own issued invoices, amounts due and PDFs
on the website and in Android 1.2.0. Invoice ownership is checked again for every
PDF request; drafts and void invoices are not published in the customer view.

**Suspend in system** records a separate Net2Net marker. It leaves PPPoE status,
speed and active sessions unchanged, and the customer can still access invoices.
PPPoE suspension remains a separate manual action. There is no automatic
billing-to-PPPoE suspension job. Billing link edits do not reconnect PPPoE.
The upgrade adds this marker with a default of off for existing accounts.

When an appliance cannot reach its own public CRM address, configure a suitable
internal DNS/hostname mapping while preserving the HTTPS hostname and certificate
validation. Keep that mapping in the Unraid container template for future updates.

## Native Android app

The **WISP Radius** Android Studio project is in [ANDROID APP](ANDROID%20APP/README.md).
It supports existing customer/admin accounts, mobile management, encrypted saved
sign-in, theme following the phone, read-only customer statistics and cached history.
Install the [signed APK](ANDROID%20APP/releases/WISP-Radius.apk) from this repository. API/container 1.1.0
adds persistent FreeRADIUS accounting imports and the mobile management endpoints.
Keep the existing `/data` mapping and preserve `secret.key` when updating containers.

The `Publish Docker image` workflow publishes GHCR images on version tags and also
updates `botchris/net2netradius` when the repository has a `DOCKERHUB_TOKEN` Actions
secret. GHCR package visibility must be public before anonymous Unraid pulls.

## Docker / Unraid beta

The container runs the web portal, management API and RADIUS authentication/accounting service in one local WISP appliance. It persists all operational data under `/data`.

Ports:

- `8080/tcp` — administrator and client portal
- `1812/udp` — RADIUS authentication
- `1813/udp` — RADIUS accounting

Before the first start, set the initial Super Admin and WISP Admin passwords. Those are used only when the database is empty. After signing in, set the Application secret, RADIUS shared secret and UISP API settings under **Settings → Local platform secrets**. Include the mapped `/data` directory in the Unraid backup schedule.

For a local Docker test:

```powershell
Copy-Item .env.example .env
# Replace every secret in .env first.
docker compose up --build
```

Open `http://SERVER-IP:8080`. The manual Unraid import template is [unraid/net2net-local-radius.xml](unraid/net2net-local-radius.xml). It is intentionally a beta template until an image registry and final public repository URL are selected.

The Super Admin can create and download consistent SQLite backups from **Settings → Backup and move**. The backup includes local platform settings. The container retains the latest 14 backups by default. For a complete server migration, stop the old container, copy its mapped `/data` appdata folder, deploy the new container, restore the backup from the web interface, and point MikroTiks to the new RADIUS address.

## Run the development build

### Web interface

```powershell
cd apps/web
npm install
npm run dev
```

Open `http://localhost:5173`.

### API (Windows preview)

```powershell
cd apps/api
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -e ".[dev]"
Copy-Item ..\..\.env.example ..\..\.env
uvicorn app.main:app --reload --port 8000
```

The API uses in-memory preview data until `DATABASE_URL` is connected in the next milestone. Open `http://localhost:8000/docs`.

### WSL2 services

Run PowerShell as Administrator:

```powershell
.\scripts\install-windows.ps1
```

The installer enables WSL2/Ubuntu when needed and then installs PostgreSQL, FreeRADIUS, its PostgreSQL driver, Redis, Python and supporting tools inside Ubuntu. It intentionally does not alter any MikroTik router.

## Operating model

- One isolated installation per WISP
- WISP-specific branding with permanent "Powered by Net2Net Local RADIUS Manager"
- UISP is the CRM and billing source of truth
- A confirmed UISP customer can own multiple PPPoE services
- UISP suspension throttles every linked PPPoE service to `8k/8k`
- Packages show advertised rates while storing separate provisioned rates (for example 5/5 displayed, 6/6 provisioned)
- Private and public address pools allocate the next available address
- Routers are registered manually by OSPF loopback IP and use the internal RouterOS API

See [docs/architecture.md](docs/architecture.md) for the working architecture and delivery stages.
