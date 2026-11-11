"""add encrypted per-user Google OAuth credentials

This draft is intentionally outside ``migrations/versions``. Clerk remains the
credential custodian, so this migration must not be applied.

Revision ID: 1b32b1d7c44a
Revises: 6f847e1c2a90
"""

from alembic import op
import sqlalchemy as sa


revision = "1b32b1d7c44a"
down_revision = "6f847e1c2a90"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "google_credentials",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_subject", sa.String(length=64), nullable=False),
        sa.Column("google_email", sa.String(length=320), nullable=True),
        sa.Column("token_ciphertext", sa.Text(), nullable=False),
        sa.Column("scopes", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("user_subject"),
    )


def downgrade() -> None:
    op.drop_table("google_credentials")
