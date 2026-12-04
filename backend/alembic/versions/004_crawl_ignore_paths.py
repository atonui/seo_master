"""Store pages the owner wants left out of crawl checks."""

from alembic import op
import sqlalchemy as sa


revision = "004_crawl_ignore_paths"
down_revision = "003_reports"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("google_connections", sa.Column("crawl_ignore_paths", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("google_connections", "crawl_ignore_paths")
