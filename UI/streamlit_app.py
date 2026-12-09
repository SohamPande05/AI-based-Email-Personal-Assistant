"""Email Personal Assistant — Email Command Center Streamlit UI. Keeps the existing FastAPI SSE contract at /daily-report/stream."""

from html import escape
import json
from collections.abc import Iterable
from datetime import datetime, timezone
from pathlib import Path
import sys

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import requests
import streamlit as st
from streamlit import config as streamlit_config
from streamlit.errors import StreamlitSecretNotFoundError
from UI.auth import (
    StreamlitAuthError,
    StreamlitSessionExpired,
    build_account_portal_url,
    clear_report_state,
    disconnect_gmail_account,
    fetch_gmail_authorization_status,
    get_oidc_id_token,
    get_oidc_profile,
    load_streamlit_auth_settings,
    report_api_headers,
    validate_oidc_auth_configuration,
    validate_streamlit_deployment_security,
)
from app.logging_config import configure_logging
from app.services.sse_protocol import validate_sse_event

configure_logging()


# =========================================================
# Configuration
# =========================================================
CONNECT_TIMEOUT = 10

WHITE = "#FFFFFF"
DARK = "#0D1117"
BLUE = "#438BFA"

st.set_page_config(
    page_title="Email Personal Assistant",
    page_icon="📩",
    layout="wide",
    initial_sidebar_state="expanded",
)

try:
    app_secrets = st.secrets
except StreamlitSecretNotFoundError:
    app_secrets = {}
auth_settings = load_streamlit_auth_settings(app_secrets)
API_BASE_URL = str(auth_settings.api_base_url).rstrip("/")
API_URL = f"{API_BASE_URL}/daily-report/stream"
api_id_token = None
if auth_settings.app_env == "production":
    try:
        auth_secrets = st.secrets["auth"]
        oidc_redirect_uri = auth_secrets.get("redirect_uri")
        oidc_cookie_secret = auth_secrets.get("cookie_secret")
    except (StreamlitSecretNotFoundError, KeyError):
        oidc_redirect_uri = None
        oidc_cookie_secret = None

    public_url = auth_settings.clerk_streamlit_return_url
    if public_url is None:
        st.error("Production Clerk return URL is not configured.")
        st.stop()
    try:
        validate_streamlit_deployment_security(
            public_origin=str(public_url).rstrip("/"),
            allowed_origins=streamlit_config.get_option(
                "server.corsAllowedOrigins"
            ),
            allowed_hosts=streamlit_config.get_option("server.allowedHosts"),
            redirect_uri=oidc_redirect_uri,
            cookie_secret=oidc_cookie_secret,
        )
    except StreamlitAuthError as exc:
        st.error(f"Production Streamlit security configuration is invalid: {exc}")
        st.stop()

if auth_settings.auth_mode == "clerk":
    try:
        validate_oidc_auth_configuration(st.secrets["auth"])
    except (StreamlitSecretNotFoundError, KeyError, StreamlitAuthError) as exc:
        message = (
            str(exc)
            if isinstance(exc, StreamlitAuthError)
            else (
                "Streamlit OIDC secrets are missing. Copy "
                ".streamlit/secrets.toml.example to .streamlit/secrets.toml."
            )
        )
        st.error(message)
        st.stop()

    if not st.user.is_logged_in:
        st.markdown(
            """
            <style>
            [data-testid="stAppViewContainer"], .stApp {
              background:
                radial-gradient(ellipse at 82% 18%, rgba(59, 130, 246, .17), transparent 38%),
                radial-gradient(ellipse at 10% 85%, rgba(20, 184, 166, .10), transparent 35%),
                #0b1220;
            }
            [data-testid="stHeader"] { background: transparent; }
            .block-container { max-width: 1180px; padding-top: 2rem; }
            .login-brand {
              display: flex; align-items: center; gap: .75rem;
              color: #f8fafc; font-size: .95rem; font-weight: 700;
              letter-spacing: .01em; margin-bottom: 4.5rem;
            }
            .login-brand-mark {
              display: grid; place-items: center; width: 2.5rem; height: 2.5rem;
              border: 1px solid rgba(148, 163, 184, .24); border-radius: 12px;
              background: rgba(30, 41, 59, .8); font-size: 1.15rem;
            }
            .login-eyebrow {
              color: #7dd3c7; font-size: .74rem; font-weight: 750;
              letter-spacing: .16em; text-transform: uppercase; margin-bottom: 1rem;
            }
            .login-title {
              color: #f8fafc; font-size: clamp(2.6rem, 5vw, 4.4rem);
              font-weight: 760; letter-spacing: -.055em; line-height: 1.04;
              max-width: 650px; margin: 0 0 1.15rem;
            }
            .login-tagline {
              color: #b8c5d6; font-size: 1.2rem; line-height: 1.6;
              max-width: 620px; margin-bottom: 1rem;
            }
            .login-summary {
              color: #8fa1b8; font-size: 1rem; line-height: 1.75;
              max-width: 620px; margin-bottom: 2rem;
            }
            .login-feature-list {
              display: flex; flex-wrap: wrap; gap: .65rem;
              padding: 0; margin: 0; list-style: none;
            }
            .login-feature-list li {
              color: #d7e1ed; border: 1px solid rgba(148, 163, 184, .2);
              background: rgba(15, 23, 42, .62); border-radius: 999px;
              padding: .5rem .85rem; font-size: .82rem;
            }
            .login-card {
              border: 1px solid rgba(148, 163, 184, .2);
              border-radius: 20px; padding: 1.65rem;
              background: linear-gradient(145deg, rgba(22, 34, 52, .94), rgba(15, 23, 42, .94));
              box-shadow: 0 24px 70px rgba(0, 0, 0, .24);
            }
            .login-card-label {
              color: #7dd3c7; font-size: .72rem; font-weight: 750;
              letter-spacing: .13em; text-transform: uppercase; margin-bottom: .65rem;
            }
            .login-card-title {
              color: #f8fafc; font-size: 1.35rem; font-weight: 700;
              letter-spacing: -.025em; margin-bottom: .55rem;
            }
            .login-card-copy {
              color: #9eacc0; font-size: .9rem; line-height: 1.6;
              margin-bottom: 1.25rem;
            }
            .login-step {
              display: flex; gap: .75rem; align-items: flex-start;
              color: #d7e1ed; font-size: .88rem; line-height: 1.5;
              margin: .9rem 0;
            }
            .login-step-number {
              display: grid; place-items: center; flex: 0 0 1.55rem;
              height: 1.55rem; border-radius: 50%; color: #a5f3e7;
              background: rgba(45, 212, 191, .12); font-size: .75rem;
              font-weight: 750;
            }
            .login-note {
              color: #8393a8; font-size: .76rem; line-height: 1.55;
              border-top: 1px solid rgba(148, 163, 184, .16);
              margin-top: 1.35rem; padding-top: 1rem;
            }
            div.stButton > button[kind="primary"] {
              min-height: 3rem; border-radius: 10px; font-weight: 700;
              background: #0f9f8f; border-color: #0f9f8f;
            }
            div.stButton > button[kind="primary"]:hover {
              background: #0d8c7e; border-color: #0d8c7e;
            }
            @media (max-width: 760px) {
              .block-container { padding-top: 1.25rem; }
              .login-brand { margin-bottom: 2.5rem; }
              .login-title { font-size: 2.7rem; }
              .login-card { margin-top: 1.5rem; }
            }
            </style>
            <div class="login-brand">
              <span class="login-brand-mark" aria-hidden="true">✉</span>
              <span>Email Personal Assistant</span>
            </div>
            """,
            unsafe_allow_html=True,
        )
        hero_column, sign_in_column = st.columns([1.45, 0.9], gap="large")
        with hero_column:
            st.markdown(
                """
                <div class="login-eyebrow">Your inbox, thoughtfully organized</div>
                <div class="login-title">Make space for the work that matters.</div>
                <div class="login-tagline">
                  A calmer inbox starts with a clearer plan.
                </div>
                <div class="login-summary">
                  Email Personal Assistant reviews your messages and brings the
                  important details together—priority emails, follow-up actions,
                  deadlines, and upcoming events—in one focused daily report.
                </div>
                <ul class="login-feature-list">
                  <li>Important messages</li>
                  <li>Action items</li>
                  <li>Deadlines &amp; events</li>
                </ul>
                """,
                unsafe_allow_html=True,
            )
        with sign_in_column:
            st.markdown(
                """
                <div class="login-card">
                  <div class="login-card-label">Get started</div>
                  <div class="login-card-title">Your day, at a glance</div>
                  <div class="login-card-copy">
                    Sign in to open your workspace. You can connect Gmail securely
                    after signing in.
                  </div>
                  <div class="login-step">
                    <span class="login-step-number">1</span>
                    <span>Sign in with your Clerk account.</span>
                  </div>
                  <div class="login-step">
                    <span class="login-step-number">2</span>
                    <span>Connect your Google account to retrieve email.</span>
                  </div>
                  <div class="login-step">
                    <span class="login-step-number">3</span>
                    <span>Review a focused report of what needs attention.</span>
                  </div>
                  <div class="login-note">
                    AI-generated insights can be imperfect. Verify important
                    details in the original email.
                  </div>
                </div>
                """,
                unsafe_allow_html=True,
            )
            if st.button("Sign in", type="primary", use_container_width=True):
                st.login("clerk")
        st.stop()

    try:
        api_id_token = get_oidc_id_token(st.user)
    except StreamlitSessionExpired:
        clear_report_state(st.session_state)
        st.info("Your sign-in expired. Sign in again to continue.")
        st.logout()
        st.stop()
    except StreamlitAuthError as exc:
        st.error(f"Unable to authenticate with the API: {exc}")
        st.stop()

# =========================================================
# Theme
# =========================================================
report_processing = (
    "daily_report" not in st.session_state
    and "report_error" not in st.session_state
)
if report_processing:
    st.session_state.report_in_progress = True
else:
    st.session_state.report_in_progress = False

if "dark_mode" not in st.session_state:
    st.session_state.dark_mode = True

dark_mode = st.sidebar.toggle(
    "Dark mode",
    key="dark_mode",
    disabled=st.session_state.report_in_progress,
    help=(
        "Theme changes are unavailable while the report is processing."
        if st.session_state.report_in_progress
        else None
    ),
)
if dark_mode:
    theme = {
        "background": "#0D1117",
        "surface": "#161B22",
        "surface_alt": "#1C2430",
        "sidebar": "#111820",
        "text": "#F0F4F8",
        "muted": "#9AA8B7",
        "border": "#303B49",
        "accent": BLUE,
        "metric": "#FFFFFF",
        "high_bg": "#482629",
        "high_text": "#FFB8B8",
        "medium_bg": "#47391F",
        "medium_text": "#F6D58B",
        "low_bg": "#263A32",
        "low_text": "#A8E5C2",
    }
else:
    theme = {
        "background": "#F4F7FB",
        "surface": "#FFFFFF",
        "surface_alt": "#EDF3FA",
        "sidebar": "#FFFFFF",
        "text": "#182230",
        "muted": "#627184",
        "border": "#D9E2EC",
        "accent": "#2168D5",
        "metric": "#182230",
        "high_bg": "#FCE8E8",
        "high_text": "#9C2929",
        "medium_bg": "#FFF3D8",
        "medium_text": "#805A0B",
        "low_bg": "#E3F5E9",
        "low_text": "#23683D",
    }

light_checkbox_style = ""
if not dark_mode:
    light_checkbox_style = """
    [data-testid="stCheckbox"] input[type="checkbox"] {
      appearance: none;
      -webkit-appearance: none;
      width: 1rem;
      height: 1rem;
      background: #FFFFFF;
      border: 1px solid #000000;
      border-radius: 3px;
      box-shadow: none;
    }
    [data-testid="stCheckbox"] input[type="checkbox"]:checked {
      background: #FFFFFF url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 16 16'%3E%3Cpath d='m3 8 3 3 7-7' fill='none' stroke='%23000' stroke-width='2'/%3E%3C/svg%3E") center / 12px no-repeat;
    }
    [data-testid="stCheckbox"] input[type="checkbox"]:hover {
      background-color: #FFFFFF;
      border-color: #000000;
      box-shadow: none;
    }
    """

st.markdown(
    f"""
    <style>
    :root {{
      --bg: {theme['background']}; --surface: {theme['surface']};
      --surface-alt: {theme['surface_alt']}; --sidebar: {theme['sidebar']};
      --text: {theme['text']}; --muted: {theme['muted']};
      --border: {theme['border']}; --accent: {theme['accent']};
    }}
    html, body, .stApp, [data-testid="stAppViewContainer"], .main {{
      background: var(--bg) !important; color: var(--text);
    }}
    .block-container {{ max-width: 1450px; padding-top: 1.6rem; padding-bottom: 3rem; }}
    [data-testid="stSidebar"] {{ background: var(--sidebar); border-right: 1px solid var(--border); }}
    [data-testid="stSidebar"] * {{ color: var(--text); }}
    h1 {{ font-size: clamp(1.8rem, 3vw, 2.35rem) !important; letter-spacing: -0.04em; font-weight: 760 !important; }}
    h2, h3 {{ letter-spacing: -0.025em; }}
    p, li, label, [data-testid="stMarkdownContainer"] {{ color: var(--text); }}
    .eyebrow {{ color: var(--accent); text-transform: uppercase; font-size: .75rem; font-weight: 800; letter-spacing: .13em; margin-bottom: .4rem; }}
    .subtitle {{ color: var(--muted) !important; font-size: 1rem; line-height: 1.55; margin-top: -.55rem; margin-bottom: 1rem; }}
    .section-title {{ font-size: 1.18rem; font-weight: 760; margin: .15rem 0 .15rem; color: var(--text); }}
    .section-help {{ font-size: .88rem; line-height: 1.5; color: var(--muted); margin-bottom: .9rem; }}
    .metric-card {{ background: var(--surface); border: 1px solid var(--border); border-radius: 15px; padding: 1.05rem 1.15rem; min-height: 118px; box-shadow: 0 3px 12px rgba(0,0,0,.06); }}
    .metric-label {{ color: var(--muted); font-size: .88rem; font-weight: 600; margin-bottom: .6rem; }}
    .metric-value {{ color: {theme['metric']}; font-size: 2.05rem; font-weight: 800; line-height: 1.1; }}
    .metric-note {{ color: var(--muted); font-size: .76rem; margin-top: .45rem; }}
    [data-testid="stCheckbox"] input[type="checkbox"] {{
      accent-color: var(--accent);
      color-scheme: {"dark" if dark_mode else "light"};
    }}
    {light_checkbox_style}
    .metric-card-link {{ display: block; color: inherit; text-decoration: none; }}
    .metric-card-link:hover .metric-card {{ border-color: var(--accent); }}
    .metric-card-link:focus-visible {{ outline: 2px solid var(--accent); outline-offset: 3px; border-radius: 15px; }}
    [data-testid="stVerticalBlockBorderWrapper"] {{ background: var(--surface); border: 1px solid var(--border) !important; border-radius: 13px; }}
    .priority-badge {{ display: inline-block; padding: .27rem .55rem; border-radius: 6px; font-size: .72rem; font-weight: 800; letter-spacing: .04em; margin-bottom: .5rem; }}
    .priority-high {{ background: {theme['high_bg']}; color: {theme['high_text']} !important; }}
    .priority-medium {{ background: {theme['medium_bg']}; color: {theme['medium_text']} !important; }}
    .priority-low {{ background: {theme['low_bg']}; color: {theme['low_text']} !important; }}
    .muted {{ color: var(--muted) !important; font-size: .82rem; }}
    .empty-state {{ background: var(--surface); border: 1px dashed var(--border); border-radius: 12px; padding: 1rem; color: var(--muted); font-size: .92rem; }}
    div.stButton > button {{ border-radius: 9px; font-weight: 650; min-height: 2.5rem; }}
    div.stButton > button[kind="primary"] {{ background: var(--accent); border-color: var(--accent); color: #fff; }}
    hr {{ border-color: var(--border); }}
    [data-testid="stProgressBar"] > div > div {{ background: var(--accent); }}
    @media (max-width: 768px) {{ .block-container {{ padding-top: .8rem; }} .metric-card {{ padding: .8rem; min-height: 100px; }} .metric-value {{ font-size: 1.65rem; }} }}
    </style>
    """,
    unsafe_allow_html=True,
)


# =========================================================
# Helpers
# =========================================================
def normalize_record(item: object) -> dict:
    if item is None:
        return {}
    if isinstance(item, dict):
        return item
    # Convert Pydantic records or simple objects to dictionaries for rendering.
    dump = getattr(item, "model_dump", None)
    if callable(dump):
        value = dump(mode="json")
        if isinstance(value, dict):
            return value
    fields = ["summary", "email_id", "task", "deadline", "event", "priority", "action_items", "subject"]
    return {key: getattr(item, key) for key in fields if hasattr(item, key)}


def get_report_value(report: object, key: str, default: object = None) -> object:
    if report is None:
        return default
    value = report.get(key, default) if isinstance(report, dict) else getattr(report, key, default)
    return default if value is None else value


def get_report_count(report: object, key: str, default: int = 0) -> int:
    value = get_report_value(report, key, default)
    if not isinstance(value, int) or isinstance(value, bool):
        raise ValueError(f"Report field '{key}' must be an integer.")
    return value


def render_processing_result(slot, result: dict) -> None:
    with slot.container():
        if result["type"] == "email_error":
            st.warning(f"Could not analyze '{result['subject']}': {result['message']}")
            st.caption(f"Email {result['current']} of {result['total']}")
            return

        with st.container(border=True):
            st.markdown(f"**{result['subject']}**")
            st.markdown(
                f'<span class="priority-badge priority-{result["priority"]}">'
                f'{result["priority"].upper()} PRIORITY</span>',
                unsafe_allow_html=True,
            )
            st.write(result["summary"])
            if result["action_items"]:
                st.caption("Action items identified")
                for task_item in result["action_items"]:
                    task = normalize_record(task_item).get("task", task_item)
                    st.write(f"- {task}")
            st.caption(f"Email {result['current']} of {result['total']}")


def as_list(value: object) -> list:
    if value is None:
        return []
    if isinstance(value, list):
        return value
    if isinstance(value, tuple):
        return list(value)
    if isinstance(value, dict):
        return [value]
    if isinstance(value, Iterable) and not isinstance(value, (str, bytes)):
        return list(value)
    return [value]


def section_heading(title: str, description: str = "") -> None:
    st.markdown(f'<div class="section-title">{escape(title)}</div>', unsafe_allow_html=True)
    if description:
        st.markdown(f'<div class="section-help">{escape(description)}</div>', unsafe_allow_html=True)


def empty_state(message: str) -> None:
    st.markdown(f'<div class="empty-state">{escape(message)}</div>', unsafe_allow_html=True)


def metric_card(label: str, value: object, note: str, link_target: str | None = None) -> None:
    card = (
        f'''<div class="metric-card"><div class="metric-label">{escape(label)}</div>
        <div class="metric-value">{escape(str(value))}</div><div class="metric-note">{escape(note)}</div></div>'''
    )
    if link_target:
        card = f'<a class="metric-card-link" href="#{escape(link_target)}">{card}</a>'
    st.markdown(card, unsafe_allow_html=True)


def email_reference(item: dict) -> str:
    return str(item.get("email_id") or "Email reference unavailable")


def render_date_details(value: object) -> None:
    if not isinstance(value, dict):
        return
    status = value.get("resolution_status")
    normalized = value.get("normalized_datetime") or value.get("normalized_date")
    if status == "resolved" and normalized:
        timezone_name = value.get("timezone") or "timezone unavailable"
        st.caption(f"Normalized: {normalized} ({timezone_name})")
    elif status in {"ambiguous", "unresolved"}:
        st.caption(f"Date resolution: {status}")
    if value.get("evidence"):
        st.caption(f"Evidence: {value['evidence']}")


def render_overview(
    overview_slot,
    *,
    successful: int,
    total: int,
    processed: int,
    priority_count: int,
    open_actions: int,
    event_count: int,
    complete: bool = False,
) -> None:
    if complete:
        email_note = "Reviewed in this report"
        priority_note = "Priority emails"
        action_note = "Tasks not checked off"
        event_note = "Events detected"
    else:
        email_note = f"{processed} of {total} emails finished" if total else "Waiting for email count"
        priority_note = "Identified so far"
        action_note = "Identified so far"
        event_note = "Identified so far"

    with overview_slot.container():
        section_heading("Overview", "Your inbox at a glance")
        m1, m2, m3, m4 = st.columns(4, gap="medium")
        with m1:
            metric_card("Emails analyzed", successful, email_note, link_target="processing-inbox")
        with m2:
            metric_card("Needs attention", priority_count, priority_note, link_target="needs-attention")
        with m3:
            metric_card("Open action items", open_actions, action_note, link_target="action-items")
        with m4:
            metric_card("Upcoming events", event_count, event_note, link_target="upcoming-events")


# =========================================================
# SSE stream — same endpoint and event contract
# =========================================================
def get_daily_report(
    overview_slot,
    *,
    id_token: str | None = None,
) -> dict:
    progress = st.progress(0)
    status = st.empty()
    inbox_section = st.empty()
    with inbox_section.container():
        section_heading(
            "Processing inbox",
            "Results are numbered in inbox order and appear as each analysis finishes.",
        )
        live_results = st.container()
    email_result_slots = []
    final_report = None
    inbox_results = []
    total = 0
    processed = 0
    successful = 0
    priority_count = 0
    open_actions = 0
    event_count = 0

    with requests.get(
        API_URL,
        params={"date": datetime.now(timezone.utc).date().isoformat()},
        stream=True,
        timeout=(CONNECT_TIMEOUT, None),
        headers=report_api_headers(id_token),
    ) as response:
        response.raise_for_status()
        response.encoding = "utf-8"
        for line in response.iter_lines(decode_unicode=True):
            # SSE keep-alive comments and blank lines are not JSON events.
            if not line or not isinstance(line, str) or line.startswith(":") or not line.startswith("data:"):
                continue
            payload = line[5:].strip()
            if not payload:
                continue
            try:
                event = validate_sse_event(json.loads(payload))
            except json.JSONDecodeError as exc:
                raise ValueError("Received invalid JSON from the streaming API.") from exc

            event_type = event.get("type")
            if event_type == "started":
                # Initialize counts and show the report's total email count.
                total = event.get("total", 0)
                with live_results:
                    email_result_slots = [st.empty() for _ in range(total)]
                status.info(f"Processing {total} emails.")
                progress.progress(0)
                render_overview(
                    overview_slot,
                    successful=successful,
                    total=total,
                    processed=processed,
                    priority_count=priority_count,
                    open_actions=open_actions,
                    event_count=event_count,
                )
            elif event_type == "progress":
                # Progress events arrive before analysis finishes for each email.
                total = event.get("total", total)
                current = event.get("current", processed)
                subject = event.get("subject", "Email")
                status.info(f"Analyzing email {current} of {total}: {subject}")
                progress.progress(min(processed / total, 1.0) if total else 0)
            elif event_type == "email_completed":
                # Add this result immediately, then refresh live dashboard metrics.
                processed += 1
                total = event.get("total", total)
                analysis = event.get("analysis") or {}
                successful += 1
                if str(analysis.get("priority", "medium")).lower() in {"high", "medium"}:
                    priority_count += 1
                tasks = as_list(analysis.get("action_items", []))
                open_actions += len(tasks)
                event_count += len(as_list(analysis.get("events", [])))
                subject = event.get("subject", "Email")
                priority = str(analysis.get("priority", "medium")).lower()
                if priority not in {"high", "medium", "low"}:
                    priority = "medium"
                result = {
                    "type": "email_completed",
                    "subject": subject,
                    "priority": priority,
                    "summary": analysis.get("summary") or "No summary available",
                    "action_items": tasks,
                    "current": event.get("current", processed),
                    "total": total,
                }
                inbox_results.append(result)
                current = result["current"]
                if current < 1 or current > len(email_result_slots):
                    raise ValueError(
                        "Received an email result with an invalid inbox position."
                    )
                render_processing_result(email_result_slots[current - 1], result)
                progress.progress(min(processed / total, 1.0) if total else 0)
                status.info(f"Analyzed {processed} of {total} emails.")
                render_overview(
                    overview_slot,
                    successful=successful,
                    total=total,
                    processed=processed,
                    priority_count=priority_count,
                    open_actions=open_actions,
                    event_count=event_count,
                )
            elif event_type == "email_error":
                # Failed messages count as processed, but not successful analyses.
                processed += 1
                total = event.get("total", total)
                result = {
                    "type": "email_error",
                    "subject": event.get("subject", "Email"),
                    "message": event.get("message", "Unknown error"),
                    "current": event.get("current", processed),
                    "total": total,
                }
                inbox_results.append(result)
                current = result["current"]
                if current < 1 or current > len(email_result_slots):
                    raise ValueError(
                        "Received an email error with an invalid inbox position."
                    )
                render_processing_result(email_result_slots[current - 1], result)
                status.warning(f"Could not analyze '{result['subject']}': {result['message']}")
                progress.progress(min(processed / total, 1.0) if total else 0)
                render_overview(
                    overview_slot,
                    successful=successful,
                    total=total,
                    processed=processed,
                    priority_count=priority_count,
                    open_actions=open_actions,
                    event_count=event_count,
                )
            elif event_type == "completed":
                # Keep the final backend report as the source of truth for totals.
                final_report = event.get("report")
                progress.progress(1.0)
                if event.get("status") == "partial":
                    status.warning(
                        f"Report generated with {event.get('failed', 0)} email(s) "
                        "that could not be analyzed."
                    )
                else:
                    status.success("Daily report generated successfully.")
                if isinstance(final_report, dict):
                    report_total = get_report_count(final_report, "total_emails", successful)
                    report_priorities = as_list(get_report_value(final_report, "priority_emails", []))
                    report_actions = as_list(get_report_value(final_report, "action_items", []))
                    report_events = as_list(get_report_value(final_report, "events", []))
                    render_overview(
                        overview_slot,
                        successful=report_total,
                        total=total,
                        processed=processed,
                        priority_count=len(report_priorities),
                        open_actions=len(report_actions),
                        event_count=len(report_events),
                        complete=True,
                    )
            elif event_type == "error":
                raise RuntimeError(event.get("message", "Report generation failed."))

    if not isinstance(final_report, dict):
        raise ValueError("The stream ended before a valid final report was received.")

    inbox_section.empty()
    # Save per-email results so Streamlit reruns can render them without reconnecting.
    inbox_results.sort(key=lambda result: result["current"])
    st.session_state.processing_inbox_results = inbox_results
    return final_report


def _get_history_payload(path: str, id_token: str | None) -> dict:
    response = requests.get(
        f"{API_BASE_URL}{path}",
        timeout=(CONNECT_TIMEOUT, 30),
        headers=report_api_headers(id_token),
    )
    response.raise_for_status()
    payload = response.json()
    if not isinstance(payload, dict):
        raise ValueError("The history API returned an invalid response.")
    return payload


def render_history_page(id_token: str | None) -> None:
    st.title("Analysis History")
    st.caption("Saved actionable highlights from the latest seven UTC calendar days.")

    try:
        history_payload = _get_history_payload(
            "/daily-report/history",
            id_token,
        )
        reports = history_payload.get("reports")
        if not isinstance(reports, list):
            raise ValueError("The history API returned an invalid report list.")
        if any(
            not isinstance(item, dict)
            or not isinstance(item.get("date"), str)
            or item.get("status") not in {"completed", "partial"}
            or not isinstance(item.get("total_emails"), int)
            for item in reports
        ):
            raise ValueError("The history API returned an invalid report entry.")
        if not reports:
            st.info("No saved reports are available for the last seven days.")
            return

        report_dates = [item["date"] for item in reports]
        report_by_date = {item["date"]: item for item in reports}
        selected_date = st.selectbox(
            "Report date",
            report_dates,
            format_func=lambda value: (
                f"{value} · {report_by_date[value]['status']} · "
                f"{report_by_date[value]['total_emails']} emails"
            ),
        )
        detail = _get_history_payload(
            f"/daily-report/history/{selected_date}",
            id_token,
        )
    except requests.exceptions.HTTPError as exc:
        if (
            id_token is not None
            and exc.response is not None
            and exc.response.status_code == 401
        ):
            clear_report_state(st.session_state)
            st.info("Your sign-in expired or is no longer valid. Sign in again.")
            st.logout()
            st.stop()
        st.error("Could not load report history from the backend.")
        return
    except requests.exceptions.RequestException:
        st.error("Could not connect to the report history service.")
        return
    except ValueError as exc:
        st.error(f"Could not load report history: {exc}")
        return

    report = detail.get("report")
    if (
        detail.get("date") != selected_date
        or detail.get("status") not in {"completed", "partial"}
        or not isinstance(report, dict)
    ):
        st.error("The history API returned an invalid report.")
        return

    st.subheader(selected_date)
    if detail["status"] == "partial":
        st.warning("This report contains analyses that completed successfully; some emails failed.")
    else:
        st.success(f"{detail.get('total_emails', 0)} emails analyzed.")

    sections = (
        ("Important Updates", "important_updates", "summary"),
        ("Priority Emails", "priority_emails", "summary"),
        ("Action Items", "action_items", "task"),
        ("Deadlines", "deadlines", "deadline"),
        ("Events", "events", "event"),
    )
    for title, key, label in sections:
        section_heading(title)
        items = as_list(report.get(key))
        if not items:
            empty_state(f"No {title.lower()} were saved for this date.")
            continue
        for item in items:
            record = normalize_record(item)
            with st.container(border=True):
                if key == "priority_emails":
                    priority = str(record.get("priority", "medium")).lower()
                    if priority not in {"low", "medium", "high"}:
                        priority = "medium"
                    st.markdown(
                        f'<span class="priority-badge priority-{priority}">'
                        f'{priority.upper()} PRIORITY</span>',
                        unsafe_allow_html=True,
                    )
                st.write(record.get(label) or "No details available.")
                if record.get("deadline"):
                    st.caption(f"Deadline: {record['deadline']}")
                if record.get("email_id"):
                    st.caption(email_reference(record))
                render_date_details(
                    record.get("structured_deadline")
                    or record.get("date_details")
                )


# =========================================================
# Sidebar
# =========================================================
with st.sidebar:
    st.markdown("## Email Command Center")
    st.caption("Your daily inbox briefing")
    if auth_settings.auth_mode == "clerk":
        profile_name, profile_email = get_oidc_profile(st.user)
        st.markdown("### Profile")
        with st.container(border=True):
            st.markdown(f"**{escape(profile_name or 'Your account')}**")
            st.caption(profile_email or "Signed in with Clerk")
            st.link_button(
                "Manage account",
                build_account_portal_url(
                    str(auth_settings.clerk_user_profile_url),
                    str(auth_settings.clerk_streamlit_return_url),
                    [
                        str(party)
                        for party in auth_settings.clerk_authorized_parties
                    ],
                ),
                use_container_width=True,
            )
        st.markdown("### Gmail")
        try:
            gmail_status = fetch_gmail_authorization_status(
                API_BASE_URL,
                api_id_token or "",
            )
        except requests.exceptions.HTTPError as exc:
            if exc.response is not None and exc.response.status_code == 401:
                clear_report_state(st.session_state)
                st.info("Your sign-in expired or is no longer valid. Sign in again.")
                st.logout()
                st.stop()
            st.warning("Gmail connection status is temporarily unavailable.")
        except (requests.exceptions.RequestException, StreamlitAuthError):
            st.warning("Gmail connection status is temporarily unavailable.")
        else:
            if gmail_status["connected"]:
                st.success("Gmail is connected.")
                if st.button("Disconnect Gmail", use_container_width=True):
                    try:
                        disconnect_gmail_account(
                            API_BASE_URL,
                            api_id_token or "",
                        )
                    except requests.exceptions.HTTPError as exc:
                        if exc.response is not None and exc.response.status_code == 401:
                            clear_report_state(st.session_state)
                            st.info(
                                "Your sign-in expired or is no longer valid. "
                                "Sign in again."
                            )
                            st.logout()
                            st.stop()
                        st.error("Gmail could not be disconnected.")
                    except requests.exceptions.RequestException:
                        st.error("Gmail could not be disconnected.")
                    else:
                        clear_report_state(st.session_state)
                        st.rerun()
            else:
                st.warning(
                    "Reconnect Google with Gmail read access."
                    if gmail_status["requires_reconnect"]
                    else "Connect a Google account to enable Gmail reports."
                )
                st.link_button(
                    "Connect or reconnect Google",
                    build_account_portal_url(
                        str(auth_settings.clerk_user_profile_url),
                        str(auth_settings.clerk_streamlit_return_url),
                        [
                            str(party)
                            for party in auth_settings.clerk_authorized_parties
                        ],
                    ),
                    use_container_width=True,
                )
            if st.button("Refresh Gmail connection status", use_container_width=True):
                st.rerun()
        if st.button("Sign out", use_container_width=True):
            clear_report_state(st.session_state)
            st.logout()
    st.divider()
    st.markdown("### Workspace")
    selected_page = st.session_state.get("selected_report_page", "Daily Report")
    if selected_page == "History":
        if st.button("Back to Daily Report", key="show_daily_report", use_container_width=True):
            st.session_state.selected_report_page = "Daily Report"
            st.rerun()
    else:
        selected_page = "Daily Report"
        if st.button("View History", key="show_history", use_container_width=True):
            st.session_state.selected_report_page = "History"
            st.rerun()
    st.divider()
    st.caption("AI-generated insights can be imperfect. Verify important details in the original email.")


if selected_page == "History":
    render_history_page(api_id_token)
    st.stop()


# =========================================================
# Header
# =========================================================
st.markdown('<div class="eyebrow">YOUR WORKDAY, AT A GLANCE</div>', unsafe_allow_html=True)
header_left, header_right = st.columns([5, 1.4], vertical_alignment="center")
with header_left:
    st.title("Email Personal Assistant")
    st.markdown('<div class="subtitle">A focused view of what matters, what needs action, and what is coming up.</div>', unsafe_allow_html=True)
with header_right:
    st.caption(
        f"Report view · {datetime.now(timezone.utc).strftime('%d %b %Y')} UTC"
    )
    if st.button("↻ Refresh", use_container_width=True):
        # Clear the cached report and task state to trigger a fresh backend request.
        st.session_state.pop("daily_report", None)
        st.session_state.pop("report_error", None)
        st.session_state.pop("processing_inbox_results", None)
        for key in list(st.session_state.keys()):
            if isinstance(key, str) and key.startswith("task_done_"):
                del st.session_state[key]
        st.rerun()


# =========================================================
# Overview
# =========================================================
overview_slot = st.empty()
if "daily_report" in st.session_state:
    report = st.session_state.daily_report
    total = get_report_count(report, "total_emails")
    priority_emails = as_list(get_report_value(report, "priority_emails", []))
    actions = as_list(get_report_value(report, "action_items", []))
    events = as_list(get_report_value(report, "events", []))
    remaining = sum(
        not st.session_state.get(f"task_done_{i}", False)
        for i, _ in enumerate(actions)
    )
    render_overview(
        overview_slot,
        successful=total,
        total=total,
        processed=total,
        priority_count=len(priority_emails),
        open_actions=remaining,
        event_count=len(events),
        complete=True,
    )
else:
    render_overview(
        overview_slot,
        successful=0,
        total=0,
        processed=0,
        priority_count=0,
        open_actions=0,
        event_count=0,
    )


# =========================================================
# Generate or reuse report
# =========================================================
if st.session_state.report_in_progress:
    # Streamlit reruns this script after interactions; reuse a saved report until refresh.
    try:
        with st.spinner("Connecting to the email processing pipeline…"):
            st.session_state.daily_report = get_daily_report(
                overview_slot,
                id_token=api_id_token,
            )
    except requests.exceptions.ConnectionError:
        st.session_state.report_error = "Unable to connect to FastAPI. Make sure the backend is running at http://127.0.0.1:8000."
    except requests.exceptions.Timeout:
        st.session_state.report_error = "The connection timed out. Check the FastAPI and Ollama logs."
    except requests.exceptions.HTTPError as exc:
        if (
            api_id_token is not None
            and exc.response is not None
            and exc.response.status_code == 401
        ):
            clear_report_state(st.session_state)
            st.info("Your sign-in expired or is no longer valid. Sign in again.")
            st.logout()
            st.stop()
        st.session_state.report_error = f"The backend returned an HTTP error: {exc}"
    except requests.exceptions.RequestException as exc:
        st.session_state.report_error = f"Could not connect to the backend: {exc}"
    except (ValueError, TypeError, AttributeError, RuntimeError) as exc:
        st.session_state.report_error = f"Could not generate the report: {exc}"
    finally:
        st.session_state.report_in_progress = False
        st.rerun()

if "report_error" in st.session_state:
    st.error(st.session_state.report_error)
    st.info("Resolve the issue, then use **Refresh report** to try again.")
elif "daily_report" in st.session_state:
    st.markdown('<div id="processing-inbox"></div>', unsafe_allow_html=True)
    with st.expander("Processing inbox", expanded=False):
        st.markdown(
            "Results are numbered in inbox order and appear as each analysis finishes."
        )
        for result in st.session_state.get("processing_inbox_results", []):
            if result["type"] == "email_error":
                st.warning(f"Could not analyze '{result['subject']}': {result['message']}")
                st.caption(f"Email {result['current']} of {result['total']}")
                continue
            with st.container(border=True):
                st.markdown(f"**{result['subject']}**")
                st.markdown(
                    f'<span class="priority-badge priority-{result["priority"]}">{result["priority"].upper()} PRIORITY</span>',
                    unsafe_allow_html=True,
                )
                st.write(result["summary"])
                if result["action_items"]:
                    st.caption("Action items identified")
                    for task_item in result["action_items"]:
                        task = normalize_record(task_item).get("task", task_item)
                        st.write(f"- {task}")
                st.caption(f"Email {result['current']} of {result['total']}")

    report = st.session_state.daily_report
    total = get_report_value(report, "total_emails", 0)
    important = [normalize_record(x) for x in as_list(get_report_value(report, "important_updates", []))]
    actions = [normalize_record(x) for x in as_list(get_report_value(report, "action_items", []))]
    deadlines = [normalize_record(x) for x in as_list(get_report_value(report, "deadlines", []))]
    events = [normalize_record(x) for x in as_list(get_report_value(report, "events", []))]
    priority_emails = [normalize_record(x) for x in as_list(get_report_value(report, "priority_emails", []))]

    st.markdown("")
    st.divider()

    # Needs attention — surface the most important content first.
    st.markdown('<div id="needs-attention"></div>', unsafe_allow_html=True)
    section_heading("Needs Attention", "Start here: emails the assistant marked as high priority.")
    urgent = [x for x in priority_emails if str(x.get("priority", "medium")).lower() == "high"]
    attention_items = urgent or priority_emails[:3]
    if attention_items:
        for item in attention_items:
            priority = str(item.get("priority", "medium")).lower()
            if priority not in {"high", "medium", "low"}:
                priority = "medium"
            with st.container(border=True):
                top = st.columns([4, 1])
                with top[0]:
                    st.markdown(f"<span class='priority-badge priority-{priority}'>{priority.upper()} PRIORITY</span>", unsafe_allow_html=True)
                with top[1]:
                    st.caption(email_reference(item))
                st.write(item.get("summary") or "No summary available")
    else:
        empty_state("No priority emails were identified. Your inbox looks clear.")

    st.markdown("")
    st.divider()

    # Task list with session-scoped checkboxes.
    st.markdown('<div id="action-items"></div>', unsafe_allow_html=True)
    section_heading("Action Items", "Check off tasks as you complete them. Checkmarks are kept for this Streamlit session only.")
    if actions:
        for i, item in enumerate(actions):
            task = str(item.get("task") or "Untitled task")
            deadline = item.get("deadline")
            reference = email_reference(item)
            with st.container(border=True):
                c1, c2 = st.columns([5, 1])
                with c1:
                    st.checkbox(task, key=f"task_done_{i}",)
                    metadata = []
                    if deadline:
                        metadata.append(f"Due: {deadline}")
                    metadata.append(reference)
                    st.caption(" · ".join(metadata))
                    render_date_details(item.get("structured_deadline"))
                with c2:
                    st.markdown("<div style='height:.35rem'></div>", unsafe_allow_html=True)
                    st.caption("Completed" if st.session_state.get(f"task_done_{i}", False) else "To do")
    else:
        empty_state("No action items were identified in this report.")

    st.markdown("")
    st.divider()

    # Deadlines and calendar events side-by-side.
    schedule_left, schedule_right = st.columns(2, gap="large")
    with schedule_left:
        section_heading("Deadlines", "Dates and deliverables to keep track of.")
        if deadlines:
            for item in deadlines:
                with st.container(border=True):
                    st.markdown(f"**{item.get('deadline') or 'Date unspecified'}**")
                    st.caption(email_reference(item))
                    render_date_details(item.get("date_details"))
        else:
            empty_state("No deadlines found.")
    with schedule_right:
        st.markdown('<div id="upcoming-events"></div>', unsafe_allow_html=True)
        section_heading("Upcoming Events", "Meetings and scheduled commitments.")
        if events:
            for item in events:
                with st.container(border=True):
                    st.write(item.get("event") or "Unspecified event")
                    st.caption(email_reference(item))
                    render_date_details(item.get("date_details"))
        else:
            empty_state("No upcoming events found.")

    st.markdown("")
    st.divider()

    # All important updates, including items not classified as priority.
    section_heading("Important Updates", "Useful information from your inbox that may not require an immediate task.")
    if important:
        for item in important:
            with st.container(border=True):
                st.write(item.get("summary") or "No summary available")
                st.caption(email_reference(item))
    else:
        empty_state("No additional important updates were found.")

    with st.expander("View all priority emails"):
        if priority_emails:
            for item in priority_emails:
                priority = str(item.get("priority", "medium")).lower()
                if priority not in {"high", "medium", "low"}:
                    priority = "medium"
                with st.container(border=True):
                    st.markdown(f"<span class='priority-badge priority-{priority}'>{priority.upper()} PRIORITY</span>", unsafe_allow_html=True)
                    st.write(item.get("summary") or "No summary available")
                    st.caption(email_reference(item))
        else:
            empty_state("No priority emails were identified.")

    st.divider()
    st.caption("Generated from the emails available to the assistant. Verify important deadlines and commitments against the original email.")