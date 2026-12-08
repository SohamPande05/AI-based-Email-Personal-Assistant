"""add mailbox-scoped daily report history

Revision ID: 3e92a1f7c4d8
Revises: 6f847e1c2a90
"""

from alembic import op
import sqlalchemy as sa


revision = "3e92a1f7c4d8"
down_revision = "6f847e1c2a90"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "daily_report_history",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("mailbox_id", sa.Uuid(), nullable=False),
        sa.Column("report_date", sa.Date(), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("total_emails", sa.Integer(), nullable=False),
        sa.Column("report_data", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "status IN ('completed', 'partial')",
            name="ck_daily_report_history_status",
        ),
        sa.ForeignKeyConstraint(
            ["mailbox_id"],
            ["mailboxes.id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "mailbox_id",
            "report_date",
            name="uq_daily_report_history_mailbox_date",
        ),
    )
    op.create_index(
        op.f("ix_daily_report_history_mailbox_id"),
        "daily_report_history",
        ["mailbox_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(
        op.f("ix_daily_report_history_mailbox_id"),
        table_name="daily_report_history",
    )
    op.drop_table("daily_report_history")
