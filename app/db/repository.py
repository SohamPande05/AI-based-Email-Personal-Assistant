"""Persistence operations for email ingestion and analysis processing."""

import logging
import os
import uuid
from datetime import date, datetime, timedelta, timezone
from typing import Iterable

from sqlalchemy import delete, or_, select, update
from sqlalchemy.dialects.postgresql import insert as postgresql_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session, selectinload, sessionmaker

from app.db.models import (
    AnalysisRecord,
    DailyReportHistoryRecord,
    EmailRecord,
    MailboxRecord,
    ProcessingAttemptRecord,
    ProcessingRunRecord,
    TaskRecord,
    utc_now,
)
from app.models.analysis import ActionItem, DateReference, EmailAnalysis
from app.models.email import Email


logger = logging.getLogger(__name__)
STALE_PROCESSING_MINUTES = 10


class EmailAlreadyProcessing(RuntimeError):
    """Raised when another active run already owns an email checkpoint."""


class RepositoryConfigurationError(ValueError):
    """Raised when persistence configuration is invalid."""


def _date_references_from_storage(
    stored: list[dict] | None,
    legacy_phrases: list[str],
) -> list[DateReference]:
    references = (
        [DateReference.model_validate(item) for item in stored]
        if stored is not None
        else []
    )
    return [
        references[index]
        if index < len(references)
        else DateReference(
            original_phrase=phrase,
            resolution_status="unresolved",
        )
        for index, phrase in enumerate(legacy_phrases)
    ]


def _date_reference_payloads(
    references: list[DateReference],
    legacy_phrases: list[str],
) -> list[dict]:
    return [
        (
            references[index].model_dump(mode="json")
            if index < len(references)
            else DateReference(
                original_phrase=phrase,
                resolution_status="unresolved",
            ).model_dump(mode="json")
        )
        for index, phrase in enumerate(legacy_phrases)
    ]


def _utc_isoformat(value: datetime) -> str:
    if value.tzinfo is None or value.utcoffset() is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).isoformat()


class EmailRepository:
    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self.session_factory = session_factory

    @staticmethod
    def _require_run_email_scope(
        session: Session,
        run_id: uuid.UUID,
        email_record_id: uuid.UUID,
    ) -> tuple[ProcessingRunRecord, EmailRecord]:
        run = session.get(ProcessingRunRecord, run_id)
        record = session.get(EmailRecord, email_record_id)
        if (
            run is None
            or record is None
            or run.mailbox_id != record.mailbox_id
        ):
            raise RuntimeError("Processing state is missing or belongs to another mailbox.")
        return run, record

    def start_run(
        self,
        mailbox_key: str,
        emails: Iterable[Email],
    ) -> tuple[uuid.UUID, dict[str, EmailRecord]]:
        now = utc_now()
        email_list = list(emails)

        # opens database transaction and create or reterives mailbox records
        with self.session_factory.begin() as session:
            # Insert-if-missing lets concurrent runs share the same mailbox record.
            mailbox_insert = self._mailbox_insert(session, mailbox_key)
            session.execute(
                mailbox_insert.on_conflict_do_nothing(index_elements=["account_key"])
            )
            mailbox = session.scalar(
                select(MailboxRecord).where(MailboxRecord.account_key == mailbox_key)
            )
            if mailbox is None:
                raise RuntimeError("Unable to create or retrieve the mailbox record.")

            cutoff = now - timedelta(minutes=STALE_PROCESSING_MINUTES)
            # A checkpoint is live only while a running attempt belongs to an active run.
            active_owner = (
                select(ProcessingAttemptRecord.id)
                .join(
                    ProcessingRunRecord,
                    ProcessingRunRecord.id == ProcessingAttemptRecord.run_id,
                )
                .where(
                    ProcessingAttemptRecord.email_id == EmailRecord.id,
                    ProcessingAttemptRecord.status == "running",
                    ProcessingRunRecord.status == "running",
                )
                .exists()
            )
            # Recover terminal-run or orphaned checkpoints immediately; keep a recent
            # checkpoint owned by a live run protected until the stale timeout.
            stale_ids = session.scalars(
                select(EmailRecord.id).where(
                    EmailRecord.mailbox_id == mailbox.id,
                    EmailRecord.status == "processing",
                    or_(
                        EmailRecord.processing_started_at < cutoff,
                        ~active_owner,
                    ),
                )
            ).all()
            if stale_ids:
                stale_run_ids = session.scalars(
                    select(ProcessingAttemptRecord.run_id)
                    .where(
                        ProcessingAttemptRecord.email_id.in_(stale_ids),
                        ProcessingAttemptRecord.status == "running",
                    )
                    .distinct()
                ).all(                )
                # Leave a run active if it still owns any non-stale processing attempt.
                active_run_attempt = (
                    select(ProcessingAttemptRecord.id)
                    .join(EmailRecord, EmailRecord.id == ProcessingAttemptRecord.email_id)
                    .where(
                        ProcessingAttemptRecord.run_id == ProcessingRunRecord.id,
                        ProcessingAttemptRecord.status == "running",
                        EmailRecord.status == "processing",
                        EmailRecord.processing_started_at >= cutoff,
                    )
                    .exists()
                )
                session.execute(
                    update(ProcessingAttemptRecord)
                    .where(
                        ProcessingAttemptRecord.email_id.in_(stale_ids),
                        ProcessingAttemptRecord.status == "running",
                    )
                    .values(
                        status="interrupted",
                        error_type="InterruptedProcessing",
                        finished_at=now,
                    )
                )
                session.execute(
                    update(EmailRecord)
                    .where(EmailRecord.id.in_(stale_ids))
                    .values(
                        status="pending",
                        processing_started_at=None,
                        updated_at=now,
                    )
                )
                logger.warning(
                    "Recovered %d abandoned email processing checkpoints.",
                    len(stale_ids),
                )
                session.execute(
                    update(ProcessingRunRecord)
                    .where(
                        ProcessingRunRecord.id.in_(stale_run_ids),
                        ProcessingRunRecord.mailbox_id == mailbox.id,
                        ProcessingRunRecord.status == "running",
                        ~active_run_attempt,
                    )
                    .values(status="interrupted", finished_at=now)
                )


            for email in email_list:
                # Refresh metadata without resetting processing status or history.
                insert = self._insert_for_dialect(session, EmailRecord).values(
                    **{
                        "mailbox_id": mailbox.id,
                        "source_message_id": email.id,
                        "sender": email.sender,
                        "subject": email.subject,
                        "received_at": email.received_at,
                        "status": "pending",
                        "attempt_count": 0,
                        "created_at": now,
                        "updated_at": now,
                    }
                )
                session.execute(
                    insert.on_conflict_do_update(
                        index_elements=["mailbox_id", "source_message_id"],
                        set_={
                            "sender": email.sender,
                            "subject": email.subject,
                            "received_at": email.received_at,
                            "updated_at": now,
                        },
                    )
                )

            run = ProcessingRunRecord(
                mailbox_id=mailbox.id,
                status="running",
                started_at=now,
                emails_seen=len(email_list),
            )
            session.add(run)
            session.flush()
            # Return ORM records keyed by source ID for the caller's per-email decisions.
            records = session.scalars(
                select(EmailRecord).where(
                    EmailRecord.mailbox_id == mailbox.id,
                    EmailRecord.source_message_id.in_([email.id for email in email_list]),
                )
            ).all() if email_list else []
            record_map = {record.source_message_id: record for record in records}
            return run.id, record_map
        
    @staticmethod
    def _insert_for_dialect(session: Session, model):
        dialect = session.get_bind().dialect.name
        if dialect == "sqlite":
            return sqlite_insert(model)
        if dialect == "postgresql":
            return postgresql_insert(model)
        raise RepositoryConfigurationError(
            f"Unsupported database dialect for persistence: {dialect}."
        )

    @classmethod
    def _mailbox_insert(cls, session: Session, mailbox_key: str):
        return cls._insert_for_dialect(session, MailboxRecord).values(
            account_key=mailbox_key
        )

# looks up the saved analysis row only inside the caller's mailbox.
    def get_analysis(
        self,
        email_record_id: uuid.UUID,
        mailbox_key: str,
    ) -> EmailAnalysis | None:
        with self.session_factory() as session:
            record = session.scalar(
                select(AnalysisRecord)
                .join(EmailRecord, AnalysisRecord.email_id == EmailRecord.id)
                .join(MailboxRecord, EmailRecord.mailbox_id == MailboxRecord.id)
                .options(
                    selectinload(AnalysisRecord.email),
                    selectinload(AnalysisRecord.tasks),
                )
                .where(
                    AnalysisRecord.email_id == email_record_id,
                    MailboxRecord.account_key == mailbox_key,
                )
            )
            if record is None:
                return None
            return self._analysis_model(record)

    @staticmethod
    def _analysis_model(record: AnalysisRecord) -> EmailAnalysis:
        return EmailAnalysis(
            email_id=record.email.source_message_id,
            summary=record.summary,
            category=record.category,  # type: ignore
            is_important=record.is_important,
            priority=record.priority,  # type: ignore
            action_items=[
                ActionItem(
                    task=task.description,
                    deadline=task.deadline,
                    structured_deadline=(
                        DateReference.model_validate(task.structured_deadline)
                        if task.structured_deadline is not None
                        else (
                            DateReference(
                                original_phrase=task.deadline,
                                resolution_status="unresolved",
                            )
                            if task.deadline
                            else None
                        )
                    ),
                )
                for task in record.tasks
            ],
            deadlines=record.deadlines,
            events=record.events,
            structured_deadlines=_date_references_from_storage(
                record.structured_deadlines,
                record.deadlines,
            ),
            structured_events=_date_references_from_storage(
                record.structured_events,
                record.events,
            ),
        )

    def list_saved_analyses(
        self,
        mailbox_key: str,
        received_on: date,
    ) -> list[dict]:
        day_start = datetime.combine(received_on, datetime.min.time(), timezone.utc)
        day_end = day_start + timedelta(days=1)
        with self.session_factory() as session:
            records = session.scalars(
                select(AnalysisRecord)
                .join(EmailRecord, AnalysisRecord.email_id == EmailRecord.id)
                .join(MailboxRecord, EmailRecord.mailbox_id == MailboxRecord.id)
                .options(
                    selectinload(AnalysisRecord.email),
                    selectinload(AnalysisRecord.tasks),
                )
                .where(
                    MailboxRecord.account_key == mailbox_key,
                    EmailRecord.received_at >= day_start,
                    EmailRecord.received_at < day_end,
                )
                .order_by(EmailRecord.received_at.desc(), EmailRecord.id)
            ).all()
            return [
                {
                    "email": {
                        "email_id": record.email.source_message_id,
                        "sender": record.email.sender,
                        "subject": record.email.subject,
                        "received_at": _utc_isoformat(record.email.received_at),
                    },
                    "analysis": self._analysis_model(record).model_dump(mode="json"),
                }
                for record in records
            ]

    def mark_processing(
        self,
        run_id: uuid.UUID,
        email_record_id: uuid.UUID,
    ) -> uuid.UUID | None:
        now = utc_now()
        with self.session_factory.begin() as session:
            run, record = self._require_run_email_scope(
                session,
                run_id,
                email_record_id,
            )
            # Lock the checkpoint while checking and changing its processing state.
            record = session.scalar(
                select(EmailRecord)
                .where(EmailRecord.id == email_record_id)
                .with_for_update()
            )
            if record is None or run.mailbox_id != record.mailbox_id:
                raise RuntimeError(
                    "Email record disappeared or belongs to another mailbox."
                )
            if record.status == "processed":
                return None
            if record.status == "processing":
                raise EmailAlreadyProcessing(
                    "Email is already being processed by another active run."
                )

            record.status = "processing"
            record.attempt_count += 1
            record.processing_started_at = now
            record.updated_at = now
            # A separate attempt row preserves the history of retries for this email.
            attempt = ProcessingAttemptRecord(
                run_id=run_id,
                email_id=email_record_id,
                attempt_number=record.attempt_count,
                status="running",
                started_at=now,
            )
            session.add(attempt)
            session.flush()
            return attempt.id

# saves a successful analysis.
    def mark_processed(
        self,
        run_id: uuid.UUID,
        email_record_id: uuid.UUID,
        attempt_id: uuid.UUID,
        analysis: EmailAnalysis,
    ) -> None:
        now = utc_now()
        with self.session_factory.begin() as session:
            run, record = self._require_run_email_scope(
                session,
                run_id,
                email_record_id,
            )
            record = session.scalar(
                select(EmailRecord)
                .where(EmailRecord.id == email_record_id)
                .with_for_update()
            )
            attempt = session.get(ProcessingAttemptRecord, attempt_id)
            if (
                record is None
                or attempt is None
                or attempt.run_id != run_id
                or attempt.email_id != email_record_id
                or run.mailbox_id != record.mailbox_id
            ):
                raise RuntimeError("Processing state is missing or inconsistent.")

            existing = session.scalar(
                select(AnalysisRecord).where(AnalysisRecord.email_id == email_record_id)
            )
            # Update the existing analysis when retrying, or create it on first success.
            if existing is None:
                existing = AnalysisRecord(
                    email_id=email_record_id,
                    summary=analysis.summary,
                    category=analysis.category,
                    is_important=analysis.is_important,
                    priority=analysis.priority,
                    deadlines=list(analysis.deadlines),
                    events=list(analysis.events),
                    structured_deadlines=_date_reference_payloads(
                        analysis.structured_deadlines,
                        analysis.deadlines,
                    ),
                    structured_events=_date_reference_payloads(
                        analysis.structured_events,
                        analysis.events,
                    ),
                    created_at=now,
                )
                session.add(existing)
                session.flush()
            else:
                existing.summary = analysis.summary
                existing.category = analysis.category
                existing.is_important = analysis.is_important
                existing.priority = analysis.priority
                existing.deadlines = list(analysis.deadlines)
                existing.events = list(analysis.events)
                existing.structured_deadlines = _date_reference_payloads(
                    analysis.structured_deadlines,
                    analysis.deadlines,
                )
                existing.structured_events = _date_reference_payloads(
                    analysis.structured_events,
                    analysis.events,
                )
                existing.created_at = now
            # Replace tasks to keep them in sync with the latest analysis.
            existing.tasks.clear()
            existing.tasks.extend(
                TaskRecord(
                    position=position,
                    description=item.task,
                    deadline=item.deadline,
                    structured_deadline=(
                        item.structured_deadline.model_dump(mode="json")
                        if item.structured_deadline is not None
                        else (
                            DateReference(
                                original_phrase=item.deadline,
                                resolution_status="unresolved",
                            ).model_dump(mode="json")
                            if item.deadline
                            else None
                        )
                    ),
                    status="open",
                )
                for position, item in enumerate(analysis.action_items)
            )
            record.status = "processed"
            record.processing_started_at = None
            record.processed_at = now
            record.updated_at = now
            attempt.status = "succeeded"
            attempt.finished_at = now
            run.emails_succeeded += 1

#claims an email record for a falied attempt.
    def mark_failed(
        self,
        run_id: uuid.UUID,
        email_record_id: uuid.UUID,
        attempt_id: uuid.UUID,
        error: Exception,
    ) -> None:
        now = utc_now()
        with self.session_factory.begin() as session:
            run, record = self._require_run_email_scope(
                session,
                run_id,
                email_record_id,
            )
            attempt = session.get(ProcessingAttemptRecord, attempt_id)
            if (
                attempt is None
                or attempt.run_id != run_id
                or attempt.email_id != email_record_id
            ):
                raise RuntimeError("Processing state is missing while recording failure.")
            # Persist only the exception type; error messages may contain sensitive details.
            record.status = "failed"
            record.processing_started_at = None
            record.updated_at = now
            attempt.status = "failed"
            attempt.error_type = type(error).__name__
            attempt.finished_at = now
            run.emails_failed += 1

# marks a processing run as finished.
    def finish_run(self, run_id: uuid.UUID) -> None:
        now = utc_now()
        with self.session_factory.begin() as session:
            run = session.get(ProcessingRunRecord, run_id)
            if run is None:
                raise RuntimeError("Processing run disappeared before it was finished.")
            unfinished_ids = session.scalars(
                select(EmailRecord.id)
                .join(
                    ProcessingAttemptRecord,
                    ProcessingAttemptRecord.email_id == EmailRecord.id,
                )
                .where(
                    ProcessingAttemptRecord.run_id == run_id,
                    ProcessingAttemptRecord.status == "running",
                    EmailRecord.status == "processing",
                )
            ).all()
            if unfinished_ids:
                session.execute(
                    update(ProcessingAttemptRecord)
                    .where(
                        ProcessingAttemptRecord.run_id == run_id,
                        ProcessingAttemptRecord.status == "running",
                    )
                    .values(
                        status="interrupted",
                        error_type="InterruptedProcessing",
                        finished_at=now,
                    )
                )
                session.execute(
                    update(EmailRecord)
                    .where(
                        EmailRecord.id.in_(unfinished_ids),
                        EmailRecord.status == "processing",
                    )
                    .values(
                        status="pending",
                        processing_started_at=None,
                        updated_at=now,
                    )
                )

            # A run with unfinished attempts was interrupted; otherwise reflect its
            # recorded per-email failures or successful completion.
            run.status = (
                "interrupted"
                if unfinished_ids
                else "partial"
                if run.emails_failed
                else "completed"
            )
            run.finished_at = now

    def record_cached_success(self, run_id: uuid.UUID) -> None:
        with self.session_factory.begin() as session:
            run = session.get(ProcessingRunRecord, run_id)
            if run is None:
                raise RuntimeError("Processing run disappeared while reusing an analysis.")
            run.emails_succeeded += 1

    def record_deferred_email(self, run_id: uuid.UUID) -> None:
        with self.session_factory.begin() as session:
            run = session.get(ProcessingRunRecord, run_id)
            if run is None:
                raise RuntimeError("Processing run disappeared while deferring an email.")
            run.emails_failed += 1

    def record_run_failure(self, run_id: uuid.UUID) -> None:
        with self.session_factory.begin() as session:
            run = session.get(ProcessingRunRecord, run_id)
            if run is None:
                raise RuntimeError("Processing run disappeared while recording failure.")
            run.emails_failed += 1

    def save_daily_history(
        self,
        mailbox_key: str,
        report_date: date,
        status: str,
        total_emails: int,
        report_data: dict,
    ) -> None:
        if status not in {"completed", "partial"}:
            raise ValueError("Daily history status must be completed or partial.")
        history_sections = (
            "important_updates",
            "priority_emails",
            "action_items",
            "deadlines",
            "events",
        )
        actionable_data = {
            section: report_data.get(section, [])
            for section in history_sections
        }
        if any(not isinstance(items, list) for items in actionable_data.values()):
            raise ValueError("Daily history sections must contain lists.")

        now = utc_now()
        with self.session_factory.begin() as session:
            mailbox = session.scalar(
                select(MailboxRecord).where(
                    MailboxRecord.account_key == mailbox_key
                )
            )
            if mailbox is None:
                raise RuntimeError("Cannot save history for an unknown mailbox.")

            insert = self._insert_for_dialect(
                session,
                DailyReportHistoryRecord,
            ).values(
                mailbox_id=mailbox.id,
                report_date=report_date,
                status=status,
                total_emails=total_emails,
                report_data=actionable_data,
                created_at=now,
                updated_at=now,
            )
            session.execute(
                insert.on_conflict_do_update(
                    index_elements=["mailbox_id", "report_date"],
                    set_={
                        "status": status,
                        "total_emails": total_emails,
                        "report_data": actionable_data,
                        "updated_at": now,
                    },
                )
            )

    def list_daily_history(self, mailbox_key: str) -> list[dict]:
        with self.session_factory() as session:
            records = session.scalars(
                select(DailyReportHistoryRecord)
                .join(
                    MailboxRecord,
                    DailyReportHistoryRecord.mailbox_id == MailboxRecord.id,
                )
                .where(MailboxRecord.account_key == mailbox_key)
                .order_by(DailyReportHistoryRecord.report_date.desc())
            ).all()
            return [
                {
                    "date": record.report_date.isoformat(),
                    "status": record.status,
                    "total_emails": record.total_emails,
                }
                for record in records
            ]

    def get_daily_history(
        self,
        mailbox_key: str,
        report_date: date,
    ) -> dict | None:
        with self.session_factory() as session:
            record = session.scalar(
                select(DailyReportHistoryRecord)
                .join(
                    MailboxRecord,
                    DailyReportHistoryRecord.mailbox_id == MailboxRecord.id,
                )
                .where(
                    MailboxRecord.account_key == mailbox_key,
                    DailyReportHistoryRecord.report_date == report_date,
                )
            )
            if record is None:
                return None
            return {
                "date": record.report_date.isoformat(),
                "status": record.status,
                "total_emails": record.total_emails,
                "report": record.report_data,
            }

    def purge_expired_data(self, today: date | None = None) -> dict[str, int]:
        current_date = today or datetime.now(timezone.utc).date()
        oldest_retained_date = current_date - timedelta(days=6)
        analysis_cutoff = datetime.combine(
            oldest_retained_date,
            datetime.min.time(),
            tzinfo=timezone.utc,
        )
        now = utc_now()

        with self.session_factory.begin() as session:
            expired_history_count = session.execute(
                delete(DailyReportHistoryRecord).where(
                    DailyReportHistoryRecord.report_date < oldest_retained_date
                )
            ).rowcount or 0

            expired_analyses = session.execute(
                select(AnalysisRecord.id, AnalysisRecord.email_id)
                .join(EmailRecord, AnalysisRecord.email_id == EmailRecord.id)
                .where(
                    AnalysisRecord.created_at < analysis_cutoff,
                    EmailRecord.status != "processing",
                )
            ).all()
            analysis_ids = [record.id for record in expired_analyses]
            email_ids = [record.email_id for record in expired_analyses]
            if analysis_ids:
                session.execute(
                    delete(TaskRecord).where(
                        TaskRecord.analysis_id.in_(analysis_ids)
                    )
                )
                session.execute(
                    delete(AnalysisRecord).where(
                        AnalysisRecord.id.in_(analysis_ids)
                    )
                )
                session.execute(
                    update(EmailRecord)
                    .where(
                        EmailRecord.id.in_(email_ids),
                        EmailRecord.status != "processing",
                    )
                    .values(
                        status="pending",
                        processing_started_at=None,
                        processed_at=None,
                        updated_at=now,
                    )
                )

            return {
                "history": expired_history_count,
                "analyses": len(analysis_ids),
            }


def create_repository_from_env() -> EmailRepository:
    """Return the application repository backed by its configured database."""
    from app.db.session import get_session_factory

    # Load database session configuration only when creating this repository.
    return EmailRepository(get_session_factory())


def mailbox_key_from_env() -> str:
    """Return a local mailbox key, never a shared fallback in authenticated mode."""
    app_env = os.getenv("APP_ENV", "development").strip().lower()
    auth_mode = os.getenv("AUTH_MODE", "development").strip().lower()
    if app_env == "production" or auth_mode == "clerk":
        raise RepositoryConfigurationError(
            "A verified user identity is required for persistent report access."
        )

    mailbox_key = os.getenv("MAILBOX_KEY", "default")
    if not mailbox_key.strip():
        raise RepositoryConfigurationError("MAILBOX_KEY must not be empty.")
    return mailbox_key
