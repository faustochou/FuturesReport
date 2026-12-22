"""
SQLAlchemy ORM models – users, per-user LLM credentials, subscriptions,
and desktop licence activations.
"""

import json
import secrets
from datetime import datetime
from typing import Any, Dict, List, Optional

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.types import TypeDecorator, TEXT

from .database import Base


# ---------------------------------------------------------------------------
# Custom JSON column type (works on both SQLite and PostgreSQL)
# ---------------------------------------------------------------------------

class _JsonColumn(TypeDecorator):
    """Store a dict/list as JSON text; retrieves as Python object."""
    impl = TEXT
    cache_ok = True

    def process_bind_param(self, value, dialect):
        if value is None:
            return "{}"
        return json.dumps(value, ensure_ascii=False)

    def process_result_value(self, value, dialect):
        if not value:
            return {}
        try:
            return json.loads(value)
        except (ValueError, TypeError):
            return {}


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _new_user_id() -> str:
    return f"user_{secrets.token_urlsafe(12)}"


# ---------------------------------------------------------------------------
# User
# ---------------------------------------------------------------------------

class User(Base):
    __tablename__ = "users"

    user_id: Mapped[str] = mapped_column(
        String(64), primary_key=True, default=_new_user_id
    )
    username: Mapped[str] = mapped_column(
        String(100), unique=True, nullable=False, index=True
    )
    password_hash: Mapped[str] = mapped_column(String(256), nullable=False)
    role: Mapped[str] = mapped_column(String(20), nullable=False, default="user")
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=datetime.utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=datetime.utcnow
    )
    # Premium/Pro users may pick a site-provided model (PlatformModel.id) instead
    # of their own API key. NULL = use the user's own llm_config. Deliberately a
    # plain integer (no FK) so deleting a platform model never blocks, and so the
    # SQLite migration needs no table rebuild; dangling ids are ignored on read.
    platform_model_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)

    llm_config: Mapped["LlmConfig"] = relationship(
        "LlmConfig",
        back_populates="user",
        uselist=False,
        cascade="all, delete-orphan",
        lazy="joined",
    )
    subscription: Mapped[Optional["UserSubscription"]] = relationship(
        "UserSubscription",
        back_populates="user",
        uselist=False,
        cascade="all, delete-orphan",
        lazy="joined",
    )
    simulation_records: Mapped[List["SimulationRecord"]] = relationship(
        "SimulationRecord",
        back_populates="user",
        cascade="all, delete-orphan",
        lazy="select",
    )

    def touch(self) -> None:
        self.updated_at = datetime.utcnow()


# ---------------------------------------------------------------------------
# LlmConfig
# ---------------------------------------------------------------------------

class LlmConfig(Base):
    __tablename__ = "llm_configs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[str] = mapped_column(
        String(64),
        ForeignKey("users.user_id", ondelete="CASCADE"),
        unique=True,
        nullable=False,
    )
    provider: Mapped[str] = mapped_column(String(50), nullable=False)
    model: Mapped[str] = mapped_column(String(100), nullable=False)
    base_url: Mapped[str] = mapped_column(String(512), nullable=False)
    api_key_cipher: Mapped[str] = mapped_column(Text, nullable=False)
    api_key_hint: Mapped[str] = mapped_column(String(50), nullable=False, default="")
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=datetime.utcnow
    )

    user: Mapped["User"] = relationship("User", back_populates="llm_config")


# ---------------------------------------------------------------------------
# SubscriptionTier  (seeded: lite / premium / pro)
# ---------------------------------------------------------------------------

class SubscriptionTier(Base):
    """Static tier catalogue.  Rows are seeded by the migration; admins can
    toggle is_available and edit stripe_price_id at runtime via the admin API."""
    __tablename__ = "subscription_tiers"

    tier_code: Mapped[str] = mapped_column(String(20), primary_key=True)
    display_name: Mapped[str] = mapped_column(String(100), nullable=False)
    stripe_price_id: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    is_available: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    # JSON dict: {"sim_runs_per_month": 10, "platform_models": true, ...}
    feature_flags: Mapped[Dict[str, Any]] = mapped_column(
        _JsonColumn, nullable=False, default=dict
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=datetime.utcnow
    )

    subscriptions: Mapped[List["UserSubscription"]] = relationship(
        "UserSubscription", back_populates="tier"
    )

    def touch(self) -> None:
        self.updated_at = datetime.utcnow()


# ---------------------------------------------------------------------------
# UserSubscription  (one row per user; upserted on Stripe webhook)
# ---------------------------------------------------------------------------

class UserSubscription(Base):
    """Tracks the active Stripe subscription for a user.
    One row per user (unique on user_id).  Updated by webhook events."""
    __tablename__ = "user_subscriptions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[str] = mapped_column(
        String(64),
        ForeignKey("users.user_id", ondelete="CASCADE"),
        unique=True,
        nullable=False,
    )
    tier_code: Mapped[str] = mapped_column(
        String(20),
        ForeignKey("subscription_tiers.tier_code"),
        nullable=False,
    )
    stripe_customer_id: Mapped[Optional[str]] = mapped_column(
        String(255), nullable=True, index=True
    )
    stripe_subscription_id: Mapped[Optional[str]] = mapped_column(
        String(255), nullable=True, unique=True, index=True
    )
    # Mirrors Stripe subscription.status: active / canceled / past_due /
    # incomplete / incomplete_expired / trialing / unpaid
    status: Mapped[str] = mapped_column(String(50), nullable=False, default="active")
    current_period_end: Mapped[Optional[datetime]] = mapped_column(
        DateTime, nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=datetime.utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=datetime.utcnow
    )

    user: Mapped["User"] = relationship("User", back_populates="subscription")
    tier: Mapped["SubscriptionTier"] = relationship(
        "SubscriptionTier", back_populates="subscriptions"
    )

    def touch(self) -> None:
        self.updated_at = datetime.utcnow()


# ---------------------------------------------------------------------------
# SimulationRecord  (one row per simulation run, tied to the user who started it)
# ---------------------------------------------------------------------------

class SimulationRecord(Base):
    """Persistent log of every simulation run. Kept for 30 days then purged."""
    __tablename__ = "simulation_records"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[str] = mapped_column(
        String(64),
        ForeignKey("users.user_id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    simulation_id: Mapped[str] = mapped_column(String(64), nullable=False, unique=True, index=True)
    project_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    title: Mapped[str] = mapped_column(String(200), nullable=False, default="")
    # Untruncated simulation_requirement text. VARCHAR(200) `title` above predates
    # this and is capped, so full text lives here instead of widening that column.
    # Prefer this field when reading; fall back to `title` for rows written before
    # this column existed (see api/simulation.py _to_dict / backfill script).
    full_requirement: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    # Stored as JSON array of filename strings, e.g. ["report.pdf", "data.txt"]
    report_filenames: Mapped[Any] = mapped_column(_JsonColumn, nullable=False, default=list)
    started_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=datetime.utcnow)
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    # "running" | "completed" | "failed"
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="running")
    result_summary: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    result_url: Mapped[Optional[str]] = mapped_column(String(512), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=datetime.utcnow)
    # Soft delete: NULL = active row. Set on user-initiated deletion instead of
    # a hard DELETE so the audit trail (and 30-day lazy cleanup) stays intact.
    deleted_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)

    user: Mapped["User"] = relationship("User", back_populates="simulation_records")


# ---------------------------------------------------------------------------
# RefundRecord  (audit trail for admin-initiated Stripe refunds)
# ---------------------------------------------------------------------------

class RefundRecord(Base):
    """One row per successful admin-initiated refund. Written only after the
    gateway confirms the refund succeeded (see services/refund_service.py)."""
    __tablename__ = "refund_records"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[str] = mapped_column(
        String(64),
        ForeignKey("users.user_id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    stripe_subscription_id: Mapped[str] = mapped_column(String(255), nullable=False)
    stripe_payment_intent_id: Mapped[str] = mapped_column(String(255), nullable=False)
    stripe_refund_id: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    # Smallest currency unit (cents), mirrors Stripe's Refund.amount
    amount: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    currency: Mapped[Optional[str]] = mapped_column(String(10), nullable=True)
    reason: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    admin_user_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("users.user_id"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=datetime.utcnow
    )


# ---------------------------------------------------------------------------
# SiteSettings  (admin-editable key-value store for global site config)
# ---------------------------------------------------------------------------

class SiteSettings(Base):
    """Simple key-value store for site-wide settings managed by admin."""
    __tablename__ = "site_settings"

    key: Mapped[str] = mapped_column(String(100), primary_key=True)
    value: Mapped[Optional[str]] = mapped_column(Text, nullable=True, default="")
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=datetime.utcnow
    )


# ---------------------------------------------------------------------------
# PlatformModel  (site-provided LLM API, usable by Premium/Pro subscribers)
# ---------------------------------------------------------------------------

class PlatformModel(Base):
    """A model + API key the site operator provides. Premium subscribers can
    run simulations on it without bringing their own key. api_key_cipher is
    Fernet-encrypted (see services/platform_model_service.py)."""
    __tablename__ = "platform_models"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    provider: Mapped[str] = mapped_column(String(50), nullable=False)
    model: Mapped[str] = mapped_column(String(100), nullable=False)
    label: Mapped[str] = mapped_column(String(100), nullable=False, default="")
    base_url: Mapped[str] = mapped_column(String(512), nullable=False)
    api_key_cipher: Mapped[str] = mapped_column(Text, nullable=False)
    api_key_hint: Mapped[str] = mapped_column(String(50), nullable=False, default="")
    is_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=datetime.utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=datetime.utcnow
    )


# ---------------------------------------------------------------------------
# DesktopLicense / DeviceActivation  (桌面版離線授權，見 services/license_service.py)
# ---------------------------------------------------------------------------

class DesktopLicense(Base):
    """每位用戶一列的桌面授權設定。目前只存裝置上限的個別覆寫值：
    max_devices 為 NULL 時使用後台全站預設（site_settings 的 license.max_devices）。
    列在第一次啟用時才建立；授權是否有效一律依當下的訂閱狀態判斷，不存在這裡。"""
    __tablename__ = "desktop_licenses"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[str] = mapped_column(
        String(64),
        ForeignKey("users.user_id", ondelete="CASCADE"),
        unique=True,
        nullable=False,
    )
    max_devices: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=datetime.utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=datetime.utcnow
    )

    def touch(self) -> None:
        self.updated_at = datetime.utcnow()


class DeviceActivation(Base):
    """一台已啟用桌面版的裝置。(user_id, device_id) 唯一；撤銷（用戶自行停用
    或後台強制撤銷）只標記 is_revoked，不刪列，以保留紀錄。再次啟用同一台
    裝置會重用這一列並重設 activated_at。"""
    __tablename__ = "device_activations"
    __table_args__ = (
        UniqueConstraint("user_id", "device_id", name="uq_device_activations_user_device"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[str] = mapped_column(
        String(64),
        ForeignKey("users.user_id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    device_id: Mapped[str] = mapped_column(String(128), nullable=False)
    device_name: Mapped[str] = mapped_column(String(200), nullable=False, default="")
    activated_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=datetime.utcnow
    )
    last_refresh_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    is_revoked: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    revoked_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    # "user"（用戶自行停用）| "admin"（後台強制撤銷）
    revoked_by: Mapped[Optional[str]] = mapped_column(String(20), nullable=True)
