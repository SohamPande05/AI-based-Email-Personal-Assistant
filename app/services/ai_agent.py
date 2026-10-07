"""Configures the MAF agent with Ollama to analyze emails and extract structured insights."""

from agent_framework import Agent
from agent_framework.ollama import OllamaChatClient, OllamaChatOptions
from app.models.analysis import EmailAnalysis
import time

def create_email_agent() -> Agent[OllamaChatOptions[None]]:

    client = OllamaChatClient(
        model="llama3.1:8b",
    )

    return Agent(
        client=client,
        name="EmailPersonalAssistant",
        instructions='''
                You are an AI email personal assistant.

                Analyze the supplied email and extract useful information for the user.

                Your responsibilities:
                1. Summarize the email concisely.
                2. Identify its category.
                3. Determine whether it is important.
                4. Assign a priority.
                5. Identify action items.
                6. Extract deadlines with both the due date or time and what
                   each deadline is for.
                7. Extract events or meetings.

                Rules:
                - Do not invent information that is not present in the email.
                - If there is no action item, return an empty list.
                - If there is no deadline, return an empty list.
                - For each deadline, provide a concise purpose grounded in
                  the email content; do not invent one.
                - If there is no event, return an empty list.
                - Base importance and priority on the actual email content.
                ''',
        )


async def analyze_email(email) -> EmailAnalysis:

    agent = create_email_agent()

    prompt = f"""
                Analyze the following email.

                Email ID: {email.id}
                Sender: {email.sender}
                Subject: {email.subject}
                Received At: {email.received_at}

                Body:
                {email.body}
            """
    
    request_start = time.perf_counter()
    print("Starting email processing...")
    
    response = await agent.run(
        prompt,
        options={
            "response_format": EmailAnalysis
        },
    )
    print("Agent call completed")
    total_time = time.perf_counter() - request_start
    print(f"TOTAL REQUEST TIME: {total_time:.2f} seconds")
    
    if response.value is None:
        raise ValueError(
            f"Agent failed to produce structured analysis for {email.id}"
        )

    return response.value