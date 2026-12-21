from datetime import date

from pydantic import SecretStr

from app.models.email import Email
from app.services.ai_agent import (
    EmailAnalysisRuntime,
    open_email_analysis_runtime,
)


class EmailLoadError(ValueError):
    """Raised when loading source emails fails."""


async def _load_with_runtime(
    runtime: EmailAnalysisRuntime,
    selected_date: date | None,
    *,
    access_token: SecretStr | None,
    allow_local_oauth: bool,
) -> list[Email]:
    agent, report_tool = runtime.create_email_report_loader_agent(
        selected_date=selected_date,
        access_token=access_token,
        allow_local_oauth=allow_local_oauth,
    )
    date_text = selected_date.isoformat() if selected_date is not None else "all dates"
    try:
        await agent.run(
            f"Load Gmail messages for the report date scope: {date_text}.",
            function_invocation_kwargs={"gmail_report_tool": report_tool},
        )
    except Exception as exc:
        raise EmailLoadError("The MAF Gmail retrieval tool failed.") from exc

    if report_tool.failure is not None:
        raise EmailLoadError("The MAF Gmail retrieval tool failed.") from (
            report_tool.failure
        )
    if report_tool.emails is None:
        raise EmailLoadError(
            "The MAF agent did not invoke the Gmail report retrieval tool."
        )
    return report_tool.emails


async def load_emails(
    selected_date: date | None = None,
    *,
    access_token: SecretStr | None = None,
    allow_local_oauth: bool = False,
    runtime: EmailAnalysisRuntime | None = None,
) -> list[Email]:
    """Load report emails only through the MAF-registered Gmail tool."""
    if runtime is not None:
        return await _load_with_runtime(
            runtime,
            selected_date,
            access_token=access_token,
            allow_local_oauth=allow_local_oauth,
        )

    async with open_email_analysis_runtime() as temporary_runtime:
        return await _load_with_runtime(
            temporary_runtime,
            selected_date,
            access_token=access_token,
            allow_local_oauth=allow_local_oauth,
        )
