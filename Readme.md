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

The approved model provider is Ollama, using the
[Microsoft Agent Framework Ollama connector](https://github.com/microsoft/agent-framework/blob/main/python/packages/ollama/README.md)
(`agent-framework-ollama`). The model defaults to `llama3.1:8b`; set
`OLLAMA_MODEL` to use a different non-empty Ollama model tag. `OLLAMA_HOST`
defaults to `http://localhost:11434` and must be an HTTP(S) URL.
`OLLAMA_TIMEOUT` defaults to 120 seconds and must be a positive finite number.
Invalid values fail application startup or CLI initialization instead of
silently falling back to defaults.

The API and CLI each create one Ollama async client for their application run,
reuse it across email analyses, and close it when the run ends. The Ollama
connector and Microsoft Agent Framework `Agent` are created per analysis; only
the underlying Ollama async client is shared. The connector accepts an injected
Ollama `AsyncClient`, which lets the application configure the HTTP timeout and
own its cleanup. This keeps connector and agent state isolated while reusing
the async HTTP connection pool recommended by
[HTTPX](https://www.python-httpx.org/async/).
The connector documentation does not claim concurrent safety for shared
connector or agent instances, so those objects are not cached; tests exercise
overlapping analyses through the shared underlying client.

The initial prototype used Gemini Flash's free tier, but 503
service-unavailable errors during high load and 429 quota/credit exhaustion
made analysis dependent on external availability and free-tier limits. We
switched to local Llama 3.1:8B with Ollama for more reliable POC development,
independence from hosted quotas, and local processing of email data.

The pinned connector supports `agent-framework-core>=1.13,<2` and requires
`ollama>=0.5.3,<0.5.4`. The project's core version is within that supported
range, and `requirements.txt` pins the compatible Ollama client version.

In PowerShell, pull the configured model before starting the application:

```powershell
$env:OLLAMA_MODEL = "llama3.1:8b"
$env:OLLAMA_HOST = "http://localhost:11434"
$env:OLLAMA_TIMEOUT = "120"
ollama pull $env:OLLAMA_MODEL
```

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
- Ollama / local LLM support
- Python-dotenv
- SQLite, SQLAlchemy, and Alembic
- BeautifulSoup
- Pytest

## Project Structure

```text
Email Personal Assistant POC/
├── app/
│   ├── __init__.py
│   ├── main.py
│   ├── run_pipeline.py
│   ├── models/
│   │   ├── __init__.py
│   │   ├── analysis.py
│   │   └── email.py
│   ├── services/
│   │   ├── __init__.py
│   │   ├── ai_agent.py
│   │   ├── date_resolution.py
│   │   ├── email_processor.py
│   │   ├── gmail_client.py
│   │   └── report_generator.py
│   └── workflows/
│       └── __init__.py
├── UI/
│   └── streamlit_app.py
├── data/
│   └── sample_emails.json     # legacy sample data; not used by the pipeline
├── tests/
│   ├── test_api.py
│   ├── test_models.py
│   └── test_report.py
├── .gitignore
├── README.md
├── credentials.json        # required Gmail OAuth client credentials
├── token.json              # generated after Gmail auth
├── requirements.txt
├── run.py
└── .venv                   # local virtual environment
```

## Workflow

```text
Gmail inbox
        ↓
Email validation (Pydantic)
        ↓
AI analysis with Agent Framework + Ollama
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
- Ollama installed and running locally
- Google Cloud Gmail OAuth credentials for inbox access

Ollama must be installed and running locally. See [AI model configuration](#ai-model-configuration)
for the approved model and setup instructions.

## Setup

### 1. Create and activate a virtual environment

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
```

### 2. Install dependencies

```powershell
pip install -r requirements.txt
```

### 3. Configure Gmail credentials

Place your Gmail OAuth client credentials in:

```text
credentials.json
```

The first run will prompt for Google sign-in and generate a local `token.json` file.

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

### Option 4: Run the report pipeline directly

```powershell
python -m app.run_pipeline
```

This loads the configured emails and prints a daily summary in the terminal.

## API Endpoints

The FastAPI service exposes the following routes:

```text
GET /
GET /daily-report
GET /daily-report/stream
```



## Reliability and failure handling

The application fetches emails from Gmail. Gmail access requires the OAuth
client file `credentials.json`; the first authorization creates `token.json`.
Keep both files out of source control and reauthorize if the saved credentials
can no longer be refreshed.

- Email analyses are validated against the `EmailAnalysis` Pydantic model and
  checked to ensure the returned email ID matches the input.
- Ollama/MAF framework failures are retried at most twice after the initial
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
- Application logs record each analysis failure, successful analysis latency
  and attempt count, Gmail retries, and successful report generation latency.
- Logs are written to `logs/email_assistant.log` and also shown in the terminal.
  The log file is append-only; the `logs/` directory is excluded from Git.
  Application logs contain operational counts, durations, and error categories;
  they do not include email subjects, message bodies, report content, credentials,
  or exception messages.

Run the test suite with:

```powershell
python -m pytest
```

The opt-in email-analysis quality evaluation uses
[`tests/fixtures/email_analysis_eval.json`](./tests/fixtures/email_analysis_eval.json)
as a small golden set. It checks summary evidence, priority, expected action
items and their deadlines, standalone deadlines and events, and normalized
dates/times. Exact counts detect extractions beyond the expected set;
case-specific forbidden terms catch known unsupported actions, dates, and
events. It includes a quoted prompt-injection case and rejects its injected
action, deadline, and event as extractions. The evaluation is skipped during
normal test runs; set the opt-in flag after starting Ollama and pulling
`OLLAMA_MODEL`:

```powershell
$env:RUN_OLLAMA_EVAL = "1"
python -m pytest tests/test_ollama_action_extraction.py tests/test_ollama_output_quality.py
```

The evaluation uses semantic evidence groups rather than requiring exact
wording, but it is a small regression set, not a statistical quality score or a
proof that the model never hallucinates. A failing example identifies the field
and missing, unexpected, or unsupported extraction for manual review. The
prompt-injection case tests the configured local model; it does not replace
security controls or establish resistance to all attacks.

## Persistent storage and deduplication

The application uses SQLite for persistent storage. By default, its database
file is `data/email_assistant.db`; override this location with
`SQLITE_DATABASE_PATH`. No database server or connection URL is required.

Apply the schema migration once before starting the app, and set a stable key
for the mailbox:

```powershell
$env:SQLITE_DATABASE_PATH = "data/email_assistant.db"
$env:MAILBOX_KEY = "my-gmail-account"
.\.venv\Scripts\alembic.exe upgrade head
python run.py
```

Use a distinct, stable `MAILBOX_KEY` for each Gmail account. Emails are
deduplicated by `(mailbox, source message ID)`. The database stores sender,
subject, received time, processing status, analysis, tasks, and run/attempt
history; it does not store email bodies or raw error messages. Processed
analyses are reused on later runs. Pending or failed emails can be processed
again, and checkpoints left in `processing` for more than ten minutes are
recovered as pending.

The initial migration is in `migrations/versions`. Back up the SQLite database
file to preserve processing history. Database records do not yet have an
automatic retention/deletion policy. The application does not automatically
import records from a previous PostgreSQL database; export/import is needed if
you have data there that you want to keep.
## Gmail Inbox

```powershell
$env:GMAIL_MAX_RESULTS = "10"
python run.py
```

Gmail is the application's only email source. The first run prompts for Google
sign-in and saves a local `token.json` file. `GMAIL_MAX_RESULTS` controls the
total message limit per run and defaults to 10; it must be a positive integer.
Gmail requests pages of up to 5 messages, searches the Inbox, and excludes spam
and trash. Archived messages are not included. For example, set
`$env:GMAIL_MAX_RESULTS = "20"` to process up to 20 messages in a run. The
legacy `data/sample_emails.json` file remains in the repository but is not
loaded by any application pipeline.

Both report endpoints accept an optional UTC calendar date to process only
messages received on that date:

```text
/daily-report?date=2026-10-29
/daily-report/stream?date=2026-10-29
```

When omitted, the endpoints process the selected source without a date filter.
For Gmail, the configured message limit applies to messages matching the date.
