'''Configures the MAF agent with Gemini to analyze emails and extract structured insights.'''

import os
from dotenv import load_dotenv
from agent_framework import Agent
from agent_framework.gemini import GeminiChatClient
from app.models.analysis import EmailAnalysis

load_dotenv()


def create_email_agent():
    client = GeminiChatClient(
        api_key=os.environ["GEMINI_API_KEY"],
        model=os.getenv("GEMINI_MODEL", "gemini-3.6-flash"),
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
                                6. Extract deadlines.
                                7. Extract events or meetings.

                                Rules:
                                - Do not invent information that is not present in the email.
                                - If there is no action item, return an empty list.
                                - If there is no deadline, return an empty list.
                                - If there is no event, return an empty list.
                                - Base importance and priority on the actual email content.
                            '''
                 )


async def analyze_email(email) -> EmailAnalysis:

    agent = create_email_agent()
    # Prompt 
    prompt = f"""
                Analyze the following email.

                Email ID: {email.id}
                Sender: {email.sender}
                Subject: {email.subject}
                Received At: {email.received_at}
                Body:
                {email.body}
                """
    
    # Instructed Agent to give structured output
    response = await agent.run(
        prompt,
        options={"response_format": EmailAnalysis},
    )

    if response.value is None:
        raise ValueError(
            f"Agent failed to produce structured analysis for {email.id}"
        )

    return response.value