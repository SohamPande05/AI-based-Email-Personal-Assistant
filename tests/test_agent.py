import asyncio

from app.services.email_processor import load_emails
from app.services.ai_agent import analyze_email


async def main():
    emails = await load_emails()

    email = emails[0]

    print("\nAnalyzing email...")
    print(f"Subject: {email.subject}")

    result = await analyze_email(email)

    print("\n--- AI Analysis ---")
    print(f"Email ID: {result.email_id}")
    print(f"Summary: {result.summary}")
    print(f"Category: {result.category}")
    print(f"Important: {result.is_important}")
    print(f"Priority: {result.priority}")

    print("\nAction Items:")
    for item in result.action_items:
        print(f"- {item.task}")
        print(f"  Deadline: {item.deadline}")

    print("\nDeadlines:")
    for deadline in result.deadlines:
        print(f"- {deadline}")

    print("\nEvents:")
    for event in result.events:
        print(f"- {event}")


if __name__ == "__main__":
    asyncio.run(main())