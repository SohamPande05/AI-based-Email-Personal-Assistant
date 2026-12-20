# AI Email Personal Assistant

A local Gmail assistant that analyzes daily messages and displays saved
summaries, priorities, action items, deadlines, and events.

## How it works

- FastAPI serves the HTML/CSS/JavaScript dashboard and its API from the same
  origin at `http://127.0.0.1:8000/`.
- The FastAPI backend checks today's Gmail messages (UTC) immediately, then
  every 30 minutes when local Gmail OAuth is enabled.
- Saved analyses are reused; failed or interrupted messages can be retried on a
  later poll.
- Transient Gmail and model errors, including invalid structured output, use
  bounded retries before a later poll retries the message.
- The dashboard reads saved analyses when opened. Its **Refresh inbox** button
  fetches Gmail and analyzes the selected UTC day on demand.
- Clerk-managed Gmail access is fetched on demand; the periodic background
  worker runs only when local Gmail OAuth is enabled.
- Analysis runs only while the backend is running and the computer is awake.
  `python run.py` starts the web application; closing it stops both the
  dashboard and API. To leave the dashboard closed while polling continues,
  run the backend separately.

## Requirements

- Python 3.12
- NVIDIA NIM API key
- Google OAuth desktop-app credentials for local Gmail access

## Setup

In PowerShell, from the project directory:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements-dev.txt
python -m alembic upgrade head
```

For local Gmail access, place the Google OAuth client file at
`credentials.json` in the project root and add these settings to `.env`:

```text
APP_ENV=development
AUTH_MODE=development
GMAIL_LOCAL_OAUTH_ENABLED=true
```

The first Gmail check opens Google sign-in and saves the local grant to
`token.json`. Keep both OAuth files out of source control. Local OAuth is
disabled unless explicitly enabled as above.

NVIDIA NIM is the only supported AI provider. Configure `NVIDIA_API_KEY` in
`.env`; `NVIDIA_MODEL` is optional and defaults to:

```text
NVIDIA_API_KEY=your-api-key
NVIDIA_MODEL=nvidia/nemotron-3.5-lightning-30b-a3b
```
Optionally set `MAILBOX_KEY` in `.env` to a stable, private identifier for this
local Gmail account. The default is `default`; use a different key for each
local mailbox.

For Clerk sign-in, configure `AUTH_MODE=clerk` and the following values in
`.env`: `CLERK_ISSUER`, `CLERK_JWKS_URL`, `CLERK_AUDIENCE`,
`CLERK_PUBLISHABLE_KEY`, `CLERK_AUTHORIZED_PARTIES`, and
`CLERK_USER_PROFILE_URL`. The API also requires `CLERK_SECRET_KEY`; keep it
server-side and never put it in frontend files. Set `CLERK_JWT_TEMPLATE` only
to the name of a Clerk JWT template that includes an `aud` claim exactly
matching `CLERK_AUDIENCE`. For example, the template's custom claims should
include `"aud": "the-value-of-CLERK_AUDIENCE"`. The default Clerk session token
does not include this claim, so the template is required with this API's
audience validation. Include the dashboard's exact origin in
`CLERK_AUTHORIZED_PARTIES`; for local access at `http://127.0.0.1:8000/`, add
`http://127.0.0.1:8000` (not only the legacy Streamlit origin
`http://localhost:8501`). For
production, also set `APP_ENV=production`, an HTTPS `API_BASE_URL`, exact
`API_TRUSTED_HOSTS`, and the production database configuration.

## Run

Start the application:

```powershell
python run.py
```

Open `http://127.0.0.1:8000/` for the dashboard. The frontend is served by
FastAPI, so no separate UI server is needed.

To run the application directly instead of using the launcher:

```powershell
python -m uvicorn app.main:app --reload
```

The API documentation is available at `http://127.0.0.1:8000/docs`. The
dashboard reads saved results from `GET /daily-report/analyses`; use
**Refresh inbox** to fetch Gmail, analyze messages, and reload the saved results.

## Data and tests

The local SQLite database defaults to `data/email_assistant.db`. Override it
with `SQLITE_DATABASE_PATH`. Email bodies are not stored; the database keeps
email metadata, analyses, tasks, and processing state.

Run the test suite with:

```powershell
python -m pytest
```
