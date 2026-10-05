# AI Email Personal Assistant

A Python-based personal email assistant that reads sample email data, analyzes each message with an AI agent, and produces a daily summary containing important updates, action items, deadlines, events, and priority emails.

## Overview

This project is a proof of concept for an intelligent email assistant. It uses:

- sample emails stored in JSON
- Pydantic models for validation
- an AI agent powered by Gemini
- FastAPI for the report API
- Streamlit for a simple dashboard UI

The system turns raw email content into a structured daily report that highlights what matters most to the user.

## Features

- Load emails from a JSON file
- Validate each email against a strict schema
- Analyze each message with Gemini through the Agent Framework
- Extract:
  - high-level summaries
  - importance flags
  - priority levels
  - action items
  - deadlines
  - events or meeting reminders
- Aggregate all analyses into one daily report
- Expose the report via a FastAPI endpoint
- View the report in a Streamlit dashboard

## Tech Stack

- Python
- Pydantic
- FastAPI
- Uvicorn
- Streamlit
- Agent Framework
- Gemini
- Python-dotenv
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
├── .env
├── .gitignore
├── Readme.md
├── requirements.txt
└── run.py
```

## Workflow

```text
Sample JSON emails
        ↓
Email validation (Pydantic)
        ↓
AI email analysis (Gemini + Agent Framework)
        ↓
Structured analysis object
        ↓
Daily report aggregation
        ↓
FastAPI API + Streamlit dashboard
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

### 3. Create a `.env` file

```env
GEMINI_API_KEY=your_api_key_here
GEMINI_MODEL=gemini-3.6-flash
```

> The project reads environment variables from `.env` using `python-dotenv`.

## Run the app

### Option 1: Run the full local stack

```powershell
python run.py
```

This starts:
- the FastAPI backend
- the Streamlit frontend

### Option 2: Run the backend only

```powershell
python -m uvicorn app.main:app --reload
```

Then open:

```text
http://127.0.0.1:8000/docs
```

### Option 3: Run the report pipeline directly

```powershell
python -m app.run_pipeline
```

This processes the sample emails and prints a daily report in the terminal.

### Option 4: Run the Streamlit dashboard only

```powershell
python -m streamlit run UI/streamlit_app.py
```

## API Endpoint

The FastAPI app exposes the following endpoint:

```text
GET /daily-report
```

This returns the generated report in JSON format.

## Testing

Run the test suite:

```powershell
python -m pytest tests/ -v
```

## Current Scope

This version uses mock/sample email data instead of live Gmail integration. The app demonstrates the full flow from email loading to AI analysis and report generation.

## Future Enhancements

- Gmail API integration
- Google OAuth 2.0 login
- real inbox syncing
- smarter categorization and summarization
- user preferences and filtering
- email action automation
# AI-based-Email-Personal-Assistant.
