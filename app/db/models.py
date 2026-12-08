"""Persistent email processing models."""

import uuid
from datetime import date, datetime, timezone

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Integer,
    JSON,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base


def utc_now() -> datetime:
    """Provide timezone-aware timestamps for record defaults."""
    return datetime.now(timezone.utc)


class MailboxRecord(Base):
    """A mailbox that owns email records and processing runs."""

    __tablename__ = "mailboxes"
    
    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    account_key: Mapped[str] = mapped_column(String(255), unique=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)

    emails: Mapped[list["EmailRecord"]] = relationship(back_populates="mailbox")
    runs: Mapped[list["ProcessingRunRecord"]] = relationship(back_populates="mailbox")
    daily_history: Mapped[list["DailyReportHistoryRecord"]] = relationship(
        back_populates="mailbox",
        cascade="all, delete-orphan",
    )


class DailyReportHistoryRecord(Base):
    """A mailbox-scoped snapshot of one day's actionable report highlights."""

    __tablename__ = "daily_report_history"
    __table_args__ = (
        CheckConstraint(
            "status IN ('completed', 'partial')",
            name="ck_daily_report_history_status",
        ),
        UniqueConstraint(
            "mailbox_id",
            "report_date",
            name="uq_daily_report_history_mailbox_date",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    mailbox_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("mailboxes.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    report_date: Mapped[date] = mapped_column(Date, nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False)
    total_emails: Mapped[int] = mapped_column(Integer, nullable=False)
    report_data: Mapped[dict] = mapped_column(JSON, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        onupdate=utc_now,
    )

    mailbox: Mapped[MailboxRecord] = relationship(back_populates="daily_history")


class EmailRecord(Base):
    """Email metadata and its current processing checkpoint."""

    __tablename__ = "emails"
    __table_args__ = (
        CheckConstraint(
            "status IN ('pending', 'processing', 'processed', 'failed')",
            name="ck_emails_status",
        ),
        # A source message ID is unique within a mailbox, not across all mailboxes.
        UniqueConstraint(
            "mailbox_id",
            "source_message_id",
            name="uq_emails_mailbox_source_message",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    mailbox_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("mailboxes.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    source_message_id: Mapped[str] = mapped_column(String(512), nullable=False)
    sender: Mapped[str] = mapped_column(Text, nullable=False, default="")
    subject: Mapped[str] = mapped_column(Text, nullable=False, default="")
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="pending", index=True)
    attempt_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    processing_started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utc_now,
        onupdate=utc_now,
    )

    mailbox: Mapped[MailboxRecord] = relationship(back_populates="emails")
    # Each email has at most one saved analysis; attempts retain its processing history.
    analysis: Mapped["AnalysisRecord | None"] = relationship(
        back_populates="email",
        cascade="all, delete-orphan",
        uselist=False,
    )
    attempts: Mapped[list["ProcessingAttemptRecord"]] = relationship(
        back_populates="email",
        cascade="all, delete-orphan",
    )


class AnalysisRecord(Base):
    """Structured AI output saved for one email."""

    __tablename__ = "analyses"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    email_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("emails.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
    )
    summary: Mapped[str] = mapped_column(Text, nullable=False)
    category: Mapped[str] = mapped_column(String(30), nullable=False)
    is_important: Mapped[bool] = mapped_column(Boolean, nullable=False)
    priority: Mapped[str] = mapped_column(String(10), nullable=False)
    deadlines: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    events: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    structured_deadlines: Mapped[list[dict] | None] = mapped_column(JSON)
    structured_events: Mapped[list[dict] | None] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)

    email: Mapped[EmailRecord] = relationship(back_populates="analysis")
    tasks: Mapped[list["TaskRecord"]] = relationship(
        back_populates="analysis",
        cascade="all, delete-orphan",
        order_by="TaskRecord.position",
    )


class TaskRecord(Base):
    """An action item belonging to an email analysis."""

    __tablename__ = "tasks"
    __table_args__ = (
        CheckConstraint(
            "status IN ('open', 'completed')",
            name="ck_tasks_status",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    analysis_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("analyses.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    description: Mapped[str] = mapped_column(Text, nullable=False)
    deadline: Mapped[str | None] = mapped_column(Text)
    structured_deadline: Mapped[dict | None] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="open")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    analysis: Mapped[AnalysisRecord] = relationship(back_populates="tasks")


class ProcessingRunRecord(Base):
    """Aggregate status and counts for one mailbox processing run."""

    __tablename__ = "processing_runs"
    __table_args__ = (
        CheckConstraint(
            "status IN ('running', 'completed', 'partial', 'interrupted')",
            name="ck_processing_runs_status",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    mailbox_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("mailboxes.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="running")
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    emails_seen: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    emails_succeeded: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    emails_failed: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    mailbox: Mapped[MailboxRecord] = relationship(back_populates="runs")
    attempts: Mapped[list["ProcessingAttemptRecord"]] = relationship(
        back_populates="run",
        cascade="all, delete-orphan",
    )


class ProcessingAttemptRecord(Base):
    """The outcome and timing of one email's attempt within a run."""

    __tablename__ = "processing_attempts"
    __table_args__ = (
        CheckConstraint(
            "status IN ('running', 'succeeded', 'failed', 'interrupted')",
            name="ck_processing_attempts_status",
        ),
        # Attempt numbers may repeat for an email across runs, but not within one run.
        UniqueConstraint(
            "run_id",
            "email_id",
            "attempt_number",
            name="uq_processing_attempt_run_email_number",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    run_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("processing_runs.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    email_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("emails.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    attempt_number: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="running")
    error_type: Mapped[str | None] = mapped_column(String(255))
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    run: Mapped[ProcessingRunRecord] = relationship(back_populates="attempts")
    email: Mapped[EmailRecord] = relationship(back_populates="attempts")
