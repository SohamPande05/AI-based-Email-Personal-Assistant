'''Defines the FastAPI application and exposes the daily email report API.'''

from fastapi import FastAPI, HTTPException
from app.services.email_processor import load_emails
from app.services.ai_agent import analyze_email
from app.services.report_generator import generate_daily_report

app = FastAPI(
    title="AI Email Personal Assistant",
    description="AI/ML based Email Personal Assistant using MAF and Gemini",
)


@app.get("/")
def root():
    return {
        "message": "AI Email Personal Assistant API is running"
    }


@app.get("/daily-report")
async def daily_report():
    try:
        # Load sample emails
        emails = load_emails()

        # Analyze every email
        analyses = []

        for email in emails:
            analysis = await analyze_email(email)
            analyses.append(analysis)

        # Generate final report
        report = generate_daily_report(analyses)

        return report

    except Exception as e:
        raise HTTPException(
            status_code=500,
            detail=str(e),
        )
