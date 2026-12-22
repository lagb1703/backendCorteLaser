# AGENTS.md

FastAPI backend for a laser-cutting and sheet-bending quote system (DXF upload → geometry & bend analysis → 2D/3D preview → dynamic price → Wompi payment → Bitrix24 CRM). Python 3.14, no ORM, no CI, no linter or CLI typechecker configured.

## Environment & commands

- **The repo root IS the virtualenv** (`bin/`, `lib/`, `pyvenv.cfg` at top level, gitignored). Use `bin/python`, `bin/pytest`, `bin/uvicorn`, `bin/pip` directly — do not create `.venv/` or run system `python`/`pip`.
- Run server: `bin/uvicorn main:app --reload` (Swagger at `/docs`; all routes are under `/api`).
- Docker stack: `docker compose up --build` (`compose.yaml` runs backend on `:8000` and Postgres 17 on `127.0.0.1:5433`, initializing DB from `./backup/backup.sql` and bind-mounting `${GOOGLE_APPLICATION_CREDENTIALS}` read-only).
- Tests: `bin/pytest` (whole suite, ~6s). Single test: `bin/pytest tests/unit/test_security.py::TestClass::test_name`. Coverage: `bin/pytest --cov=src --cov-report=html`.
- Offline DXF conversion check (no DB or GCS): `bin/python -m src.FileModule.convertCli <file-or-dir> [--out <dir>]` (runs DXF → WKB → PNG/OBJ/GLB and verifies watertight meshes, piece areas, and upward bend folding; test against `tests/fixtures/dxf/`).
- **`.env` is required even to run tests**: `main.py` reads `ORIGIN` and `JWT_KEY` at import time via the `Environment` singleton, which raises on missing vars. **Trap:** `.env.example` omits `ORIGIN` — after copying `.env.example` → `.env`, add `ORIGIN=http://localhost:5173`. Full var list: `src/utils/enums/__init__.py` (`EnvironmentsEnum`).

## Architecture

- Entry: `main.py` → routers aggregated in `src/__init__.py` with prefix `/api`. **New router modules must be registered there.**
- Module convention (follow it when adding features):
  - `src/<Module>/__init__.py` **is** the `APIRouter` (e.g. `UserModule/__init__.py`).
  - Service in `<Module>/<Name>Service.py`, exposed via a `get_*_service()` provider injected with FastAPI `Depends` (only low-level singletons `get_postgres_client`, `get_storage_wrapper`, and `get_geometry_analyzer_creator` use `@lru_cache`).
  - Pydantic DTOs live in `dtos/__init__.py` (exceptions: `PaymentModule/dto/__init__.py`, `FileModule/interfaces/__init__.py`); SQL + Spanish error templates live in `enums/__init__.py`.
- DB: `src/utils/PostgresClient.py` (asyncpg pool) runs **raw SQL strings stored in enums**. Writes call Postgres stored procedures with a JSON payload (`save`/`update` pass `dumps(data)` + id). `connect()` catches errors and leaves `self.pool = None`, so queries silently return `[]`/`{}` when Postgres is unreachable. Schema/procedures (`"USER"."TB_USU_USERS"`, `"PAYMENT"."SP_PA_PAYMENTPKG_*"`, etc.) live in Postgres; local full dump goes in `backup/backup.sql` (untracked; see `backup/backup.comand`), and incremental DB changes live as idempotent SQL scripts in `backup/` (e.g. `backup/bends.sql`, applied via `psql -f` before deploy).
- Auth: JWT via `HTTPBearer`. Reuse `get_current_user` / `get_current_admin_user` from `src/UserModule/__init__.py` (`get_current_admin_user` queries `UserService.getUserById` to re-verify `isAdmin`).
- `src/CmrModule` has **no router** — Bitrix24 CRM client used by `UserService` (contact sync) and `PaymentService` (creating deals with file + bend specs on Wompi webhook confirmation).
- `src/FileModule` pipeline:
  - Geometry & bends: `dxfReader.py` parses DXF cutting contours, slits, and bend layers (`DxfLayers` in `FileModule/enums/__init__.py`) into meter-scaled Shapely geometries → stored in GCS (`storageWrapper.py`) as original + `.wkb` → `sheetBuilder.py` builds `SheetModel` (parts, split pieces, hinges, `cutLength`) → `foldNodes.py` computes the `FoldNode` tree shared identically by `GlbExporter`, `/api/file/bends`, `/api/file/quote`, and `PaymentService` (keyed by `(part, bendLineIndex, occurrence)`).
  - Exporters (`exporters/`): PNG (`imageExporter.py`), OBJ (`objExporter.py`), and foldable GLB (`glbExporter.py`). GLB node `extras` intentionally use `bendPivot` instead of `pivot` because Three.js reserves `userData.pivot` and mutates child transforms.
  - Pricing: `costService.py` loads an arithmetic formula (`estimatic`) from `"PAYMENT"."TB_PAYMENT_COST"` and evaluates it via `astEval.py` (`AstEval`) against `PriceElements`. `costCalculator.py` is unused legacy code.

## Testing conventions

- `pytest.ini` sets `asyncio_mode = auto` — async tests need no marker/plugin boilerplate.
- Everything external (Postgres, GCS, SMTP, Wompi, Bitrix24 CRM) is mocked; tests need **no DB, GCS key, or network**.
- Router tests (`tests/integration/`) use `app.dependency_overrides[...]` and **must** `app.dependency_overrides.clear()` in a `finally` (see `tests/integration/test_routers.py`); shared fixtures in `tests/conftest.py`. Admin routes also require overriding `get_user_service` (or `get_current_admin_user`) alongside `get_security`.
- Geometry fixtures: `tests/fixtures/dxf/*.dxf`, `tests/unit/dxf_helpers.py` (in-memory DXF builder), and `tests/shapes/polygons.txt`.

## Gotchas

- **Do not "fix" existing misspelled identifiers, routes, or DB columns** — they are part of the frontend/DB contract:
  - Code/env: `src/autentification` (`JWTWarpper.py`), `src/CmrModule` (CRM), `PaymentModule/dto` vs `dtos`, env vars `WOMPY_*` vs `wompiWrapper.py`.
  - API/DB: `/api/file/donwload`, `/api/file/Gbl`, `/api/file/OBJ`, `/api/payment/verify/APROVED`, `/api/payment/acceptancesTokens`, `/api/payment/paymentsMethods`, `blends` (total bend lines in file, vs `folds` for active non-zero folds), DB column `"estimatec" as "estimatic"`.
- User-facing strings, error messages, SQL comments, and commit history are in **Spanish**; match that style.
- `.env` and `src/FileModule/credenciales/credentials.json` (real GCP service-account key pointed to by `GOOGLE_APPLICATION_CREDENTIALS`) exist on disk and are gitignored/dockerignored — do not commit, delete, or rotate them.
- VS Code runs Pylance in `strict` mode (`.vscode/settings.json`); third-party stubs are silenced inline with `# type: ignore` — match that style rather than adding typechecker config.
