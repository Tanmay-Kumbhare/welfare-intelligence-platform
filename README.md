# VidyaSetu Welfare Intelligence Platform

VidyaSetu helps citizens explore welfare schemes, maintain a profile, check eligibility, manage supporting documents, and ask questions through a multilingual assistant. Eligibility decisions are evaluated by deterministic rules and include explanations. AI services can help retrieve or extract information, but they do not decide eligibility.

## Project status

- The application is a React/Vite frontend and a FastAPI backend backed by PostgreSQL with `pgvector`; Redis is optional for local development.
- The database includes scheme curation, manual source ingestion and review, citizen document upload/OCR, profile facts, eligibility assessments, recommendations, and the RAG assistant.
- Seed files contain development catalogue data. Treat scheme details and provenance as unverified until an administrator checks the official source and publishes the reviewed information. There is no scheduled government-site crawler or external application submission.
- Read [PROJECT_STATE.md](PROJECT_STATE.md) for current implementation notes and limitations. It is the project’s detailed status record.

## Repository layout

```text
backend/       FastAPI app, Alembic migrations, seed data, scripts, tests
frontend/      React app, pages, components, API client
docs/          Team logbook and project report deliverables
README.md      Setup and contributor guide
AGENTS.md      Repository-specific agent and contribution invariants
PROJECT_STATE.md  Detailed implementation status and historical checkpoints
```

## Requirements

- Python 3.11 or newer
- Node.js 20.19+ or 22.12+ (required by the current Vite version) and npm
- PostgreSQL with the `pgvector` extension; Docker Compose is provided for local use
- Redis is optional; the backend can bypass cache when Redis is unavailable

## Local setup (Windows PowerShell)

Run commands from the repository root unless a command changes directory.

1. Start local services:

   ```powershell
   docker compose up -d db redis
   ```

2. Configure the backend:

   ```powershell
   cd backend
   python -m venv .venv
   .\.venv\Scripts\Activate.ps1
   pip install -r requirements.txt
   Copy-Item .env.example .env
   ```

   The example file uses the local Compose database. Keep secrets in the ignored `backend/.env`; do not commit it. Set OAuth and AI provider credentials only when you need those integrations.

3. Create/update the schema and load development data:

   ```powershell
   alembic upgrade head
   $env:PYTHONPATH = "."
   python scripts/seed.py
   python scripts/seed_forms.py
   ```

   Seeds are intended for development. Do not use them to represent verified official scheme data.

4. Start the API in the backend terminal:

   ```powershell
   python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
   ```

5. In a second terminal, start the frontend:

   ```powershell
   cd frontend
   npm install
   npm run dev
   ```

Open <http://localhost:5173>. The Vite server proxies `/api` to `http://127.0.0.1:8000`, so leave `VITE_API_URL` unset for the standard local setup. API docs are at <http://localhost:8000/docs>; health is at <http://localhost:8000/health>.

The root launcher `run.bat` is also available on Windows. Review its actions before using it in an environment with an existing database.

## Configuration and deployments

Backend configuration is documented inline in [backend/.env.example](backend/.env.example). Common settings include:

- `DATABASE_URL`: PostgreSQL URL using the async driver, normally `postgresql+asyncpg://...`.
- `CORS_ORIGINS`: comma-separated exact browser origins, without trailing slashes.
- `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, `GOOGLE_REDIRECT_URI`: optional OAuth settings. Register the frontend origin as an authorized JavaScript origin and the exact callback URL used by the configured flow as an authorized redirect URI.
- `AUTH_SECRET_KEY`, `DOCUMENT_ENCRYPTION_KEY`, `DATA_ENCRYPTION_KEY`: production secrets; configure these in the hosting provider’s secret manager, never in Git.
- `GOOGLE_API_KEY` / `GROQ_API_KEY`: optional assistant/translation providers.

For a separate frontend and backend deployment, set the frontend build variable `VITE_API_URL` to the backend API base ending in `/api/v1`, and include the frontend’s exact origin in backend `CORS_ORIGINS`. Configure OAuth callback URLs to match the callback implementation and deployment origin. `render.yaml` documents the Render blueprint; `frontend/vercel.json` configures SPA routing for Vercel. Hosting dashboards remain the source of truth for deployed environment values and service health.

The backend root `/` returns a small JSON service response, `/health` is the health endpoint, `/docs` is interactive API documentation, and `/api/v1` is the API base. The backend root is not the citizen-facing website.

## Database changes and scripts

Migrations are additive and live in `backend/alembic/versions/`. Apply them with `alembic upgrade head` from `backend/`. Never rewrite an applied migration; create a new migration with a working downgrade. Check the actual migration graph with `alembic heads` and `alembic current` rather than relying on a hard-coded revision number in old notes.

Useful scripts in `backend/scripts/` include scheme/form seeding and `sync_rag.py` for refreshing the assistant’s indexed content. Review script help/source and target database before running any data-changing command.

## Contributor workflow

- Start from `main`, create a focused feature branch, and open a pull request for shared changes.
- Read [AGENTS.md](AGENTS.md) and [PROJECT_STATE.md](PROJECT_STATE.md) before changing behavior. Follow their data integrity, privacy, eligibility, and provenance invariants.
- Do not commit `.env` files, credentials, local databases, virtual environments, `node_modules`, build output, caches, or citizen documents.
- Before merging, run the relevant checks for changed code. Common commands are `npm run lint`, `npm test`, and `npm run build` in `frontend/`; and the applicable `pytest` suite from `backend/` with an isolated test database configured. CI is defined in `.github/workflows/ci.yml`.

## Documentation map

- [PROJECT_STATE.md](PROJECT_STATE.md) — detailed implementation status, known limitations, API notes, and dated checkpoints.
- [RAG_CHATBOT_ARCHITECTURE.md](RAG_CHATBOT_ARCHITECTURE.md) — assistant retrieval, indexing, and provider design.
- [OCR_AUTOFILL_SPEC.md](OCR_AUTOFILL_SPEC.md) — OCR profile-prefill design and implementation notes.
- [MAHARASHTRA_SOURCE_REGISTRY.md](MAHARASHTRA_SOURCE_REGISTRY.md) — historical source inventory; re-verify URLs before use.
- [SOURCE_RESOURCE_SCHEMA_DESIGN.md](SOURCE_RESOURCE_SCHEMA_DESIGN.md) — historical schema design notes; the implemented schema is defined by current models and migrations.
- [ADMIN_PANEL_AUDIT.md](ADMIN_PANEL_AUDIT.md) — historical audit snapshot; check current code and `PROJECT_STATE.md` for present behavior.
- `docs/` — student project deliverables, not operational setup instructions.
