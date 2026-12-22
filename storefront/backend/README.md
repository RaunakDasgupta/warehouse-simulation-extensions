# Storefront backend

The API behind **Everyday Market**, for the customer storefront and admin portal in `../frontend`. FastAPI, SQLAlchemy and Postgres.

- Swagger UI at `/docs` (ReDoc at `/redoc`) documents every route. The page loads its script from a CDN, so the browser needs internet; the API does not.
- SQLAlchemy creates and updates the tables on start. There is no migration tool.
- The catalog sheet (CSV or Excel) is validated row by row on the server.

## Quick start

You need Python 3.11 or newer and an **empty** Postgres database with **UTF8 encoding** that this machine can reach (it can be on another machine, and on Windows: see [docs/windows-local-postgres.md](docs/windows-local-postgres.md)). It is tested on PostgreSQL 16 and uses nothing newer than PostgreSQL 10 features. No compiler is needed: every dependency installs from a prebuilt wheel on Windows, macOS and Linux.

macOS / Linux:

```bash
cd storefront/backend                  # the folder with this README (in the repo root)
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env                   # set DATABASE_URL in it
fastapi run                            # serves on http://0.0.0.0:8000 (add --port 9000 to change it)
```

Windows (PowerShell):

```powershell
cd storefront/backend
py -m venv .venv
.venv\Scripts\Activate.ps1            # if scripts are blocked: Set-ExecutionPolicy -Scope Process Bypass
pip install -r requirements.txt
copy .env.example .env                 # set DATABASE_URL in it
fastapi run
```

(Windows `cmd`: `.venv\Scripts\activate.bat`.)

Open **http://localhost:8000/docs**. On the first start the API creates the tables and, if the database is empty, loads the demo accounts, the sample catalog, a week of orders, and two bulk orders and two replenishment pallets for the warehouse's forklifts. It never seeds a database that already has products or orders, and it says so if it cannot reach the database. While developing use `fastapi dev` instead: it restarts when you change the code and listens on localhost only. `fastapi run` and `fastapi dev` are the same on every system.

### Settings (`.env`)

| Setting | Default | |
|---|---|---|
| `DATABASE_URL` | local Postgres | `postgresql://USER:PASSWORD@HOST:5432/DATABASE`. `postgres://` works too, and `?sslmode=require` if the server wants SSL. URL-encode special characters in the password (`@` is `%40`, `/` is `%2F`, `#` is `%23`). The server must accept connections from this machine (`listen_addresses`, `pg_hba.conf`). The database must be **UTF8**: the API warns at start if it is not, because a `WIN1252` database (a common Windows default) rejects the rupee sign and non-Latin names. Create it with `CREATE DATABASE storefront ENCODING 'UTF8' TEMPLATE template0;`. |
| `CORS_ORIGINS` | the Vite dev URLs | Addresses allowed to call the API, comma separated, or `*`. |
| `SECRET_KEY` | a dev key | Signs login tokens. **Set your own.** |
| `ACCESS_TOKEN_MINUTES` | `720` | How long a login lasts. |
| `AUTO_CREATE_SCHEMA` | `true` | Create and update the tables on start. |
| `SEED_DEMO_DATA` | `true` | Fill an empty database with demo data on start. |
| `IMPORT_SQLITE_DIR` | `./data/import` | Folder the admin's "SQLite" import source may read from. |
| `WAREHOUSE_MISSION_TOKEN` | empty | The Bearer token the Isaac Sim warehouse extensions send to the thin order API (`/simulation`). Empty switches it off (503). Set the same value where Isaac Sim starts. |

`.env.example` has them all, and any of them can be a normal environment variable instead.

## Connect the frontend

The frontend (`storefront/frontend` in this repo) is a separate program started in its own terminal. It only needs this API's address:

```bash
cd storefront/frontend
npm install
cp .env.example .env.local             # set VITE_API_URL=http://localhost:8000/api/v1
npm run dev                            # storefront on :5173, admin on /admin
```

Without `VITE_API_URL` the frontend uses its own sample data and works with the backend off. Restart `npm run dev` after changing it.

- **API on another machine:** use its address in `VITE_API_URL`, and add the frontend's address to `CORS_ORIGINS` here.
- **Frontend shown to other machines:** `npm run dev -- --host`. `VITE_API_URL` must then be an address their browsers can reach, not `localhost`.
- **Production build:** `VITE_API_URL=https://api.example.com/api/v1 npm run build` (the URL is baked in).

## Demo logins

The same accounts are in the descriptions of the two login routes in Swagger.

| Who | Email / ID | Password |
|---|---|---|
| Customer | `customer@storefront.test` | `customer123` |
| More customers | `liam.chen@example.com`, `sofia.rossi@example.com`, `noah.williams@example.com` | `customer123` |
| Admin (log in at `/admin/login`) | `admin@storefront.test` or `EMP-1001` | `admin1234` |

Dummy payments: card `4242 4242 4242 4242` is approved, `4000 0000 0000 0002` is declined, `4000 0000 0000 9995` has insufficient funds (any future expiry and code). No money moves and card numbers are never stored.

Before putting a server on the internet: set `SEED_DEMO_DATA=false` and your own `SECRET_KEY`, and remove the demo accounts.

## API

All routes are under `/api/v1`. Errors are always `{ "message": "..." }`.

**Authentication is switched off:** no route requires a login. The checks are commented out in the route files (search for `auth disabled`) and `require_customer` / `require_admin` are still in `app/api/deps.py`, so turning it back on means uncommenting them. Five routes still need to know who is calling (`/auth/me`, `/admin/auth/me`, `/payments`, `/orders` list and create). They use the account in a valid `Authorization: Bearer` token if one is sent, and otherwise the first customer (or admin) account, so orders and payments always belong to a real user. The *Who* column below is what the route is meant for once auth is back on.

| Route | Who | What |
|---|---|---|
| `GET /health` | anyone | Is the API and its database up |
| `POST /auth/register`, `POST /auth/login`, `GET /auth/me` | customers | Sign up (signs in), log in, who am I |
| `POST /admin/auth/login`, `GET /admin/auth/me` | admins | Log in with an email or employee ID |
| `GET /users` | admin | List customers |
| `GET /admin/users` | admin | List admin users (employees, with their employee ID) |
| `GET /products` | anyone | The catalog |
| `POST /products` | admin | Add a product (409 if the SKU exists) |
| `PATCH /products/{id}` | admin | Edit; only the fields sent change, `null` clears `size`, `was`, `image` |
| `DELETE /products/{id}`, `POST /products/{id}/restore` | admin | Soft delete and Undo |
| `POST /products/import/validate` | admin | Check a `.csv` / `.xlsx` file, nothing is saved |
| `POST /products/import/file` | admin | Check and import a file (bad rows are skipped) |
| `POST /products/import` | admin | Import rows (what `validate` and `/import/connect` return) |
| `POST /import/connect` | admin | Read the catalog from PostgreSQL, AWS RDS (PostgreSQL) or SQLite |
| `POST /payments` | customer | The dummy card gateway, returns a payment `ref` |
| `POST /orders` | customer | Checkout: needs the `ref`, creates one order per channel and its warehouse load. The same checkout sent again returns the same orders (200) |
| `POST /orders/{id}/cancel` | customer / admin | Cancel: at once before the warehouse starts, `cancelling` while it removes the load, 409 once picked up |
| `GET /orders` | customer / admin | The customer's own orders, or everyone's for an admin |
| `PATCH /orders/{id}` | admin | Change the status (step 0 to 3) |
| `DELETE /orders/{id}`, `POST /orders/{id}/restore` | admin | Soft delete and Undo |

### API v1.0 (architecture slides 63, 64, 93 to 95)

For a client that follows the project's API contract. It has no payment and no address; the shop's own pages keep using `POST /orders`.
Refusals carry a `reason_code`. The same ID sent again gets the recorded answer.

| Endpoint | What it does |
| --- | --- |
| `GET /session` | The warehouse's run ID and state, and the catalog revision to send with a checkout |
| `POST /checkouts` | `checkout_id`, `run_id`, `catalog_revision`, `order_type`, `lines`: one order, all lines or none. 201; 409 `STOCK_SHORT`, `STALE_CATALOG`, `STALE_RUN`, `IDEMPOTENCY_CONFLICT`; 422 invalid cart; 503 `RECOVERY_HOLD` |
| `GET /checkouts/{id}` | What became of a checkout whose answer was lost |
| `GET /orders/{id}` | State and `revision` of an order |
| `POST /orders/{id}/cancel` with `cancellation_id`, `run_id`, `expected_order_revision` | 202 accepted; 409 `CANCELLATION_CUTOFF` or `ORDER_REVISION_CONFLICT` |
| `GET /cancellations/{id}` | `RETURNING`, `COMPLETED` (stock is back) or `REJECTED` with the reason |

### Warehouse order API (`/simulation`)

The shop owns orders; the Isaac Sim extensions own the warehouse (loads, missions, slots, transports, bay stock) in their own ledger
database (`extensions/warehouse.wms/warehouse_wms/ledger.py`). This thin API is all they call here. Every route needs
`Authorization: Bearer <WAREHOUSE_MISSION_TOKEN>` and every call is retry-safe.

| Route | What it does |
|---|---|
| `GET /orders?since=` | New and changed orders, oldest change first: lines, channel, commitment, step, return requests, `version`, and the next `cursor` |
| `PUT /run` | The warehouse's open run and its state, for `GET /session` |
| `POST /orders/{id}/accept` | The warehouse takes the order; 409 once cancelled |
| `POST /orders/{id}/commit` | At pickup: the order can no longer be cancelled; 409 while a cancel waits |
| `POST /orders/{id}/progress` | `step` 1-3 (Preparing, Packed, Ready for dispatch), only up |
| `POST /orders/{id}/cancelled` | The warehouse discarded a `cancelling` order's load: restock, order `cancelled` |
| `POST /returns/{id}/outcome` | After inspection: accepted restocks, uncertain goes to quarantine, rejected neither |
| `POST /stock/receipts` | Units that became sellable (an accepted replenishment), once per `receiptId` |
| `GET /stock/locations` | The catalog's stock locations, read once by a new ledger for its bays |

Customers cancel with `POST /orders/{id}/cancel`: an order the warehouse has not accepted is cancelled at once; after `accept` it waits
(`cancelling`) until the warehouse confirms `cancelled`, or loses to `commit` at pickup (409). Customers ask for returns with
`POST /orders/{id}/returns` once the order is ready for dispatch, for at most what they ordered. Orders carry `accepted_at`, `version` and
`changed_at`; returns and the order journal are the `returns` and `journey_events` tables.

Rows two requests can race on are locked (`SELECT ... FOR UPDATE`), so on PostgreSQL a cancel and a commit for one order run one after the
other. SQLite does not lock rows: use it only for tests. Databases from before WS.5 (2026-12-16) still hold the old warehouse tables
(`sim_runs`, `loads`, `missions`, `slots`, `transports`, `sim_effects`, `route_revisions`); nothing reads them any more and they can be
dropped.

The server decides what matters:

- **Prices and stock.** `POST /orders` ignores the names and prices the browser sends. It prices the cart from its own catalog, refuses what is out of stock and takes the stock. The payment must belong to the customer, be successful, unused, and for exactly that total.
- **Soft deletes.** Deleting a product or order hides it, so old orders keep their items. A deleted order's stock is not put back.
- **Customers and employees are separate.** Customers are in `users`, admins in `employees`: each table has its own ids, its own email and (for employees) employee ID uniqueness, and its own login route. A login token carries which of the two it is for. The lists never include password hashes.

## The catalog sheet (CSV or Excel)

`samples/Unilever_storefront_products.csv` is a full example: 40 SKUs, 20 products in a small `retail` pack and a larger `bulk` pack, with stock in several locations. Use one row per SKU, or one row per SKU **and stock location**. Header names ignore capitals, and spaces, dashes and underscores are interchangeable. Unknown columns are ignored.

| Column | Required | Notes |
|---|---|---|
| `SKU` | yes | Unique, any capitals. Without a `Name` column the name and size come from it: `10014-Bru Gold Coffee 100g` is *Bru Gold Coffee*, *100g*. |
| `Current Sales Price` | yes | A number: `249` or `₹1,249`. |
| `PID`, `Country`, `Business Group`, `Category`, `Brand`, `SubBrand`, `Segment`, `Form` | no | Descriptive. `Category` defaults to `General`. |
| `system_id`, `location_id` | no | Where the stock sits, for example `AUTOSTORE` and `AS_BIN_A`. Default `DEFAULT`. |
| `quantity` | no | A whole number; blank is 0. |
| `uom` | no | Unit of measure, default `EA`. |
| `status` | no | `AVAILABLE` (default), `BLOCKED`, `DAMAGED`, `HOLD` or `QUARANTINE`. **Only AVAILABLE stock can be sold.** |
| `Name`, `Size`, `Channel` (`retail` / `bulk`), `Compare At Price`, `Description`, `Logo URL`, `Stock` | no | Optional. `Stock` is used only when the sheet has no stock-location columns. |

Checked row by row. A bad row is skipped and reported with its spreadsheet line number; a bad file comes back with `fatal` set.

- SKU present and at most 120 characters; price a number of 0 or more; `quantity` a whole number of 0 or more; `status` from the list; `channel` retail or bulk; `Logo URL` a full https link or a `/products/` file.
- The same SKU on several rows is **one product with several stock locations**, and its stock is the AVAILABLE quantity added up. The same SKU and location twice, or the same SKU twice with no location, is reported.
- `.csv` (comma, semicolon or tab; UTF-8 or Excel's Windows encoding) and `.xlsx`. Old `.xls` is refused. At most 1000 rows and 5 MB.
- Importing adds new SKUs and updates existing ones by SKU. It never deletes, and a blank description, size or logo never wipes what is there. Each import that saves something is recorded in `import_jobs`.

Importing from a database reads **one table** the same way, with the same column names. PostgreSQL and AWS RDS (PostgreSQL) connect for real (read-only, 15 s limit, the password never appears in an error). SQLite reads a file inside `IMPORT_SQLITE_DIR`. S3, Google Cloud Storage, Cloud SQL and BigQuery answer `501` until they are added.

## The database

| Table | Holds |
|---|---|
| `users` | Customers: name, email, bcrypt password hash |
| `employees` | Admins (staff): name, email, `employee_id` (badge number such as `EMP-1001`), bcrypt password hash. Own ids, apart from `users` |
| `products` | One row per SKU: price, `stock`, channel, category and the sheet's descriptive columns |
| `stock_locations` | `system_id`, `location_id`, `quantity`, `uom`, `status` per product |
| `orders`, `order_items` | Orders (visible number `ORD_` + id, from 1001), the delivery address, and the lines with the name and price at the time |
| `payments` | Dummy gateway charges (last 4 digits only) |
| `import_jobs` | A record of every import that changed the catalog, and the `employee` who ran it |

SQLAlchemy alone manages the schema. On start (`AUTO_CREATE_SCHEMA=true`) [`create_schema`](app/db/schema.py) creates every missing table with its indexes and constraints, then adds any column or index that a model has and the existing table lacks. So adding a column or table is: edit the model, restart. By hand:

```bash
python -m app.db.schema            # create / update the tables
python -m app.db.schema --check    # only report what is missing; exit code 1 if anything is
```

It does **not** rename, drop or retype columns, or touch data: do those in SQL. A new `NOT NULL` column with no `server_default` is added as nullable, with a warning in the log, because existing rows have no value for it; fill it in and set `NOT NULL` yourself. A database made by an earlier version, where admins were rows of `users`, does **not** carry over: `users` still has the old `role` and `employee_id` columns (the new code does not fill them), and `import_jobs.user_id` became `employee_id`. For a demo, start from an empty database. Otherwise create the `employees` table with `python -m app.db.schema`, copy the admin rows into it, and drop the old columns by hand. A leftover `alembic_version` table from the Alembic days is harmless.

## Tests

```bash
pip install -r requirements-dev.txt
pytest                                  # on SQLite, a few seconds
TEST_WITH_POSTGRES=1 pytest             # on a real, embedded Postgres (nothing to install)
```

`TEST_DATABASE_URL=postgresql://...` runs them on a Postgres you already have. They cover login for customers and employees, the user lists, the catalog, import validation (CSV and Excel), checkout, payments, the database sources and the schema sync.

## Layout

```
app/
  main.py        the FastAPI app: CORS, startup (create tables, seed)
  core/          settings, error shape, passwords and tokens
  db/            engine and session, schema.py (create/update tables), seed.py (demo data)
  models/        SQLAlchemy tables
  schemas/       request and response models (camelCase JSON, validation)
  services/      the logic: products, orders, payments, users, the sheet rules, CSV/Excel readers, importing/
  api/           routes (one file per area) and the sign-in dependencies
samples/         the sample catalog sheet
tests/
```

## Not done yet

No rate limiting on login, no email verification or password reset, no refresh tokens (a token lasts `ACCESS_TOKEN_MINUTES`), and the payment gateway is a dummy. Add those before real customers use it.
