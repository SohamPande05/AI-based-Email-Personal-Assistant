'''Defines Pydantic models for email analysis and daily reports.'''
from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator


class DateReference(BaseModel):
    """A date or scheduled time tied to source evidence."""

    original_phrase: str
    normalized_date: date | None = None
    normalized_datetime: datetime | None = None
    evidence: str | None = None
    resolution_status: Literal["resolved", "ambiguous", "unresolved"] = "unresolved"
    timezone: str = "Asia/Kolkata"

    @model_validator(mode="after")
    def validate_resolution(self):
        if self.normalized_datetime is not None:
            if (
                self.normalized_datetime.tzinfo is None
                or self.normalized_datetime.utcoffset() is None
            ):
                raise ValueError("normalized_datetime must be timezone-aware.")
            if self.normalized_date is not None:
                raise ValueError(
                    "A date reference cannot have both normalized date and datetime."
                )
        has_normalized_value = (
            self.normalized_date is not None
            or self.normalized_datetime is not None
        )
        if (self.resolution_status == "resolved") != has_normalized_value:
            raise ValueError(
                "Only resolved date references may contain a normalized value."
            )
        return self


class ActionItem(BaseModel):
    task: str = Field(
        description="Action the user needs to take"
    )

    deadline: str | None = Field(
        default=None,
        description="Deadline for the action, if mentioned"
    )
    structured_deadline: DateReference | None = None


class AnalysisActionItem(BaseModel):
    task: str = Field(description="Action the user needs to take")
    deadline: str | None = Field(
        default=None,
        description="Deadline for the action, if mentioned",
    )


class EmailTriageFields(BaseModel):
    summary: str = Field(description="Short summary of the email")
    category: Literal["work", "personal", "finance", "education", "other"]
    is_important: bool
    priority: Literal["low", "medium", "high"]


class EmailDetailsFields(BaseModel):
    action_items: list[AnalysisActionItem] = Field(default_factory=list)
    deadlines: list[str] = Field(default_factory=list)
    events: list[str] = Field(default_factory=list)


class _EmailAnalysisBase(BaseModel):
    summary: str = Field(
        description="Short summary of the email"
    )

    category: Literal[
        "work",
        "personal",
        "finance",
        "education",
        "other"
    ]

    is_important: bool = Field(
        description="Whether the email contains important information"
    )

    priority: Literal[
        "low",
        "medium",
        "high"
    ]

    deadlines: list[str] = Field(
        default_factory=list
    )

    events: list[str] = Field(
        default_factory=list
    )


class EmailAnalysisFields(_EmailAnalysisBase):
    action_items: list[AnalysisActionItem] = Field(default_factory=list)


class EmailAnalysis(_EmailAnalysisBase):
    email_id: str
    action_items: list[ActionItem] = Field(default_factory=list)
    structured_deadlines: list[DateReference] = Field(default_factory=list)
    structured_events: list[DateReference] = Field(default_factory=list)

    @field_validator("action_items", mode="before")
    @classmethod
    def convert_analysis_action_items(cls, value: object) -> object:
        if not isinstance(value, list):
            return value
        return [
            item.model_dump() if isinstance(item, AnalysisActionItem) else item
            for item in value
        ]


class ImportantUpdate(BaseModel):
    email_id: str
    summary: str


class ReportActionItem(BaseModel):
    email_id: str
    task: str
    deadline: str | None = None
    structured_deadline: DateReference | None = None


class ReportDeadline(BaseModel):
    email_id: str
    deadline: str
    date_details: DateReference | None = None


class ReportEvent(BaseModel):
    email_id: str
    event: str
    date_details: DateReference | None = None


class PriorityEmail(BaseModel):
    email_id: str

    priority: Literal[
        "low",
        "medium",
        "high"
    ]

    summary: str


class DailyReport(BaseModel):
    total_emails: int

    important_updates: list[ImportantUpdate] = Field(
        default_factory=list
    )

    action_items: list[ReportActionItem] = Field(
        default_factory=list
    )

    deadlines: list[ReportDeadline] = Field(
        default_factory=list
    )

    events: list[ReportEvent] = Field(
        default_factory=list
    )

    priority_emails: list[PriorityEmail] = Field(
        default_factory=list
    )