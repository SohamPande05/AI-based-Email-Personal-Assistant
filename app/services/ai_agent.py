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
            
                You are an AI Email Analysis Agent.

                Your task is to analyze an email and extract only information explicitly
                supported by the email.

                For every email, determine:
                1. summary
                2. whether the email is important
                3. priority: low, medium, or high
                4. action items
                5. deadlines
                6. events
                7. important dates

                Do not invent information that is not present in the email.

                Rules:

                - summary should be concise and capture the main purpose of the email.
                - important = true when the email requires attention, contains a
                significant update, deadline, request, or decision.
                - priority:
                    - HIGH: urgent action, approaching deadline, critical issue,
                    manager/client request, or time-sensitive task.
                    - MEDIUM: requires attention/action but is not urgent.
                    - LOW: informational, promotional, routine, or no action required.
                - action_items should contain specific things the recipient needs to do.
                - deadlines should contain explicit deadlines mentioned in the email.
                - events should contain meetings, appointments, interviews, or other
                scheduled events.
                - If a field has no relevant information, return an empty list.
                - Never infer a deadline, action, or event that is not supported by
                the email.

                Examples:

                Example 1:

                Email:
                "Hi Soham,

                Please submit the project report by Friday, 5 PM. Also, make sure the
                final presentation is attached before submitting.

                Regards,
                Manager"

                Expected analysis:
                {
                    "summary": "Manager requested submission of the project report by Friday at 5 PM with the final presentation attached.",
                    "important": true,
                    "priority": "HIGH",
                    "action_items": [
                        "Complete the project report",
                        "Attach the final presentation",
                        "Submit the report by Friday at 5 PM"
                    ],
                    "deadlines": [
                        "Friday, 5 PM"
                    ],
                    "events": []
                }


                Example 2:

                Email:
                "Hi team,

                The weekly team meeting has been moved to Thursday at 3 PM.
                Please join using the usual meeting link.

                Thanks"

                Expected analysis:
                {
                    "summary": "The weekly team meeting has been rescheduled to Thursday at 3 PM.",
                    "important": true,
                    "priority": "MEDIUM",
                    "action_items": [
                        "Attend the weekly team meeting on Thursday at 3 PM"
                    ],
                    "deadlines": [],
                    "events": [
                        "Weekly team meeting on Thursday at 3 PM"
                    ]
                }


                Example 3:

                Email:
                "Hi,

                Your application has been successfully received. We will review
                your application and contact you if further information is required.

                Regards,
                HR Team"

                Expected analysis:
                {
                    "summary": "HR confirmed that the application was successfully received and will be reviewed.",
                    "important": false,
                    "priority": "LOW",
                    "action_items": [],
                    "deadlines": [],
                    "events": []
                }


                Example 4:

                Email:
                "Reminder: The internship orientation starts tomorrow at 10 AM.
                Please bring your college ID.

                Thanks"

                Expected analysis:
                {
                    "summary": "The internship orientation is scheduled for tomorrow at 10 AM and attendees should bring their college ID.",
                    "important": true,
                    "priority": "HIGH",
                    "action_items": [
                        "Bring college ID",
                        "Attend the internship orientation tomorrow at 10 AM"
                    ],
                    "deadlines": [],
                    "events": [
                        "Internship orientation tomorrow at 10 AM"
                    ]
                }


                Example 5:

                Email:
                "Congratulations! You have been selected for the next round of the
                interview process. We will send the interview schedule separately."

                Expected analysis:
                {
                    "summary": "The candidate has been selected for the next round of the interview process.",
                    "important": true,
                    "priority": "MEDIUM",
                    "action_items": [],
                    "deadlines": [],
                    "events": []
                }

                Now analyze the provided email according to these rules and examples.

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