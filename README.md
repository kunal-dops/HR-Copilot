# HR Policy Knowledge Portal

A secure, single-purpose web application that lets administrators upload HR policy
documents (PDF / DOCX / TXT) and exposes a chatbot that answers questions strictly
from the indexed corpus, with source citations.

The product replaces the previous multi-module HR application. Leave management,
laptop reimbursement, FAME scoring, and ticketing have been removed; the only
remaining surfaces are **admin authentication**, **document management**, **chat**,
and **activity logs**.

---

## Architecture

```
amrita-ai-hr-copilot/
├── backend/
│   ├── auth/                       # Cookie-based auth, RBAC, password reset, lockout
│   ├── api/                        # APIRouter aggregator
│   ├── core/                       # config, db, storage, middleware, bootstrap
│   ├── modules/
│   │   ├── admin/                  # dashboard stats, users, audit-log read
│   │   ├── audit/                  # audit-log model and write helpers
│   │   ├── chat/                   # rate-limited public RAG chat endpoint
│   │   └── documents/              # upload, list, download, reprocess, delete
│   ├── rag/                        # chunker, FAISS singleton, hybrid retrieval
│   ├── services/                   # LLM providers (mock / OpenAI / Ollama)
│   ├── alembic/                    # migrations
│   ├── tests/                      # auth + admin + upload + chat tests
│   ├── main.py                     # FastAPI app factory
│   └── requirements.txt
├── frontend/
│   ├── index.html                  # PUBLIC landing page (no auth)
│   ├── chat.html                   # PUBLIC chatbot (no auth)
│   ├── admin/
│   │   ├── login.html              # admin sign-in + forgot-password
│   │   └── dashboard.html          # admin SPA (Dashboard / Documents / Upload / Activity / Settings)
│   ├── app.js                      # client logic (no innerHTML; CSRF aware)
│   └── styles.css
└── README.md
```

### Backend stack

- **FastAPI** + Starlette
- **SQLAlchemy 2.x** + Alembic
- **SQLite** by default (file at `hr_portal.db`); Postgres-ready (`HR_DATABASE_URL`)
- **bcrypt** password hashing; **JWT** session tokens delivered as `HttpOnly`
  cookies; **double-submit CSRF** token for state-changing requests
- **slowapi** rate limits on login (10/min), password reset (5/min), chat (30/min)
- **FAISS** for dense retrieval (`all-MiniLM-L6-v2`, 384-dim, IP)
- **rank-bm25** for sparse retrieval; results fused with RRF
- **pdfplumber** / **python-docx** for text extraction

### Frontend stack

- Vanilla HTML/CSS/JS — no build step.
- Strict Content-Security-Policy (`script-src 'self'`).
- All user/server-supplied content rendered via `textContent` and DOM helpers;
  no `innerHTML` write paths.

---

## Quick start

### 1. Install dependencies

```powershell
python -m venv .venv
.\.venv\Scripts\activate
pip install -r backend/requirements.txt
```

### 2. Apply migrations

```powershell
alembic -c backend/alembic.ini upgrade head
```

The migration creates auth tables (with lockout / password-reset support),
documents, document_chunks, and audit_logs.

### 3. Run the API

```powershell
uvicorn backend.main:app --reload
```

On startup the application seeds two RBAC roles (`Admin`, `Employee`),
all permissions, and a seed admin user with the credentials from
`HR_SEED_ADMIN_EMAIL` / `HR_SEED_ADMIN_PASSWORD` (defaults `admin@example.com`
/ `ChangeMe!1234`).

Swagger lives at `http://localhost:8000/docs`.

The application exposes **two independent surfaces** sharing one document store:

| Surface | URL | Auth |
| --- | --- | --- |
| Public landing page | <http://localhost:8000/> | none |
| Public chatbot (with saved history) | <http://localhost:8000/chat> | none |
| Admin sign-in | <http://localhost:8000/admin/login> | — |
| Admin dashboard | <http://localhost:8000/admin/dashboard> | **ADMIN only** |
| Admin documents / upload | `/admin/documents`, `/admin/upload` | **ADMIN only** |
| Admin chat monitoring | <http://localhost:8000/admin/chat-history> | **ADMIN only** |
| Admin activity / settings | `/admin/activity`, `/admin/settings` | **ADMIN only** |

Only `/admin/*` pages and the admin APIs (`/api/v1/documents`, `/api/v1/admin/*`)
require authentication. The chatbot, RAG retrieval, conversation history
(`/api/v1/chat/*`) are open to everyone. Public conversations are persisted per
browser (via a `client_id` capability token) so visitors keep their history
across refreshes — no login required. Admins can review every conversation under
**Chat History**.

The public top nav and footer both expose an **Admin** link to `/admin/login`.

### 4. Use the chatbot (no login)

Open <http://localhost:8000/chat> and start asking HR policy questions
immediately — no account needed.

### 5. Manage the knowledge base (admin)

Open <http://localhost:8000/admin/login>, sign in with the seed credentials,
and upload one of the sample policies in `docs/` to populate the index. Public
visitors can then query those documents from `/chat`.

---

## Environment configuration

All settings are read via the `HR_` prefix.

| Variable                       | Default                                         | Notes                                                       |
| ------------------------------ | ----------------------------------------------- | ----------------------------------------------------------- |
| `HR_ENVIRONMENT`               | `local`                                         | `local` / `test` / `staging` / `production`                 |
| `HR_SECRET_KEY`                | `change-me-in-non-local-environments`           | **Must** be set for staging / production                    |
| `HR_DATABASE_URL`              | `sqlite:///hr_portal.db`                        | Any SQLAlchemy URL                                          |
| `HR_FAISS_INDEX_PATH`          | `var/faiss`                                     | FAISS index + chunk metadata storage                        |
| `HR_DOCUMENTS_STORAGE_PATH`    | `var/documents`                                 | Original binaries (content-addressed by sha256)             |
| `HR_LLM_PROVIDER`              | `mock`                                          | `mock`, `openai`, or `ollama`                               |
| `HR_OPENAI_API_KEY`            |                                                 | Required when `HR_LLM_PROVIDER=openai`                      |
| `HR_OPENAI_MODEL`              | `gpt-4o-mini`                                   |                                                             |
| `HR_OLLAMA_API_URL`            | `http://localhost:11434`                        |                                                             |
| `HR_OLLAMA_MODEL`              | `llama3`                                        |                                                             |
| `HR_SEED_ADMIN_EMAIL`          | `admin@example.com`                             | Seed admin user identity                                    |
| `HR_SEED_ADMIN_PASSWORD`       | `ChangeMe!1234`                                 | **Must** be customised for staging / production             |
| `HR_ACCESS_TOKEN_EXPIRE_MINUTES` | `60`                                          |                                                             |
| `HR_REFRESH_TOKEN_EXPIRE_DAYS` | `7`                                             |                                                             |
| `HR_CORS_ORIGINS`              | `http://localhost:8000`, `http://127.0.0.1:8000` | JSON list when set via env                                  |

---

## API surface

```
POST   /api/v1/auth/login                  - email + password → cookies + CSRF
POST   /api/v1/auth/logout                 - clear cookies (CSRF required)
POST   /api/v1/auth/refresh                - rotate session via refresh cookie
GET    /api/v1/auth/me                     - current user
POST   /api/v1/auth/change-password        - rotate password (CSRF)
POST   /api/v1/auth/forgot-password        - request reset token
POST   /api/v1/auth/reset-password         - consume reset token

GET    /api/v1/documents                   - list / search / paginate
POST   /api/v1/documents                   - multi-file upload, MIME-sniffed
GET    /api/v1/documents/{id}              - fetch metadata
GET    /api/v1/documents/{id}/download     - stream original bytes
POST   /api/v1/documents/{id}/reprocess    - re-extract & re-embed
DELETE /api/v1/documents/{id}              - delete + remove from vector store

GET    /api/v1/admin/dashboard/stats       - count cards for the dashboard
GET    /api/v1/admin/users                 - paginated user list
GET    /api/v1/admin/audit-logs            - paginated event log

POST   /api/v1/chat/query                  - public, rate-limited (30/min/IP)

GET    /api/v1/health                      - liveness
GET    /api/v1/health/ready                - readiness (db + redis)
```

---

## Tests

```powershell
pytest backend/tests -x
```

The default suite verifies: cookie login + CSRF logout, lockout after 5 failed
attempts, employee accounts being denied admin routes, anonymous chat answering
with the explicit no-context refusal, end-to-end upload → list → download →
duplicate-detection → delete, and the full password reset flow.

---

## Security posture

- JWT tokens are **never accessible to JavaScript** — they live in `HttpOnly`
  cookies. The session cookies are `Secure` + `SameSite=Lax` in staging /
  production.
- A separate, **JavaScript-readable** CSRF token cookie is required to be
  echoed in `X-CSRF-Token` for any state-changing request.
- `SecurityHeadersMiddleware` ships strict CSP, `X-Content-Type-Options`,
  `X-Frame-Options`, `Referrer-Policy`, `Permissions-Policy`, and HSTS over
  HTTPS.
- Upload pipeline enforces MIME sniffing, content-type cross-check, sha256
  dedup, size cap (25 MB / file, ≤ 10 files / request), and a strict filename
  pattern.
- Five failed logins within 15 minutes lock the account.
- Refresh tokens rotate on every use and the entire chain is revoked on
  reuse-detection or password change.
- Chat input is sandwiched with the system prompt and stripped of common
  prompt-injection phrasings before being sent to the LLM.

---

## Limitations / known follow-ups

- The mock LLM provider returns a verbatim excerpt of the strongest matching
  chunk rather than a synthesised answer. Wire in OpenAI / Ollama for natural
  language.
- Password reset emails are *not* delivered — `/forgot-password` returns the
  token directly in non-production environments via the `debug_token` field;
  add an SMTP / SES / Resend integration before production.
- The vector store is a single-process FAISS singleton. For horizontal scale
  switch to a hosted vector DB or front the existing one with a shared volume
  + read-replicas.
- Legacy `.doc` (binary Word 97) format is not supported. Convert to `.docx`.
