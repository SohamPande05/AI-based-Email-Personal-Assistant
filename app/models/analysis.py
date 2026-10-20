'''Defines Pydantic models for email analysis, action items, priority emails and daily reports.'''
from typing import Literal
from pydantic import BaseModel, Field


class ActionItem(BaseModel):
    task: str = Field(
        description="Action the user needs to take"
    )

    deadline: str | None = Field(
        default=None,
        description="Deadline for the action, if mentioned"
    )


class EmailAnalysisFields(BaseModel):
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

    action_items: list[ActionItem] = Field(
        default_factory=list
    )

    deadlines: list[str] = Field(
        default_factory=list
    )

    events: list[str] = Field(
        default_factory=list
    )


class EmailAnalysis(EmailAnalysisFields):
    email_id: str


class ImportantUpdate(BaseModel):
    email_id: str
    summary: str


class ReportActionItem(BaseModel):
    email_id: str
    task: str
    deadline: str | None = None


class ReportDeadline(BaseModel):
    email_id: str
    deadline: str


class ReportEvent(BaseModel):
    email_id: str
    event: str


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