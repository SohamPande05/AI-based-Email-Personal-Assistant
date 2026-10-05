''' Runs the complete email analysis pipeline and generates the daily report.'''

import asyncio
from app.services.email_processor import load_emails
from app.services.ai_agent import analyze_email
from app.services.report_generator import generate_daily_report


async def process_all_emails():

    # 1. Load emails
    emails = load_emails()

    print(f"Loaded {len(emails)} emails.")

    analyses = []

    # 2. Analyze every email
    for email in emails:

        print(f"\nAnalyzing: {email.subject}")

        analysis = await analyze_email(email)

        analyses.append(analysis)

        print(f"Priority: {analysis.priority}")
        print(f"Important: {analysis.is_important}")

    # 3. Generate daily report
    report = generate_daily_report(analyses)

    return report


async def main():

    report = await process_all_emails()

    print("\n")
    print("=" * 60)
    print("DAILY EMAIL REPORT")
    print("=" * 60)

    print(f"\nTotal emails: {report.total_emails}")

    print("\nIMPORTANT UPDATES")
    for item in report.important_updates:
        print(f"- {item.summary}")

    print("\nACTION ITEMS")
    for item in report.action_items:
        print(f"- {item.task}")
        if item.deadline:
            print(f"  Deadline: {item.deadline}")

    print("\nDEADLINES")
    for item in report.deadlines:
        print(f"- {item.deadline}")

    print("\nUPCOMING EVENTS")
    for item in report.events:
        print(f"- {item.event}")

    print("\nPRIORITY EMAILS")
    for item in report.priority_emails:
        print(
            f"- [{item.priority.upper()}] "
            f"{item.summary}"
        )


if __name__ == "__main__":
    asyncio.run(main())