"""Provides a Streamlit dashboard to display email summaries, priorities, deadlines, and action items."""

from html import escape

import requests
import streamlit as st


API_URL = "http://127.0.0.1:8000/daily-report"

# Maximum time to wait for FastAPI/Ollama.
# requests timeout is specified in seconds.
REQUEST_TIMEOUT = 10000


def render_metric(label: str, value: object, target: str) -> None:
    st.markdown(
        f"""
        <b>
        <a class="dashboard-metric" href="#{target}"
           aria-label="{label}: {escape(str(value))}. Jump to section.">
            <span class="dashboard-metric-label">{label}</span>  
        </a>
        </b>
        <span class="dashboard-metric-value">{escape(str(value))}</span>
        """,
        unsafe_allow_html=True,
    )


st.set_page_config(
    page_title="Email Personal Assistant",
    page_icon="📩",
    layout="wide",
)

st.markdown(
    """
    <style>
    .dashboard-metric {
        display: flex;
        flex-direction: column;
        gap: 0.25rem;
        color: inherit;
        text-decoration: none;
        border-radius: 0.4rem;
    }
    .dashboard-metric:hover .dashboard-metric-label,
    .dashboard-metric:focus-visible .dashboard-metric-label {
        text-decoration: underline;
    }
    .dashboard-metric:focus-visible {
        outline: 2px solid currentColor;
        outline-offset: 4px;
    }
    .dashboard-metric-label {
        font-size: 1rem;
        font-weight: 400;
    }
    .dashboard-metric-value {
        font-size: 2rem;
        line-height: 1.2;
    }
    </style>
    """,
    unsafe_allow_html=True,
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

    with col1:
        render_metric("Total Emails", total, "priority-emails")
    with col2:
        render_metric("Important", len(important), "important-updates")
    with col3:
        render_metric("Action Items", len(actions), "action-items")
    with col4:
        render_metric("Upcoming Events", len(events), "upcoming-events")

    st.divider()

    # Important updates
    st.markdown('<div id="important-updates"></div>', unsafe_allow_html=True)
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
    st.markdown('<div id="action-items"></div>', unsafe_allow_html=True)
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
        st.markdown('<div id="upcoming-events"></div>', unsafe_allow_html=True)
        st.subheader("Upcoming Events")

        if events:
            for item in events:
                st.write(
                    f"- {item.get('event', 'Unspecified event')}"
                )
        else:
            st.write("No upcoming events found.")

    # Priority emails
    st.markdown('<div id="priority-emails"></div>', unsafe_allow_html=True)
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