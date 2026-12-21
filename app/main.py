"""Defines the FastAPI application and exposes daily email report APIs."""

import asyncio
import json
import logging
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from datetime import date, datetime, timezone
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Query, Request, status
from fastapi.responses import StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import SecretStr
from sqlalchemy.exc import SQLAlchemyError
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.responses import FileResponse, Response
from starlette.types import ASGIApp, Receive, Scope, Send

from app.authentication import ClerkTokenVerifier, get_report_subject
from app.db.repository import EmailRepository
from app.db.session import get_database_url
from app.logging_config import configure_logging
from app.models.analysis import EmailAnalysis
from app.models.email import Email
from app.observability import (
    flush_tracing,
    open_tracing,
    report_trigger_scope,
    synthetic_content_capture_scope,
)
from app.services.ai_agent import (
    EmailAnalysisRuntime,
    analyze_email,
    open_email_analysis_runtime,
)
from app.services.gmail_assistant import (
    EmailAssistantRequest,
    answer_email_question,
)
from app.services.gmail_client import GmailClientError
from app.services.email_background_worker import run_local_email_polling_worker
from app.services.clerk_gmail import (
    ClerkGoogleAccountClient,
    ClerkGoogleAccountConfigurationError,
    ClerkGoogleAccountError,
    ClerkGoogleAccountUnavailable,
    GoogleAuthorizationRevoked,
    GmailScopeNotGranted,
    GoogleAccountNotConnected,
    GMAIL_READONLY_SCOPE,
)
from app.settings import AuthSettings, ClerkBackendSettings, LangfuseSettings
from app.services.report_generator import generate_daily_report
from app.workflows import email_report


configure_logging()
logger = logging.getLogger(__name__)
WEB_ROOT = Path(__file__).resolve().parents[1] / "UI" / "web"


@asynccontextmanager
async def lifespan(application: FastAPI) -> AsyncGenerator[None, None]:
    auth_settings = AuthSettings()
    if auth_settings.app_env == "production":
        get_database_url()
    application.state.auth_settings = auth_settings
    if auth_settings.auth_mode == "clerk":
        application.state.clerk_token_verifier = ClerkTokenVerifier(auth_settings)
        backend_settings = ClerkBackendSettings()  # type: ignore[call-arg]
        application.state.clerk_google_account_client = ClerkGoogleAccountClient(
            backend_settings.clerk_secret_key
        )

    try:
        langfuse_settings = LangfuseSettings()
        if (
            auth_settings.app_env == "production"
            and langfuse_settings.capture_content_on_failure
        ):
            raise ValueError(
                "LANGFUSE_CAPTURE_CONTENT_ON_FAILURE requires APP_ENV=development."
            )
        application.state.langfuse_settings = langfuse_settings
        with open_tracing(langfuse_settings):
            async with open_email_analysis_runtime() as runtime:
                application.state.email_analysis_runtime = runtime
                polling_task: asyncio.Task[None] | None = None
                if auth_settings.gmail_local_oauth_enabled:
                    polling_task = asyncio.create_task(
                        run_local_email_polling_worker(runtime)
                    )
                    application.state.email_polling_task = polling_task
                try:
                    yield
                finally:
                    if polling_task is not None:
                        polling_task.cancel()
                        await asyncio.gather(polling_task, return_exceptions=True)
                        del application.state.email_polling_task
                    del application.state.email_analysis_runtime
    finally:
        if hasattr(application.state, "clerk_token_verifier"):
            del application.state.clerk_token_verifier
        if hasattr(application.state, "clerk_google_account_client"):
            del application.state.clerk_google_account_client
        if hasattr(application.state, "langfuse_settings"):
            del application.state.langfuse_settings
        del application.state.auth_settings


app = FastAPI(
    title="AI Email Personal Assistant",
    description="AI email assistant using Microsoft Agent Framework",
    lifespan=lifespan,
)


class RuntimeTrustedHostMiddleware:
    """Apply the validated host allowlist loaded by the application lifespan."""

    def __init__(self, application: ASGIApp) -> None:
        self.application = application

    async def __call__(
        self,
        scope: Scope,
        receive: Receive,
        send: Send,
    ) -> None:
        if scope["type"] not in {"http", "websocket"}:
            await self.application(scope, receive, send)
            return

        application = scope.get("app")
        settings: AuthSettings | None = getattr(
            getattr(application, "state", None),
            "auth_settings",
            None,
        )
        if settings is None:
            response = Response(
                "Application security configuration is unavailable.",
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            )
            await response(scope, receive, send)
            return

        middleware = TrustedHostMiddleware(
            self.application,
            allowed_hosts=settings.effective_api_trusted_hosts,
        )
        await middleware(scope, receive, send)


app.add_middleware(RuntimeTrustedHostMiddleware)
app.mount("/static", StaticFiles(directory=WEB_ROOT), name="static")


@app.get("/")
def root():
    return FileResponse(WEB_ROOT / "index.html")


@app.get("/frontend-config")
def frontend_config(request: Request):
    """Return only public settings needed to initialize the browser application."""
    settings: AuthSettings | None = getattr(
        request.app.state,
        "auth_settings",
        None,
    )
    if settings is None:
        settings = AuthSettings()

    if settings.auth_mode != "clerk":
        return {
            "auth_mode": settings.auth_mode,
            "gmail_local_oauth_enabled": settings.gmail_local_oauth_enabled,
        }

    if settings.clerk_publishable_key is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Clerk frontend sign-in is not configured.",
        )

    return {
        "auth_mode": settings.auth_mode,
        "gmail_local_oauth_enabled": False,
        "clerk": {
            "publishable_key": settings.clerk_publishable_key,
            "jwt_template": settings.clerk_jwt_template,
            "user_profile_url": str(settings.clerk_user_profile_url),
            "authorized_parties": [
                str(party).rstrip("/")
                for party in settings.clerk_authorized_parties
            ],
        },
    }


def _require_clerk_subject(subject: str | None) -> str:
    if subject is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Gmail account management is available only in Clerk mode.",
        )
    return subject


def _get_clerk_google_account_client(request: Request) -> ClerkGoogleAccountClient:
    client: ClerkGoogleAccountClient | None = getattr(
        request.app.state,
        "clerk_google_account_client",
        None,
    )
    if client is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Gmail authorization is not configured.",
        )
    return client


async def _report_gmail_credentials(
    request: Request,
    subject: str | None,
) -> tuple[SecretStr | None, bool]:
    settings: AuthSettings = request.app.state.auth_settings
    if settings.auth_mode == "development":
        return None, settings.gmail_local_oauth_enabled

    user_id = _require_clerk_subject(subject)
    client = _get_clerk_google_account_client(request)
    try:
        credential = await client.get_google_credential(user_id)
    except GoogleAuthorizationRevoked as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Google authorization has expired or was revoked. Reconnect Gmail.",
        ) from exc
    except GoogleAccountNotConnected as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Connect a Google account before generating a report.",
        ) from exc
    except GmailScopeNotGranted as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Reconnect Google and grant Gmail read access.",
        ) from exc
    except ClerkGoogleAccountConfigurationError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Gmail authorization is not configured correctly.",
        ) from exc
    except ClerkGoogleAccountUnavailable as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Gmail authorization provider is temporarily unavailable.",
        ) from exc
    except ClerkGoogleAccountError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Gmail authorization could not be retrieved.",
        ) from exc

    return credential.access_token, False


@app.get(
    "/gmail/authorization",
)
async def gmail_authorization_status(
    request: Request,
    subject: str | None = Depends(get_report_subject),
):
    """Return Gmail connection status without returning its access token."""
    user_id = _require_clerk_subject(subject)
    client = _get_clerk_google_account_client(request)
    try:
        credential = await client.get_google_credential(user_id)
    except GoogleAuthorizationRevoked:
        return {
            "connected": False,
            "requires_reconnect": True,
            "granted_scopes": [],
            "required_scopes": [GMAIL_READONLY_SCOPE],
        }
    except GoogleAccountNotConnected:
        return {
            "connected": False,
            "requires_reconnect": False,
            "granted_scopes": [],
            "required_scopes": [GMAIL_READONLY_SCOPE],
        }
    except GmailScopeNotGranted as exc:
        return {
            "connected": False,
            "requires_reconnect": True,
            "granted_scopes": list(exc.scopes),
            "required_scopes": [GMAIL_READONLY_SCOPE],
        }
    except ClerkGoogleAccountConfigurationError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Gmail authorization is not configured correctly.",
        ) from exc
    except ClerkGoogleAccountUnavailable as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Gmail authorization provider is temporarily unavailable.",
        ) from exc
    except ClerkGoogleAccountError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Gmail authorization status could not be retrieved.",
        ) from exc

    return {
        "connected": True,
        "requires_reconnect": False,
        "granted_scopes": list(credential.scopes),
        "required_scopes": [GMAIL_READONLY_SCOPE],
    }


@app.delete(
    "/gmail/authorization",
)
async def disconnect_gmail_account(
    request: Request,
    subject: str | None = Depends(get_report_subject),
):
    """Disconnect the caller's linked Google account through Clerk."""
    user_id = _require_clerk_subject(subject)
    client = _get_clerk_google_account_client(request)
    try:
        disconnected = await client.disconnect_google_account(user_id)
    except ClerkGoogleAccountConfigurationError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Gmail authorization is not configured correctly.",
        ) from exc
    except ClerkGoogleAccountUnavailable as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Gmail authorization provider is temporarily unavailable.",
        ) from exc
    except ClerkGoogleAccountError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Gmail account could not be disconnected.",
        ) from exc
    return {"disconnected": disconnected}


def _daily_history_scope(subject: str | None) -> tuple[EmailRepository, str]:
    try:
        mailbox_key = (
            email_report.mailbox_key_for_subject(subject)
            if subject is not None
            else email_report.mailbox_key_from_env()
        )
        repository = email_report.create_repository_from_env()
        repository.purge_expired_data()
        return repository, mailbox_key
    except (email_report.RepositoryConfigurationError, SQLAlchemyError) as exc:
        logger.error(
            "Daily report history access failed; error_type=%s.",
            type(exc).__name__,
        )
        raise HTTPException(
            status_code=500,
            detail="Daily report history could not be accessed.",
        ) from exc


@app.get("/daily-report/history")
async def list_daily_report_history(
    subject: str | None = Depends(get_report_subject),
):
    """List saved report dates for the authenticated mailbox."""
    repository, mailbox_key = _daily_history_scope(subject)
    return {"reports": repository.list_daily_history(mailbox_key)}


@app.get("/daily-report/history/{report_date}")
async def get_daily_report_history(
    report_date: date,
    subject: str | None = Depends(get_report_subject),
):
    """Return one saved report snapshot for the authenticated mailbox."""
    repository, mailbox_key = _daily_history_scope(subject)
    record = repository.get_daily_history(mailbox_key, report_date)
    if record is None:
        raise HTTPException(
            status_code=404,
            detail="No saved report exists for that date.",
        )
    return record


@app.get("/daily-report/analyses")
async def list_saved_daily_analyses(
    selected_date: date | None = Query(default=None, alias="date"),
    subject: str | None = Depends(get_report_subject),
):
    """Return saved per-email analyses without fetching or processing Gmail."""
    report_date = selected_date or datetime.now(timezone.utc).date()
    try:
        mailbox_key = (
            email_report.mailbox_key_for_subject(subject)
            if subject is not None
            else email_report.mailbox_key_from_env()
        )
        repository = email_report.create_repository_from_env()
        emails = repository.list_saved_analyses(mailbox_key, report_date)
        report = generate_daily_report([
            EmailAnalysis.model_validate(item["analysis"])
            for item in emails
        ])
    except (email_report.RepositoryConfigurationError, SQLAlchemyError) as exc:
        logger.error(
            "Saved email analyses could not be accessed; error_type=%s.",
            type(exc).__name__,
        )
        raise HTTPException(
            status_code=500,
            detail="Saved email analyses could not be accessed.",
        ) from exc

    return {
        "date": report_date.isoformat(),
        "total_emails": len(emails),
        "emails": emails,
        "report": report.model_dump(mode="json"),
    }


@app.get("/daily-report")
async def daily_report(
    request: Request,
    selected_date: date | None = Query(default=None, alias="date"),
    subject: str | None = Depends(get_report_subject),
):
    """Process source emails for an optional UTC date and return a full report."""
    access_token, allow_local_oauth = await _report_gmail_credentials(
        request,
        subject,
    )
    try:
        with report_trigger_scope("api"):
            runtime: EmailAnalysisRuntime | None = getattr(
                app.state,
                "email_analysis_runtime",
                None,
            )
            if runtime is None:
                return await email_report.generate_report(
                    selected_date,
                    gmail_access_token=access_token,
                    allow_local_gmail_oauth=allow_local_oauth,
                    owner_subject=subject,
                )
            return await email_report.generate_report(
                selected_date,
                analysis_runtime=runtime,
                gmail_access_token=access_token,
                allow_local_gmail_oauth=allow_local_oauth,
                owner_subject=subject,
            )
    except email_report.ReportWorkflowError as exc:
        logger.error(
            "Failed while %s. Failed to generate daily report; error_type=%s.",
            exc.stage,
            email_report.error_type_summary(exc.__cause__ or exc),
        )
        raise HTTPException(
            status_code=500,
            detail="Daily report could not be generated. Check the server logs.",
        ) from exc
    except Exception as exc:
        logger.error(
            "Unexpected daily report failure; error_type=%s.",
            email_report.error_type_summary(exc),
        )
        raise HTTPException(
            status_code=500,
            detail="Daily report could not be generated. Check the server logs.",
        ) from exc


@app.post("/email-assistant")
async def email_assistant(
    request: Request,
    payload: EmailAssistantRequest,
    subject: str | None = Depends(get_report_subject),
):
    """Answer an email question through MAF and its request-scoped Gmail tool."""
    access_token, allow_local_oauth = await _report_gmail_credentials(
        request,
        subject,
    )
    runtime: EmailAnalysisRuntime | None = getattr(
        app.state,
        "email_analysis_runtime",
        None,
    )
    try:
        if runtime is None:
            async with open_email_analysis_runtime() as temporary_runtime:
                answer = await answer_email_question(
                    temporary_runtime,
                    payload.question,
                    access_token=access_token,
                    allow_local_oauth=allow_local_oauth,
                )
        else:
            answer = await answer_email_question(
                runtime,
                payload.question,
                access_token=access_token,
                allow_local_oauth=allow_local_oauth,
            )
    except GmailClientError as exc:
        logger.warning(
            "Email assistant Gmail retrieval failed; error_type=%s.",
            type(exc).__name__,
        )
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Gmail search could not be completed.",
        ) from exc
    except Exception as exc:
        logger.error(
            "Email assistant request failed; error_type=%s.",
            type(exc).__name__,
        )
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="The email assistant could not complete the request.",
        ) from exc

    return {"answer": answer}


@app.post("/debug/langfuse-synthetic-trace")
async def langfuse_synthetic_trace(request: Request):
    """Create one local-only Langfuse trace from a fixed synthetic email."""
    auth_settings: AuthSettings = request.app.state.auth_settings
    tracing_settings: LangfuseSettings = request.app.state.langfuse_settings
    client_host = request.client.host if request.client is not None else None
    if (
        auth_settings.app_env != "development"
        or not tracing_settings.enabled
        or not tracing_settings.capture_synthetic_content
        or client_host not in {"127.0.0.1", "::1"}
    ):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Synthetic trace testing is not enabled.",
        )

    runtime: EmailAnalysisRuntime | None = getattr(
        request.app.state,
        "email_analysis_runtime",
        None,
    )
    if runtime is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="The email analysis runtime is unavailable.",
        )

    synthetic_email = Email(
        id="synthetic-langfuse-test",
        sender="sender@example.invalid",
        subject="Synthetic Langfuse tracing test",
        received_at=datetime(2030, 1, 14, 9, 0, tzinfo=timezone.utc),
        body=(
            "This is synthetic test content. Please review the sample plan by "
            "January 15, 2030, and attend a sample project meeting on January "
            "16, 2030 at 10:00 UTC."
        ),
    )
    try:
        with synthetic_content_capture_scope():
            await analyze_email(synthetic_email, runtime=runtime)
        if not flush_tracing():
            raise RuntimeError("The Langfuse trace could not be flushed.")
    except Exception as exc:
        logger.warning(
            "Synthetic Langfuse trace failed; error_type=%s.",
            type(exc).__name__,
        )
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="The synthetic Langfuse trace could not be completed.",
        ) from exc

    return {"message": "Synthetic Langfuse trace sent."}


def format_sse(data: dict) -> str:
    """Format one JSON event using the SSE data-field framing."""
    return f"data: {json.dumps(data, default=str)}\n\n"


async def daily_report_event_stream(
    selected_date: date | None = None,
    *,
    gmail_access_token: SecretStr | None = None,
    allow_local_gmail_oauth: bool = False,
    owner_subject: str | None = None,
):
    """Translate typed workflow events into the existing SSE response contract."""
    try:
        runtime: EmailAnalysisRuntime | None = getattr(
            app.state,
            "email_analysis_runtime",
            None,
        )
        if runtime is None:
            events = email_report.stream_report_events(
                selected_date,
                gmail_access_token=gmail_access_token,
                allow_local_gmail_oauth=allow_local_gmail_oauth,
                owner_subject=owner_subject,
            )
        else:
            events = email_report.stream_report_events(
                selected_date,
                analysis_runtime=runtime,
                gmail_access_token=gmail_access_token,
                allow_local_gmail_oauth=allow_local_gmail_oauth,
                owner_subject=owner_subject,
            )
        try:
            while True:
                try:
                    with report_trigger_scope("api_stream"):
                        event = await events.__anext__()
                except StopAsyncIteration:
                    break
                if isinstance(event, email_report.WorkflowStarted):
                    yield format_sse({
                        "type": "started",
                        "total": event.total,
                        "message": f"Loaded {event.total} emails.",
                    })
                elif isinstance(event, email_report.EmailStarted):
                    yield format_sse({
                        "type": "progress",
                        "current": event.index,
                        "total": event.total,
                        "subject": event.email.subject,
                        "message": f"Analyzing email {event.index} of {event.total}.",
                    })
                elif isinstance(event, email_report.WorkflowHeartbeat):
                    yield ": keep-alive\n\n"
                elif isinstance(event, email_report.EmailSucceeded):
                    yield format_sse({
                        "type": "email_completed",
                        "current": event.index,
                        "total": event.total,
                        "subject": event.email.subject,
                        "analysis": event.analysis.model_dump(mode="json"),
                    })
                elif isinstance(event, email_report.EmailFailed):
                    logger.error(
                        "Email processing failed index=%d total=%d error_type=%s.",
                        event.index,
                        event.total,
                        email_report.error_type_summary(event.error),
                    )
                    message = (
                        "This email is already being processed by another request."
                        if event.deferred
                        else "Email analysis failed. Check the server logs."
                    )
                    yield format_sse({
                        "type": "email_error",
                        "current": event.index,
                        "total": event.total,
                        "subject": event.email.subject,
                        "message": message,
                    })
                elif isinstance(event, email_report.WorkflowCompleted):
                    yield format_sse({
                        "type": "completed",
                        "status": "partial" if event.failed else "success",
                        "successful": event.successful,
                        "failed": event.failed,
                        "report": event.report.model_dump(mode="json"),
                    })
        finally:
            await events.aclose()
    except Exception as exc:
        if isinstance(exc, email_report.ReportWorkflowError):
            logger.error(
                "Daily report stream failed; stage=%s error_type=%s.",
                exc.stage,
                email_report.error_type_summary(exc.__cause__ or exc),
            )
        else:
            logger.error(
                "Daily report stream failed; error_type=%s.",
                email_report.error_type_summary(exc),
            )
        yield format_sse({
            "type": "error",
            "message": "Daily report could not be generated. Check the server logs.",
        })


@app.get(
    "/daily-report/stream",
)
async def stream_daily_report(
    request: Request,
    selected_date: date | None = Query(default=None, alias="date"),
    subject: str | None = Depends(get_report_subject),
):
    """Expose the report event generator as an SSE HTTP response."""
    access_token, allow_local_oauth = await _report_gmail_credentials(
        request,
        subject,
    )
    return StreamingResponse(
        daily_report_event_stream(
            selected_date,
            gmail_access_token=access_token,
            allow_local_gmail_oauth=allow_local_oauth,
            owner_subject=subject,
        ),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )
