"""Provides a Streamlit dashboard to display email summaries, priorities,
deadlines, and action items.
"""

import requests
import streamlit as st


API_URL = "http://127.0.0.1:8000/daily-report"

# Maximum time to wait for FastAPI/Ollama.
# requests timeout is specified in seconds.
REQUEST_TIMEOUT = 10000


st.set_page_config(
    page_title="Email Personal Assistant",
    page_icon="📩",
    layout="wide",
)

st.title("Email Personal Assistant")
st.caption("Your daily email overview")


# Sidebar
with st.sidebar:
    st.header("Dashboard")
    st.info("Current data source: Mock emails")

    if st.button("Refresh report", use_container_width=True):
        st.rerun()


# Fetch report from FastAPI
def get_daily_report():
    response = requests.get(
        API_URL,
        timeout=REQUEST_TIMEOUT,
    )

    response.raise_for_status()

    return response.json()


# Fetch report
try:
    with st.spinner("Analyzing emails and generating your daily report..."):
        report = get_daily_report()

    total = report.get("total_emails", 0)
    important = report.get("important_updates", [])
    actions = report.get("action_items", [])
    deadlines = report.get("deadlines", [])
    events = report.get("events", [])
    priority_emails = report.get("priority_emails", [])

    # Summary metrics
    col1, col2, col3, col4 = st.columns(4)

    col1.metric("Total Emails", total)
    col2.metric("Important", len(important))
    col3.metric("Action Items", len(actions))
    col4.metric("Upcoming Events", len(events))

    st.divider()

    # Important updates
    st.subheader("Important Updates")

    if important:
        for item in important:
            with st.container(border=True):
                st.write(
                    item.get(
                        "summary",
                        "No summary available",
                    )
                )

                st.caption(
                    f"Email ID: {item.get('email_id', 'N/A')}"
                )
    else:
        st.success("No important updates found.")

    # Action items
    st.subheader("Action Items")

    if actions:
        for item in actions:
            with st.container(border=True):
                st.write(
                    f"**{item.get('task', 'Untitled task')}**"
                )

                if item.get("deadline"):
                    st.caption(
                        f"Deadline: {item['deadline']}"
                    )

                st.caption(
                    f"Email ID: {item.get('email_id', 'N/A')}"
                )
    else:
        st.write("No action items found.")

    # Deadlines and events
    col1, col2 = st.columns(2)

    with col1:
        st.subheader("Deadlines")

        if deadlines:
            for item in deadlines:
                st.write(
                    f"- **{item.get('purpose', 'Deadline')}** — "
                    f"{item.get('deadline', 'Unspecified')}"
                )
        else:
            st.write("No deadlines found.")

    with col2:
        st.subheader("Upcoming Events")

        if events:
            for item in events:
                st.write(
                    f"- {item.get('event', 'Unspecified event')}"
                )
        else:
            st.write("No upcoming events found.")

    # Priority emails
    st.subheader("Priority Emails")

    if priority_emails:
        for item in priority_emails:
            priority = item.get(
                "priority",
                "medium",
            ).lower()

            label = priority.capitalize()

            with st.container(border=True):
                st.markdown(
                    f"**{label} Priority**"
                )

                st.write(
                    item.get(
                        "summary",
                        "No summary available",
                    )
                )

                st.caption(
                    f"Email ID: {item.get('email_id', 'N/A')}"
                )
    else:
        st.write("No priority emails found.")


except requests.exceptions.ConnectionError:
    st.error(
        "Unable to connect to FastAPI. "
        "Make sure the backend is running and refresh the report."
    )

except requests.exceptions.Timeout:
    st.error(
        "The report is taking too long to generate. "
        "The FastAPI/Ollama processing may still be running."
    )

except requests.exceptions.HTTPError as error:
    st.error(
        f"FastAPI returned an error: {error}"
    )

except requests.exceptions.RequestException as error:
    st.error(
        f"Could not load the report: {error}"
    )

except (ValueError, TypeError) as error:
    st.error(
        f"The report data is invalid: {error}"
    )