"""add structured date references

Revision ID: 6f847e1c2a90
Revises: ebe2cd325bb9
"""

from alembic import op
import sqlalchemy as sa


revision = "6f847e1c2a90"
down_revision = "ebe2cd325bb9"
branch_labels = None
depends_on = None


def _unresolved_reference(phrase: str) -> dict:
    return {
        "original_phrase": phrase,
        "normalized_date": None,
        "normalized_datetime": None,
        "evidence": None,
        "resolution_status": "unresolved",
        "timezone": "Asia/Kolkata",
    }


def upgrade() -> None:
    op.add_column(
        "analyses",
        sa.Column("structured_deadlines", sa.JSON(), nullable=True),
    )
    op.add_column(
        "analyses",
        sa.Column("structured_events", sa.JSON(), nullable=True),
    )
    op.add_column(
        "tasks",
        sa.Column("structured_deadline", sa.JSON(), nullable=True),
    )

    bind = op.get_bind()
    metadata = sa.MetaData()
    analyses = sa.Table("analyses", metadata, autoload_with=bind)
    tasks = sa.Table("tasks", metadata, autoload_with=bind)

    for row in bind.execute(
        sa.select(analyses.c.id, analyses.c.deadlines, analyses.c.events)
    ):
        bind.execute(
            sa.update(analyses)
            .where(analyses.c.id == row.id)
            .values(
                structured_deadlines=[
                    _unresolved_reference(phrase)
                    for phrase in (row.deadlines or [])
                ],
                structured_events=[
                    _unresolved_reference(phrase)
                    for phrase in (row.events or [])
                ],
            )
        )

    for row in bind.execute(sa.select(tasks.c.id, tasks.c.deadline)):
        reference = (
            _unresolved_reference(row.deadline)
            if row.deadline
            else None
        )
        bind.execute(
            sa.update(tasks)
            .where(tasks.c.id == row.id)
            .values(structured_deadline=reference)
        )


def downgrade() -> None:
    op.drop_column("tasks", "structured_deadline")
    op.drop_column("analyses", "structured_events")
    op.drop_column("analyses", "structured_deadlines")
