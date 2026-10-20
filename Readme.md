# AI Email Personal Assistant

A Python-based proof-of-concept personal email assistant that processes emails, analyzes them with an AI agent, and converts the results into a structured daily digest covering priorities, action items, deadlines, and upcoming events.

## Overview

This project demonstrates an end-to-end email triage workflow:

- load emails from sample JSON data or a live Gmail inbox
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
- Gmail API client support for fetching live messages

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
│   │   ├── email_processor.py
│   │   ├── gmail_client.py
│   │   └── report_generator.py
│   └── workflows/
│       └── __init__.py
├── UI/
│   └── streamlit_app.py
├── data/
│   └── sample_emails.json
├── tests/
│   ├── test_api.py
│   ├── test_models.py
│   └── test_report.py
├── .gitignore
├── README.md
├── credentials.json        # optional Gmail OAuth credentials
├── token.json              # generated after Gmail auth
├── requirements.txt
├── run.py
└── .venv                   # local virtual environment
```

## Workflow

```text
Sample JSON emails / Gmail inbox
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
- Optional: Google Cloud Gmail OAuth credentials for live inbox access

If you want to run the local LLM model used by the app, pull a model such as:

```powershell
ollama pull llama3.1:8b
```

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

### 3. Configure Gmail credentials (optional)

If you want to fetch real messages from Gmail, place your OAuth client credentials in:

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
- The regular report endpoint fails if any email analysis fails. The streaming
  endpoint reports each failure and returns a partial report for successful
  analyses; each email is processed at most once per request.
- Application logs record each analysis failure, successful analysis latency
  and attempt count, Gmail retries, and successful report generation latency.
- Logs are written to `logs/email_assistant.log` and also shown in the terminal.
  The log file is append-only; the `logs/` directory is excluded from Git.
  Logs may include email subjects, report content, and error details, so protect
  the file as private data.

Run the test suite with:

```powershell
python -m pytest
```

## Data Sources

The application currently uses Gmail as its email source:

1. Gmail messages via the Gmail API client in `app/services/gmail_client.py`

`data/sample_emails.json` remains available as sample data but is no longer read
by the application pipeline.
