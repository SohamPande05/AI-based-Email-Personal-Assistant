# AI Email Personal Assistant

A Python proof-of-concept project that reads sample email data, analyzes each message with an AI agent, and produces a structured daily digest for the user.

The application is designed to help users quickly identify what matters most in their inbox by surfacing:

- priority emails
- important updates
- action items
- deadlines
- upcoming events
- overall daily summaries

## Overview

This project demonstrates an end-to-end AI-powered email triage workflow using:

- sample email data in JSON format
- Pydantic for validation
- the Gemini-powered Agent Framework for reasoning
- FastAPI for the backend API
- Streamlit for a lightweight dashboard UI

The pipeline converts raw email content into a clean, actionable daily report.

## Features

- Load emails from a JSON dataset
- Validate each email using Pydantic schemas
- Analyze each message with Gemini via the Agent Framework
- Extract structured insights such as:
  - summary
  - importance level
  - priority classification
  - action items
  - deadlines
  - meeting/event reminders
- Combine all results into a daily email report
- Expose the report via a REST API
- View the output in a Streamlit dashboard

## Tech Stack

- Python
- FastAPI
- Uvicorn
- Streamlit
- Pydantic
- Gemini / Google AI integration
- Agent Framework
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
├── Readme.md
├── requirements.txt
├── run.py
└── .venv/
```

## Workflow

```text
Sample email JSON
        ↓
Email validation (Pydantic)
        ↓
AI analysis with Ollama + Agent Framework
        ↓
Structured analysis objects
        ↓
Daily report aggregation
        ↓
FastAPI API + Streamlit dashboard
```

## Getting Started

### Prerequisites

- Python 3.10+ recommended
- A valid Gemini API key

### 1. Create and activate a virtual environment

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
```

### 2. Install dependencies

```powershell
pip install -r requirements.txt
```

### 3. Configure environment variables

Copy the sample environment file and add your API key:

```powershell
Copy-Item .env.example .env
```

> The project reads environment variables using `python-dotenv`.

## Run the Application

### Option 1: Run the full local stack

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

Then open:

```text
http://127.0.0.1:8000/docs
```

### Option 3: Run the report pipeline directly

```powershell
python -m app.run_pipeline
```

This processes the sample emails and prints a daily summary in the terminal.

### Option 4: Run the Streamlit UI only

```powershell
python -m streamlit run UI/streamlit_app.py
```

## API

The FastAPI service exposes the following endpoint:

```text
GET /daily-report
```

This endpoint loads the sample emails, analyzes them with the AI agent, and returns the generated daily report in JSON format.

A health/root route is also available:

```text
GET /
```

## Testing

Run the test suite with:

```powershell
python -m pytest tests/ -v
```

## Sample Data

The project includes a sample dataset at:

```text
data/sample_emails.json
```

This dataset is used to simulate realistic corporate or personal email content for demonstration and development.

## Current Scope

This version uses sample JSON email data rather than live Gmail connection and focuses on validating the AI-powered email triage workflow end to end.

## Future Enhancements

- Gmail API integration
- OAuth-based user authentication
- actual inbox syncing
- more advanced email categorization
- smarter prioritization and filtering
- user preferences and personalization
- workflow automation for email follow-ups

## Notes

This is a proof-of-concept project intended to demonstrate how AI can be used for processing emails and turning dense inbox activity into a simple, high-signal daily summary.

