# AI Email Personal Assistant

A local Gmail assistant that analyzes daily messages and displays saved
summaries, priorities, action items, deadlines, and events.

## How it works

- The FastAPI backend checks today's Gmail messages (UTC) immediately, then
  every 30 minutes when local Gmail OAuth is enabled.
- Saved analyses are reused; failed or interrupted messages can be retried on a
  later poll.
- Transient Gmail and model errors, including invalid structured output, use
  bounded retries before a later poll retries the message.
<<<<<<< HEAD
- The Streamlit dashboard reads saved analyses when opened or refreshed. It
  does not start Gmail fetching or AI analysis.
=======
- The Streamlit dashboard reads saved analyses when opened. Its **Refresh**
  button fetches Gmail and analyzes the selected UTC day on demand.
- Clerk-managed Gmail access is fetched on demand; the periodic background
  worker runs only when local Gmail OAuth is enabled.
>>>>>>> ccb7e3c (feat: use NVIDIA NIM and analyze Gmail on refresh)
- Analysis runs only while the backend is running and the computer is awake.
  `python run.py` supervises both the backend and dashboard; closing either
  stops both. To leave the dashboard closed while polling continues, run the
  backend separately.

## Requirements

- Python 3.12
<<<<<<< HEAD
- Ollama running locally (default AI provider), or an NVIDIA NIM API key
=======
- NVIDIA NIM API key
>>>>>>> ccb7e3c (feat: use NVIDIA NIM and analyze Gmail on refresh)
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

<<<<<<< HEAD
Ollama is the default provider. Pull the configured model and ensure Ollama is
running:

```powershell
ollama pull llama3.1:8b
```

To use NVIDIA NIM instead, set `AI_PROVIDER=nvidia` and configure
`NVIDIA_API_KEY` in `.env`.

=======
Configure NVIDIA NIM in `.env`:

```text
NVIDIA_API_KEY=your-api-key
NVIDIA_MODEL=nvidia/nemotron-3.5-lightning-30b-a3b
```

>>>>>>> ccb7e3c (feat: use NVIDIA NIM and analyze Gmail on refresh)
Optionally set `MAILBOX_KEY` in `.env` to a stable, private identifier for this
local Gmail account. The default is `default`; use a different key for each
local mailbox.

## Run

Start the backend and dashboard together:

```powershell
python run.py
```

To keep polling after closing the dashboard, leave the backend running in its
own terminal:

```powershell
python -m uvicorn app.main:app --reload
```

Then open the dashboard separately:

```powershell
python -m streamlit run UI/streamlit_app.py
```

The API documentation is available at `http://127.0.0.1:8000/docs`. The
dashboard reads saved results from `GET /daily-report/analyses`; use its
<<<<<<< HEAD
**Refresh** button to reload them.
=======
**Refresh** button to fetch Gmail, analyze messages, and reload the saved results.
>>>>>>> ccb7e3c (feat: use NVIDIA NIM and analyze Gmail on refresh)

## Data and tests

The local SQLite database defaults to `data/email_assistant.db`. Override it
with `SQLITE_DATABASE_PATH`. Email bodies are not stored; the database keeps
email metadata, analyses, tasks, and processing state.

Run the test suite with:

```powershell
python -m pytest
```
