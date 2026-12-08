# AI Email Personal Assistant

A Python-based proof-of-concept personal email assistant that processes emails, analyzes them with an AI agent, and converts the results into a structured daily digest covering priorities, action items, deadlines, and upcoming events.

## Overview

This project processes messages from the authorized Gmail inbox through an
end-to-end email triage workflow:

- retrieve messages from the Gmail inbox
- validate the message structure with Pydantic models
- analyze each email with an AI agent
- extract important updates, decisions, deadlines, and follow-ups
- aggregate all insights into a single daily report
- expose the results through a FastAPI backend and a Streamlit dashboard

The goal is to help a user quickly understand what matters most in their inbox without reading every message manually.

## Key Features

- Email payload validation using Pydantic models
- AI-driven classification and summarization of each message
- Extraction of:
  - brief summaries
  - importance flags
  - priority levels (low, medium, high)
  - action items
  - deadlines
  - events and scheduled reminders
- Daily report aggregation across multiple emails
- FastAPI endpoints for JSON and streaming responses
- Streamlit dashboard for viewing the generated report
- Gmail API integration as the application's email source
- SQLite persistence for email analysis results and processing history

## AI model configuration

The app supports Ollama and NVIDIA NIM through Microsoft Agent Framework. The
default provider remains Ollama. Set `AI_PROVIDER=nvidia` to use NVIDIA NIM;
the NVIDIA model defaults to `moonshotai/kimi-k3.1-pro` and the base URL defaults
to `https://integrate.api.nvidia.com/v1`. NIM requires `NVIDIA_API_KEY`; optional
settings are `NVIDIA_MODEL`, `NVIDIA_BASE_URL`, and `NVIDIA_TIMEOUT` (120
seconds by default). Invalid provider settings fail startup or CLI
initialization instead of silently falling back to defaults.

For Ollama, the model defaults to `llama3.1:8b`; set `OLLAMA_MODEL` to use a
different non-empty Ollama model tag. `OLLAMA_HOST` defaults to
`http://localhost:11434` and `OLLAMA_TIMEOUT` defaults to 120 seconds.

Ollama runs locally by default. NVIDIA NIM sends email content to NVIDIA's
inference endpoint. Use only a trusted endpoint and keep `NVIDIA_API_KEY` in a
secret store or an uncommitted `.env` file. Dependencies are pinned in
`requirements.txt`.

To use Ollama in PowerShell, pull the configured model before starting:

```powershell
$env:AI_PROVIDER = "ollama"
$env:OLLAMA_MODEL = "llama3.1:8b"
$env:OLLAMA_HOST = "http://localhost:11434"
$env:OLLAMA_TIMEOUT = "120"
ollama pull $env:OLLAMA_MODEL
```

To use NVIDIA NIM, configure the provider and API key in `.env`:

```text
AI_PROVIDER=nvidia
NVIDIA_API_KEY=<your NVIDIA API key>
NVIDIA_MODEL=moonshotai/kimi-k3.1-pro
NVIDIA_BASE_URL=https://integrate.api.nvidia.com/v1
NVIDIA_TIMEOUT=120
```

The Kimi NIM catalog lists structured output as supported, but its published
model API schema does not document the `response_format` field used by this
application. Verify structured email output with the live endpoint before
relying on NIM in production.

## Date and time interpretation

The report keeps the original `deadline` and `event` strings for existing API
consumers and adds structured date details alongside them. Structured values
include the source phrase, matching email evidence, resolution status, and
either an ISO calendar date or an ISO timezone-aware datetime. Relative
phrases are resolved from the email's received timestamp converted to
`Asia/Kolkata` (Gmail timestamps are UTC; naive timestamps are treated as UTC).
Only ISO dates, named dates with a year, relative day phrases, and weekday
phrases are normalized; ambiguous phrases such as `next week`, numeric dates
with unclear ordering, or dates without a year remain unresolved/ambiguous
rather than being guessed.

Existing saved date strings are retained. The structured-date migration
backfills them with unresolved references (without inventing dates or
evidence); newly processed emails include normalized values when the phrase
and its evidence can be matched to the source message. Apply schema changes
with `alembic upgrade head`.

## Tech Stack

- Python
- FastAPI
- Uvicorn
- Streamlit
- Pydantic
- Google Gmail API
- Agent Framework
- Ollama and NVIDIA NIM LLM support
- Python-dotenv
- SQLite, SQLAlchemy, and Alembic
- BeautifulSoup
- Pytest

## Project Structure

```text
Email Personal Assistant POC/
├── app/                  # API, authentication, persistence, and workflows
├── UI/                   # Streamlit dashboard
├── data/                 # Local SQLite database and legacy sample data
├── migrations/           # Alembic schema migrations
├── tests/
├── .streamlit/           # Streamlit config and safe secrets template
├── .gitignore
├── Readme.md
├── requirements.txt
└── run.py
```

## Workflow

```text
Gmail inbox
        ↓
Email validation (Pydantic)
        ↓
AI analysis with Agent Framework + the configured model provider
        ↓
Structured email analysis
        ↓
Daily report aggregation
        ↓
FastAPI API + Streamlit dashboard
```

## Prerequisites

Before running the project:

- Python 3.10 or newer
- Ollama installed and running locally when `AI_PROVIDER=ollama`
- An NVIDIA API key when `AI_PROVIDER=nvidia`
- Clerk Google OAuth configuration for per-user Gmail access in web mode
- Google OAuth client credentials only if enabling direct local OAuth

Configure one supported AI provider. Ollama must be installed and running
locally when using the default `AI_PROVIDER=ollama`. NVIDIA NIM requires
`NVIDIA_API_KEY` and network access to the configured endpoint. See
[AI model configuration](#ai-model-configuration) for setup instructions.

## Setup

### 1. Create and activate a virtual environment

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
```

### 2. Install dependencies

```powershell
pip install -r requirements-dev.txt
```

### 3. Optional: configure direct Gmail OAuth for local development

The web app in Clerk mode uses the signed-in user's Google account connected
through Clerk; it does not need these files. To use the separate
interactive/local Gmail flow, explicitly enable it only in unauthenticated
development:

Place your Gmail OAuth client credentials in:

```text
credentials.json
```

Set the following in `.env` before running the API or direct pipeline:

```text
APP_ENV=development
AUTH_MODE=development
GMAIL_LOCAL_OAUTH_ENABLED=true
```

The first local run prompts for Google sign-in and creates `token.json`.
Local OAuth is disabled by default and startup/configuration rejects enabling
it in Clerk or production mode.

## Run the Application

### Option 1: Start the full local stack

```powershell
python run.py
```

This starts:

- the FastAPI backend
- the Streamlit frontend

### Option 2: Run the API only

```powershell
python -m uvicorn app.main:app --reload
```

Open the API docs at:

```text
http://127.0.0.1:8000/docs
```

### Option 3: Run the Streamlit dashboard only

```powershell
python -m streamlit run UI/streamlit_app.py
```

### Clerk authentication for web mode

For Clerk mode, configure a Clerk OAuth application for OpenID Connect. Copy
`.streamlit/secrets.toml.example` to `.streamlit/secrets.toml`, replace the
placeholder values, and register the redirect URI with the Clerk OAuth
application. The client secret stays server-side; only the ID token is exposed
to the Streamlit Python process. Never commit `.streamlit/secrets.toml`.

Set `APP_ENV=production` and `AUTH_MODE=clerk` for both the Streamlit and
FastAPI processes. Configure `CLERK_ISSUER` and `CLERK_JWKS_URL` from the
Clerk discovery document, set `CLERK_AUDIENCE` to the Clerk OAuth application's
client ID, and set `CLERK_AUTHORIZED_PARTIES` to the deployed app origins as a
JSON array. Set `CLERK_SECRET_KEY` only in the FastAPI server environment.
Set `API_BASE_URL` to the HTTPS API origin reachable from the Streamlit server,
and set `API_TRUSTED_HOSTS` to a JSON array containing the exact hostnames sent
in the FastAPI `Host` header (for example `["api.example.com"]`). Production
startup fails if either setting is missing, if the API URL is not HTTPS, or if
the host list contains a wildcard, port, or URL path.
Set `CLERK_USER_PROFILE_URL` to the `/user` Account Portal URL shown in the
Clerk Dashboard, and set `CLERK_STREAMLIT_RETURN_URL` to the Streamlit root
URL; it must use one of the authorized-party origins. Register the deployed
HTTPS Streamlit redirect URI with the Clerk OAuth application. Never commit
`.streamlit/secrets.toml`.
For local development only, an `http://localhost` Streamlit origin is allowed;
production URLs must use HTTPS.

In Clerk mode the dashboard requires sign-in, forwards the server-held ID token
to FastAPI as a bearer token, and signs the user out if the token expires or
FastAPI rejects it. Development mode keeps the existing unauthenticated local
workflow.

To enable Gmail, configure Clerk's Google social connection with the
`https://www.googleapis.com/auth/gmail.readonly` scope and register Clerk's
Google callback in the Google OAuth client. Users connect Google through the
Clerk Account Portal. The API retrieves the signed-in user's current token from
Clerk for each report request; the token is not returned to Streamlit or
persisted by this application. Keep the Clerk backend key, OIDC client secret,
and cookie secret in server-side secret stores. Google sign-up can be disabled
in Clerk if Google is only for Gmail access.

### Production transport and browser security

For a public deployment, use HTTPS and expose only the Streamlit UI publicly.
Keep the API private behind a trusted proxy, set `API_BASE_URL` to its HTTPS
origin, and set `API_TRUSTED_HOSTS` to its exact hostnames. The API uses bearer
tokens for server-to-server calls; do not enable wildcard CORS or cookie-based
API authentication.

Configure Streamlit's CORS allowlist and allowed hosts for the exact public UI
origin, while keeping CORS and XSRF protection enabled:

```powershell
$env:STREAMLIT_SERVER_CORS_ALLOWED_ORIGINS = "https://app.example.com"
$env:STREAMLIT_SERVER_ENABLE_CORS = "true"
$env:STREAMLIT_SERVER_ENABLE_XSRF_PROTECTION = "true"
$env:STREAMLIT_SERVER_XSRF_COOKIE_SAME_SITE = "lax"
$env:STREAMLIT_SERVER_ALLOWED_HOSTS = "app.example.com"
```

Use a persistent high-entropy `[auth].cookie_secret`, set the OIDC redirect URI
to `<CLERK_STREAMLIT_RETURN_URL>/oauth2callback`, and register that URL with
Clerk. Configure the TLS proxy to preserve WebSocket upgrades and protect
authentication cookies with `Secure`; trust forwarded headers only from the
proxy's known IP addresses. Verify callback, HTTPS, host validation, and cookie
behavior in the deployed environment before allowing public access.

### Deploy the Streamlit UI on Render

Create a Render Web Service from this repository's `main` branch, using
`UI/streamlit_app.py` as the entrypoint. Set the build command to
`pip install -r requirements.txt` and the start command to:

```sh
cp /etc/secrets/secrets.toml .streamlit/secrets.toml && streamlit run UI/streamlit_app.py --server.address 0.0.0.0 --server.port $PORT
```

In Render **Environment → Secret Files**, create `secrets.toml` with the
production settings below. Render mounts it at `/etc/secrets/secrets.toml`; the
start command copies it into Streamlit's expected location. The UI loads these
settings from `st.secrets`; the API's own settings remain Vercel environment
variables.

The current exact CORS origin and allowed host are configured for
`https://ai-based-email-personal-assistant.onrender.com` in
`.streamlit/config.toml`. If Render assigns a different service URL, update
that file to the exact origin and hostname, and update the Clerk URLs below.

```toml
APP_ENV = "production"
AUTH_MODE = "clerk"
API_BASE_URL = "https://<your-vercel-api-host>"
API_TRUSTED_HOSTS = ["<your-vercel-api-host>"]
CLERK_ISSUER = "https://<your-clerk-issuer>"
CLERK_JWKS_URL = "https://<your-clerk-jwks-url>"
CLERK_AUDIENCE = "<your-clerk-oauth-client-id>"
CLERK_AUTHORIZED_PARTIES = ["https://ai-based-email-personal-assistant.onrender.com"]
CLERK_USER_PROFILE_URL = "https://<your-clerk-account-portal>/user"
CLERK_STREAMLIT_RETURN_URL = "https://ai-based-email-personal-assistant.onrender.com"

[auth]
redirect_uri = "https://ai-based-email-personal-assistant.onrender.com/oauth2callback"
cookie_secret = "<persistent-random-secret-at-least-32-bytes>"
expose_tokens = ["id"]

[auth.clerk]
client_id = "<your-clerk-oauth-client-id>"
client_secret = "<your-clerk-oauth-client-secret>"
server_metadata_url = "https://<your-clerk-issuer>/.well-known/openid-configuration"
client_kwargs = { prompt = "login" }
```

Keep the Clerk client secret and cookie secret in Render Secret Files, not in
the repository. The frontend can be deployed before the API; report and Gmail
requests will work after `API_BASE_URL` points to the deployed Vercel API.

### Deploy the FastAPI API on Vercel

Vercel deploys the FastAPI application as Python Functions; it does not run the
Streamlit server or the combined local supervisor in `run.py`. Deploy this
repository root as the API project, then host `UI/streamlit_app.py` separately
(for example, on Streamlit Community Cloud or another persistent Streamlit
host). Set the UI host's `API_BASE_URL` to the Vercel API origin.

Before deploying:

1. Create a PostgreSQL database with a pooled connection URL and configure
   `DATABASE_URL`. Production startup rejects SQLite because a Vercel function's
   local filesystem is not persistent.
2. Select an inference provider reachable from the Vercel function. For Ollama,
   provide `OLLAMA_HOST` for a trusted remote server; the default `localhost`
   value points inside the function and will not work. For NVIDIA NIM, set
   `AI_PROVIDER=nvidia` and provide `NVIDIA_API_KEY`. Email content is sent to
   the configured inference endpoint.
3. Set the Vercel project's Python version to 3.12 (the repository's
   `.python-version` does this) and deploy from the repository root. Vercel
   detects the FastAPI instance in `app/main.py`; `vercel.json` excludes local
   data, UI, tests, and migration files from the function bundle.
4. Apply migrations once, before the first production request. Run
   `alembic upgrade head` from a trusted environment with the same
   `DATABASE_URL`; do not run migrations from function startup.
5. Add these Vercel environment variables for Production:

   - `APP_ENV=production`
   - `AUTH_MODE=clerk`
   - `DATABASE_URL` (PostgreSQL pooled URL)
   - `AI_PROVIDER`
   - For Ollama: `OLLAMA_HOST`, `OLLAMA_MODEL`, and `OLLAMA_TIMEOUT`
   - For NVIDIA NIM: `NVIDIA_API_KEY`, `NVIDIA_MODEL`, `NVIDIA_BASE_URL`, and
     `NVIDIA_TIMEOUT`
   - `CLERK_SECRET_KEY`, `CLERK_ISSUER`, `CLERK_JWKS_URL`, and
     `CLERK_AUDIENCE`
   - `CLERK_AUTHORIZED_PARTIES` as a JSON array containing the Streamlit UI
     origin(s)
   - `CLERK_USER_PROFILE_URL` and `CLERK_STREAMLIT_RETURN_URL` for the
     separately hosted Streamlit UI
   - `API_BASE_URL` set to the Vercel API HTTPS origin and `API_TRUSTED_HOSTS`
     as a JSON array containing its exact hostname(s)

   Store secrets using Vercel's encrypted environment variables. Do not put
   credentials in `vercel.json` or source control. Add the Streamlit UI's
   `/oauth2callback` URL to the Clerk OIDC application's redirect URLs and
   configure the UI's OIDC secret and cookie secret on its host.

The report routes still require a valid Clerk bearer token; deploying on Vercel
does not make them public. The API hostname must be included exactly in
`API_TRUSTED_HOSTS`. Vercel function duration limits also apply to report
generation and SSE streaming, so test with realistic mailbox sizes and model
latency before launch. If a normal report can exceed the function limit, reduce
the per-request email limit or host the API on a persistent service instead.

### Option 4: Run the report pipeline directly

```powershell
python -m app.run_pipeline
```

This loads the configured emails and prints a daily summary in the terminal.
Direct Gmail OAuth through this local pipeline also requires
`GMAIL_LOCAL_OAUTH_ENABLED=true` with `APP_ENV=development` and
`AUTH_MODE=development`.

## API Endpoints

The FastAPI service exposes the following routes:

```text
GET /
GET /gmail/authorization
DELETE /gmail/authorization
GET /daily-report
GET /daily-report/stream
```



## Reliability and failure handling

Clerk-mode web requests use the authenticated user's transient access token;
the application does not persist those tokens. The separate interactive local
OAuth path requires `GMAIL_LOCAL_OAUTH_ENABLED=true` in development, uses
`credentials.json`, and stores its local grant in `token.json`. Keep both files
out of source control and reauthorize if local credentials can no longer be
refreshed.

- Email analyses are validated against the `EmailAnalysis` Pydantic model and
  checked to ensure the returned email ID matches the input.
- Model-provider/MAF framework failures are retried at most twice after the initial
  request, with exponential backoff. Invalid or missing structured output is
  rejected without retrying.
- Gmail read requests retry transient network errors, HTTP 429 rate limits, and
  HTTP 5xx responses at most twice after the initial request. Authentication
  failures and malformed messages fail immediately with a `GmailClientError`.
- `GET /daily-report` is fail-fast: if any email analysis fails, it returns
  HTTP 500 and does not return the analyses completed earlier in that request.
- `GET /daily-report/stream` continues after an individual email analysis
  failure, emits an `email_error` event for that email, and finishes with a
  `completed` event whose `status` is `partial` and whose `successful` and
  `failed` counts describe the run. Its report contains only successful
  analyses. Source-loading, persistence, or unexpected workflow failures are
  request-level errors, not partial reports.
- Both endpoints return a successful empty report when Gmail returns no
  messages. Each email is processed at most once per request.
- Up to three email analyses run concurrently. This can reduce inbox wait time,
  but does not reduce total model work. Streaming progress/results are emitted
  as work completes; the generated report retains the original email order.
  Increase the limit in `app/workflows/email_report.py` only after checking the
  configured model provider's rate limits.
- Application logs record processing stages, counts, durations, and error
  categories; they avoid email content, credentials, and unnecessary personal
  data.

Run the test suite with:

```powershell
python -m pytest
```

The opt-in Ollama email-analysis evaluation uses a small set in
[`tests/fixtures/email_analysis_eval.json`](./tests/fixtures/email_analysis_eval.json)
as a small golden set. It checks summary evidence, priority, expected action
items and their deadlines, standalone deadlines and events, and normalized
dates/times. Exact counts detect extractions beyond the expected set;
case-specific forbidden terms catch known unsupported actions, dates, and
events. Cases cover independent requests, relative and explicit date-only
deadlines, a timed event, an urgent outage, informational mail, a completed
past action, and a quoted prompt-injection attempt. The evaluation is skipped
during normal test runs; set the opt-in flag after starting Ollama and pulling
`OLLAMA_MODEL`:

```powershell
$env:AI_PROVIDER = "ollama"
$env:RUN_OLLAMA_EVAL = "1"
python -m pytest tests/test_ollama_action_extraction.py tests/test_ollama_output_quality.py
```

This is a regression check, not a statistical quality score or a guarantee
against hallucinations or prompt injection.

## Persistent storage and deduplication

The application uses SQLite locally by default. Its database file is
`data/email_assistant.db`; override this location with `SQLITE_DATABASE_PATH`.
For production, set `DATABASE_URL` to a PostgreSQL connection URL. The
application uses PostgreSQL's native upsert support in production.

Apply the schema migration once before starting the app, and set a stable key
for the mailbox in local development:

```powershell
$env:SQLITE_DATABASE_PATH = "data/email_assistant.db"
$env:MAILBOX_KEY = "my-gmail-account"
.\.venv\Scripts\alembic.exe upgrade head
python run.py
```

In local development, use a distinct, stable `MAILBOX_KEY` for each Gmail
account. In Clerk mode, the application derives the mailbox key from the
verified Clerk subject; do not set a shared production `MAILBOX_KEY`. Emails
are deduplicated by `(mailbox, source message ID)`. The database stores sender,
subject, received time, processing status, analysis, tasks, and run/attempt
history; it does not store email bodies or raw error messages. Processed
analyses are reused on later runs. Pending or failed emails can be processed
again, and checkpoints left in `processing` for more than ten minutes are
recovered as pending.

The initial migration is in `migrations/versions`. Back up the SQLite database
file locally, or configure backups for the production PostgreSQL provider, to
preserve processing history. Daily report history contains only actionable
highlights and is retained for the latest seven UTC calendar days. Expired
history and saved analyses/tasks are purged when report or history endpoints
are accessed; email checkpoints are reset to pending when their analysis is
removed. Older history is not backfilled automatically. Sign-out, Google
disconnection, or deleting a Clerk account does not erase retained mailbox
records. The application does not store Clerk/Google credentials; protect the
SQLite file and backups with deployment-managed access controls and
encryption-at-rest.

## Gmail Inbox

Clerk mode retrieves mail for the signed-in user's connected Google account.
Direct local Gmail OAuth is optional and requires the development-only settings
above. Gmail retrieval follows pagination until all matching Inbox messages
have been loaded; it excludes spam and trash, and does not include archived
messages. The legacy `data/sample_emails.json` is not used by the active
pipeline.

Both report endpoints accept an optional UTC calendar date to process only
messages received on that date:

```text
/daily-report?date=YYYY-MM-DD
/daily-report/stream?date=YYYY-MM-DD
```

When omitted, the endpoints process the selected source without a date filter.
The Streamlit daily report supplies the current UTC date. Gmail retrieval
follows all result pages for the selected query; it has no default total
message limit.
