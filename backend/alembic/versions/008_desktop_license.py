"""Desktop licence tables, the single `desktop` plan, and retire Lite/Premium/Pro

desktop_licenses: 每位用戶一列，存裝置上限的個別覆寫值（NULL = 用全站預設）。
device_activations: 每台已啟用的裝置一列，(user_id, device_id) 唯一。

方案調整：
- 新增 `desktop` 方案（價格 = 後台填入的 Stripe price id，這裡不預設）。
- lite / premium / pro 改為 is_available = false（停止新購）。既有訂閱列不動，
  在 current_period_end 之前仍可取得桌面授權（見 services/license_service.py）。
- 移除所有方案的 sim_runs_per_month（每月 10 次模擬的限制取消）。

Revision ID: 008
Revises: 007
Create Date: 2026-12-22
"""
import json
from datetime import datetime
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "008"
down_revision: Union[str, None] = "007"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_DESKTOP_FLAGS = {"desktop_license": True, "report_export": True}
_LEGACY_TIERS = ("lite", "premium", "pro")


def upgrade() -> None:
    op.create_table(
        "desktop_licenses",
        sa.Column("id", sa.Integer(), autoincrement=True, primary_key=True),
        sa.Column(
            "user_id",
            sa.String(64),
            sa.ForeignKey("users.user_id", ondelete="CASCADE"),
            nullable=False,
            unique=True,
        ),
        sa.Column("max_devices", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
    )
    op.create_table(
        "device_activations",
        sa.Column("id", sa.Integer(), autoincrement=True, primary_key=True),
        sa.Column(
            "user_id",
            sa.String(64),
            sa.ForeignKey("users.user_id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("device_id", sa.String(128), nullable=False),
        sa.Column("device_name", sa.String(200), nullable=False, server_default=""),
        sa.Column("activated_at", sa.DateTime(), nullable=False),
        sa.Column("last_refresh_at", sa.DateTime(), nullable=True),
        sa.Column("is_revoked", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("revoked_at", sa.DateTime(), nullable=True),
        sa.Column("revoked_by", sa.String(20), nullable=True),
        sa.UniqueConstraint(
            "user_id", "device_id", name="uq_device_activations_user_device"
        ),
    )
    op.create_index(
        "ix_device_activations_user_id", "device_activations", ["user_id"]
    )

    bind = op.get_bind()

    # 移除每月模擬次數限制；舊方案停止新購
    rows = bind.execute(
        sa.text("SELECT tier_code, feature_flags FROM subscription_tiers")
    ).fetchall()
    for tier_code, raw in rows:
        try:
            flags = json.loads(raw) if raw else {}
        except (ValueError, TypeError):
            flags = {}
        if not isinstance(flags, dict):
            flags = {}
        flags.pop("sim_runs_per_month", None)
        params = {"f": json.dumps(flags, ensure_ascii=False), "c": tier_code}
        if tier_code in _LEGACY_TIERS:
            bind.execute(
                sa.text(
                    "UPDATE subscription_tiers SET feature_flags = :f, "
                    "is_available = :a WHERE tier_code = :c"
                ),
                {**params, "a": False},
            )
        else:
            bind.execute(
                sa.text(
                    "UPDATE subscription_tiers SET feature_flags = :f "
                    "WHERE tier_code = :c"
                ),
                params,
            )

    exists = bind.execute(
        sa.text("SELECT 1 FROM subscription_tiers WHERE tier_code = 'desktop'")
    ).fetchone()
    if not exists:
        bind.execute(
            sa.text(
                "INSERT INTO subscription_tiers "
                "(tier_code, display_name, stripe_price_id, is_available, "
                "feature_flags, updated_at) "
                "VALUES ('desktop', 'Desktop', NULL, :a, :f, :u)"
            ),
            {
                "a": True,
                "f": json.dumps(_DESKTOP_FLAGS, ensure_ascii=False),
                "u": datetime.utcnow(),
            },
        )


def downgrade() -> None:
    op.drop_index("ix_device_activations_user_id", table_name="device_activations")
    op.drop_table("device_activations")
    op.drop_table("desktop_licenses")

    bind = op.get_bind()
    in_use = bind.execute(
        sa.text("SELECT 1 FROM user_subscriptions WHERE tier_code = 'desktop'")
    ).fetchone()
    if not in_use:
        bind.execute(sa.text("DELETE FROM subscription_tiers WHERE tier_code = 'desktop'"))
    # 舊方案的開放狀態與 sim_runs_per_month 不還原：降版後請在後台手動調整。
