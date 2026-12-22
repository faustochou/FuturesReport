"""
桌面版離線授權服務（網站端簽發、續期、撤銷）。

Token 格式（桌面端 C 階段依此驗證，不可任意更動）::

    v1.<base64url(JSON payload)>.<base64url(Ed25519 signature)>

- base64url 不含 "=" 補齊字元。
- 簽章對象是 ``"v1.<payload 段>"`` 這段 ASCII 字串本身。
- payload 欄位：
    sub             user_id
    username        網站帳號
    device_id       桌面端回報的裝置識別碼
    plan            訂閱方案代碼（desktop / lite / premium / pro）
    sub_status      訂閱狀態（active / trialing / ...）
    sub_period_end  訂閱到期時間，ISO 8601 UTC（"2027-01-31T00:00:00Z"），無到期日時為 null
    iat             簽發時間（unix 秒）
    exp             到期時間（unix 秒）= iat + 7 天，且不超過 sub_period_end

金鑰：
- 私鑰由環境變數 ``LICENSE_SIGNING_KEY`` 提供，內容為 raw 32 bytes Ed25519
  私鑰的 base64。用 ``backend/scripts/generate_license_keypair.py`` 產生。
- 公鑰由 ``public_key_b64()`` 提供（raw 32 bytes 的 base64），桌面端內嵌這把公鑰。

有效訂閱：
- ``desktop`` 方案：狀態為 active / trialing（有到期日時須尚未到期）。
- 舊方案 lite / premium / pro：狀態為 active / trialing，且在 current_period_end 之前。
  沒有到期日的舊方案（後台手動授予）不視為有效，請改授予 desktop 方案。
"""

import base64
import binascii
import calendar
import json
import os
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from ..db.database import get_db
from ..db.models import (
    DesktopLicense,
    DeviceActivation,
    SiteSettings,
    User,
    UserSubscription,
)
from ..utils.logger import get_logger

logger = get_logger("futuresreport.license")


# ---------------------------------------------------------------------------
# 常數與設定
# ---------------------------------------------------------------------------

TOKEN_VERSION = "v1"
OFFLINE_GRACE = timedelta(days=7)

SIGNING_KEY_ENV = "LICENSE_SIGNING_KEY"

DESKTOP_PLAN = "desktop"
LEGACY_PLANS = frozenset({"lite", "premium", "pro"})
ACTIVE_STATUSES = frozenset({"active", "trialing"})

DEFAULT_MAX_DEVICES = 2
MAX_DEVICES_CAP = 100

DEVICE_ID_MAX_LEN = 128
DEVICE_NAME_MAX_LEN = 200

# site_settings 的鍵名
SETTING_MAX_DEVICES = "license.max_devices"
SETTING_MODELS_MANIFEST = "license.models_manifest"
SETTING_DOWNLOAD_INFO = "download.info"

DEFAULT_SOURCE_URL = "https://github.com/faustochou/FuturesReport"
DEFAULT_UPSTREAM_URL = "https://github.com/666ghj/MiroFish"


def _default_models_manifest() -> Dict[str, Any]:
    """預設模型清單。requirements 是「任一組成立即可」的硬體需求清單。"""
    return {
        "version": 1,
        "models": [
            {
                "id": "standard",
                "ollama_tag": "qwen3:14b",
                "label": {"zh-TW": "標準", "zh": "标准", "en": "Standard"},
                "size_gb": 9.3,
                "requirements": [{"min_vram_gb": 12}],
                "recommended": True,
                "advanced": False,
            },
            {
                "id": "high_quality",
                "ollama_tag": "qwen3.8:27b",
                "label": {"zh-TW": "高品質", "zh": "高质量", "en": "High quality"},
                "size_gb": 19,
                "size_approx": True,
                "requirements": [{"min_vram_gb": 24}],
                "recommended": False,
                "advanced": False,
            },
            {
                "id": "moe_fast",
                "ollama_tag": "qwen3.6:35b",
                "label": {"zh-TW": "MoE 快速", "zh": "MoE 快速", "en": "MoE fast"},
                "architecture": "35B-A3B MoE",
                "size_gb": 23,
                "requirements": [
                    {"min_vram_gb": 24},
                    {"min_vram_gb": 16, "min_ram_gb": 32},
                ],
                "recommended": False,
                "advanced": False,
            },
            {
                "id": "advanced_qwen3_32b",
                "ollama_tag": "qwen3:32b",
                "label": {"zh-TW": "進階：Qwen3 32B", "zh": "进阶：Qwen3 32B", "en": "Advanced: Qwen3 32B"},
                "size_gb": 20,
                "requirements": [{"min_vram_gb": 24}],
                "recommended": False,
                "advanced": True,
            },
            {
                "id": "advanced_qwen3_30b",
                "ollama_tag": "qwen3:30b",
                "label": {"zh-TW": "進階：Qwen3 30B MoE", "zh": "进阶：Qwen3 30B MoE", "en": "Advanced: Qwen3 30B MoE"},
                "architecture": "30B-A3B MoE",
                "size_gb": 19,
                "requirements": [
                    {"min_vram_gb": 24},
                    {"min_vram_gb": 16, "min_ram_gb": 32},
                ],
                "recommended": False,
                "advanced": True,
            },
        ],
        "embedding": {
            "ollama_tag": "qwen3-embedding:0.6b",
            "size_gb": 0.639,
            "auto_download": True,
        },
    }


def _default_download_info() -> Dict[str, Any]:
    return {
        "version": "",
        "installer_url": "",
        "sha256": "",
        "size_mb": None,
        "released_at": "",
        "release_notes": "",
        "source_url": DEFAULT_SOURCE_URL,
        "upstream_url": DEFAULT_UPSTREAM_URL,
    }


# ---------------------------------------------------------------------------
# 錯誤
# ---------------------------------------------------------------------------

class LicenseError(Exception):
    """授權流程的錯誤。code 是給桌面端判斷用的穩定錯誤碼。"""

    def __init__(
        self,
        code: str,
        message: str,
        http_status: int = 400,
        extra: Optional[Dict[str, Any]] = None,
    ):
        super().__init__(message)
        self.code = code
        self.message = message
        self.http_status = http_status
        self.extra = extra or {}


class SigningKeyUnavailable(LicenseError):
    def __init__(self, message: str = "授權簽章金鑰尚未設定，暫時無法簽發授權。"):
        super().__init__("LICENSE_SIGNING_UNAVAILABLE", message, 503)


# ---------------------------------------------------------------------------
# 時間工具（資料庫一律存 naive UTC）
# ---------------------------------------------------------------------------

def _utcnow() -> datetime:
    return datetime.utcnow()


def _to_unix(dt: datetime) -> int:
    return calendar.timegm(dt.utctimetuple())


def _iso_z(dt: Optional[datetime]) -> Optional[str]:
    if dt is None:
        return None
    return dt.replace(microsecond=0).isoformat() + "Z"


# ---------------------------------------------------------------------------
# 金鑰與簽章
# ---------------------------------------------------------------------------

def _b64url_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64url_decode(text: str) -> bytes:
    if not isinstance(text, str) or not text:
        raise ValueError("empty segment")
    padded = text + "=" * (-len(text) % 4)
    return base64.urlsafe_b64decode(padded.encode("ascii"))


def _decode_key_material(value: str) -> bytes:
    """接受標準或 URL-safe base64（有無補齊皆可）。"""
    value = (value or "").strip()
    padded = value + "=" * (-len(value) % 4)
    try:
        if "-" in value or "_" in value:
            return base64.urlsafe_b64decode(padded)
        return base64.b64decode(padded, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ValueError("not valid base64") from exc


_key_cache: Dict[str, Ed25519PrivateKey] = {}


def _load_private_key() -> Ed25519PrivateKey:
    raw_env = os.environ.get(SIGNING_KEY_ENV, "").strip()
    if not raw_env:
        raise SigningKeyUnavailable()
    cached = _key_cache.get(raw_env)
    if cached is not None:
        return cached
    try:
        raw = _decode_key_material(raw_env)
        if len(raw) != 32:
            raise ValueError(f"expected 32 bytes, got {len(raw)}")
        key = Ed25519PrivateKey.from_private_bytes(raw)
    except ValueError as exc:
        logger.error("%s 格式錯誤：%s", SIGNING_KEY_ENV, exc)
        raise SigningKeyUnavailable("授權簽章金鑰格式錯誤，請聯絡網站管理員。") from exc
    _key_cache.clear()
    _key_cache[raw_env] = key
    return key


def is_signing_configured() -> bool:
    try:
        _load_private_key()
        return True
    except SigningKeyUnavailable:
        return False


def _public_key_raw(private_key: Ed25519PrivateKey) -> bytes:
    return private_key.public_key().public_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PublicFormat.Raw,
    )


def public_key_b64() -> str:
    """目前簽章私鑰對應的公鑰（raw 32 bytes 的標準 base64）。"""
    return base64.b64encode(_public_key_raw(_load_private_key())).decode("ascii")


def generate_keypair() -> Tuple[str, str]:
    """產生一組新金鑰，回傳 (私鑰 base64, 公鑰 base64)。"""
    key = Ed25519PrivateKey.generate()
    private_raw = key.private_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PrivateFormat.Raw,
        encryption_algorithm=serialization.NoEncryption(),
    )
    return (
        base64.b64encode(private_raw).decode("ascii"),
        base64.b64encode(_public_key_raw(key)).decode("ascii"),
    )


def sign_payload(payload: Dict[str, Any]) -> str:
    body = json.dumps(
        payload, ensure_ascii=False, separators=(",", ":"), sort_keys=True
    ).encode("utf-8")
    signing_input = f"{TOKEN_VERSION}.{_b64url_encode(body)}"
    signature = _load_private_key().sign(signing_input.encode("ascii"))
    return f"{signing_input}.{_b64url_encode(signature)}"


def verify_token(
    token: str,
    *,
    verify_exp: bool = True,
    public_key: Optional[Ed25519PublicKey] = None,
    now: Optional[datetime] = None,
) -> Dict[str, Any]:
    """驗證 token 並回傳 payload。

    verify_exp=False 用於 refresh / deactivate：已過期的 token 仍可使用，
    但簽章一定要正確。失敗時丟出 LicenseError(INVALID_TOKEN / TOKEN_EXPIRED)。
    """
    invalid = LicenseError("INVALID_TOKEN", "授權憑證無效。", 401)
    if not isinstance(token, str):
        raise invalid
    parts = token.strip().split(".")
    if len(parts) != 3 or parts[0] != TOKEN_VERSION:
        raise invalid

    if public_key is None:
        public_key = _load_private_key().public_key()

    try:
        signature = _b64url_decode(parts[2])
        public_key.verify(signature, f"{parts[0]}.{parts[1]}".encode("ascii"))
    except (InvalidSignature, ValueError, UnicodeEncodeError):
        raise invalid

    try:
        payload = json.loads(_b64url_decode(parts[1]).decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        raise invalid
    if not isinstance(payload, dict):
        raise invalid
    for field in ("sub", "device_id", "iat", "exp"):
        if field not in payload:
            raise invalid
    if not isinstance(payload["iat"], int) or not isinstance(payload["exp"], int):
        raise invalid

    if verify_exp:
        now_ts = _to_unix(now or _utcnow())
        if payload["exp"] <= now_ts:
            raise LicenseError("TOKEN_EXPIRED", "授權憑證已過期，請連網更新。", 401)
    return payload


# ---------------------------------------------------------------------------
# 訂閱判斷
# ---------------------------------------------------------------------------

def is_subscription_active(
    tier_code: Optional[str],
    status: Optional[str],
    period_end: Optional[datetime],
    now: Optional[datetime] = None,
) -> bool:
    now = now or _utcnow()
    if status not in ACTIVE_STATUSES:
        return False
    if tier_code == DESKTOP_PLAN:
        return period_end is None or period_end > now
    if tier_code in LEGACY_PLANS:
        return period_end is not None and period_end > now
    return False


def is_subscription_dict_active(sub: Optional[Dict[str, Any]]) -> bool:
    """同 is_subscription_active，但吃 UserManager 的 subscription dict
    （current_period_end 為 ISO 字串，可帶 Z）。"""
    if not sub:
        return False
    raw = sub.get("current_period_end")
    period_end = None
    if raw:
        try:
            period_end = datetime.fromisoformat(str(raw).rstrip("Z"))
        except ValueError:
            return False
        if period_end.tzinfo is not None:
            period_end = period_end.replace(tzinfo=None)
    return is_subscription_active(sub.get("tier_code"), sub.get("status"), period_end)


def _subscription_snapshot(db, user_id: str) -> Optional[UserSubscription]:
    return db.execute(
        select(UserSubscription).where(UserSubscription.user_id == user_id)
    ).scalar_one_or_none()


def user_license_status(user_id: str) -> Dict[str, Any]:
    """給網站前端與後台顯示用的授權狀態摘要。"""
    now = _utcnow()
    with get_db() as db:
        sub = _subscription_snapshot(db, user_id)
        active = bool(sub) and is_subscription_active(
            sub.tier_code, sub.status, sub.current_period_end, now
        )
        max_devices = _effective_max_devices(db, user_id)
        used = _active_device_count(db, user_id)
        return {
            "active": active,
            "plan": sub.tier_code if sub else None,
            "sub_status": sub.status if sub else None,
            "sub_period_end": _iso_z(sub.current_period_end) if sub else None,
            "max_devices": max_devices,
            "devices_used": used,
        }


# ---------------------------------------------------------------------------
# site_settings 讀寫
# ---------------------------------------------------------------------------

def _get_setting(key: str) -> Optional[str]:
    with get_db() as db:
        row = db.get(SiteSettings, key)
        if row is None or row.value in (None, ""):
            return None
        return row.value


def _set_setting(key: str, value: Optional[str]) -> None:
    with get_db() as db:
        row = db.get(SiteSettings, key)
        if value is None:
            if row is not None:
                db.delete(row)
            return
        now = _utcnow()
        if row is None:
            db.add(SiteSettings(key=key, value=value, updated_at=now))
        else:
            row.value = value
            row.updated_at = now


def _get_json_setting(key: str) -> Optional[Any]:
    raw = _get_setting(key)
    if raw is None:
        return None
    try:
        return json.loads(raw)
    except (ValueError, TypeError):
        logger.warning("site_settings[%s] 不是合法 JSON，改用預設值", key)
        return None


# --- 裝置上限 ---------------------------------------------------------------

def get_default_max_devices() -> int:
    raw = _get_setting(SETTING_MAX_DEVICES)
    try:
        value = int(raw) if raw is not None else DEFAULT_MAX_DEVICES
    except ValueError:
        value = DEFAULT_MAX_DEVICES
    return max(1, min(value, MAX_DEVICES_CAP))


def _validate_max_devices(value: Any) -> int:
    if isinstance(value, bool):
        raise ValueError("裝置上限必須是整數。")
    try:
        number = int(value)
    except (TypeError, ValueError):
        raise ValueError("裝置上限必須是整數。")
    if number < 1 or number > MAX_DEVICES_CAP:
        raise ValueError(f"裝置上限必須介於 1 到 {MAX_DEVICES_CAP} 之間。")
    return number


def set_default_max_devices(value: Any) -> int:
    number = _validate_max_devices(value)
    _set_setting(SETTING_MAX_DEVICES, str(number))
    return number


def _effective_max_devices(db, user_id: str) -> int:
    lic = db.execute(
        select(DesktopLicense).where(DesktopLicense.user_id == user_id)
    ).scalar_one_or_none()
    if lic is not None and lic.max_devices:
        return lic.max_devices
    return get_default_max_devices()


def set_user_max_devices(user_id: str, value: Any) -> Optional[int]:
    """設定個別用戶的裝置上限；value 為 None 時清除覆寫，回到全站預設。"""
    number = None if value in (None, "") else _validate_max_devices(value)
    with get_db() as db:
        if db.get(User, user_id) is None:
            raise LookupError("找不到此用戶。")
        lic = _ensure_license_row(db, user_id)
        lic.max_devices = number
        lic.touch()
    return number


def _ensure_license_row(db, user_id: str, *, lock: bool = False) -> DesktopLicense:
    stmt = select(DesktopLicense).where(DesktopLicense.user_id == user_id)
    if lock:
        stmt = stmt.with_for_update()
    lic = db.execute(stmt).scalar_one_or_none()
    if lic is not None:
        return lic
    now = _utcnow()
    lic = DesktopLicense(user_id=user_id, created_at=now, updated_at=now)
    if db.get_bind().dialect.name == "sqlite":
        # SQLite 寫入本來就是序列化的，且 pysqlite 的 SAVEPOINT 不可靠
        db.add(lic)
        db.flush()
        return lic
    try:
        with db.begin_nested():
            db.add(lic)
    except IntegrityError:
        # 另一個請求剛好同時建立了這一列
        lic = db.execute(stmt).scalar_one()
    return lic


def _active_device_count(db, user_id: str) -> int:
    return db.execute(
        select(func.count()).select_from(DeviceActivation).where(
            DeviceActivation.user_id == user_id,
            DeviceActivation.is_revoked.is_(False),
        )
    ).scalar_one()


# --- 模型清單 manifest -------------------------------------------------------

def get_models_manifest() -> Dict[str, Any]:
    stored = _get_json_setting(SETTING_MODELS_MANIFEST)
    if isinstance(stored, dict):
        return stored
    return _default_models_manifest()


def default_models_manifest() -> Dict[str, Any]:
    return _default_models_manifest()


def _validate_manifest(manifest: Any) -> Dict[str, Any]:
    if not isinstance(manifest, dict):
        raise ValueError("模型清單必須是 JSON 物件。")
    models = manifest.get("models")
    if not isinstance(models, list) or not models:
        raise ValueError("模型清單的 models 必須是非空陣列。")
    seen = set()
    for index, item in enumerate(models):
        if not isinstance(item, dict):
            raise ValueError(f"models[{index}] 必須是 JSON 物件。")
        tag = item.get("ollama_tag")
        model_id = item.get("id")
        if not isinstance(tag, str) or not tag.strip():
            raise ValueError(f"models[{index}] 缺少 ollama_tag。")
        if not isinstance(model_id, str) or not model_id.strip():
            raise ValueError(f"models[{index}] 缺少 id。")
        if model_id in seen:
            raise ValueError(f"模型 id「{model_id}」重複。")
        seen.add(model_id)
        reqs = item.get("requirements", [])
        if not isinstance(reqs, list) or not all(isinstance(r, dict) for r in reqs):
            raise ValueError(f"models[{index}].requirements 必須是物件陣列。")
    embedding = manifest.get("embedding")
    if not isinstance(embedding, dict) or not isinstance(embedding.get("ollama_tag"), str) \
            or not embedding["ollama_tag"].strip():
        raise ValueError("模型清單缺少 embedding.ollama_tag。")
    return manifest


def set_models_manifest(manifest: Optional[Any]) -> Dict[str, Any]:
    """儲存模型清單；manifest 為 None 時恢復預設值。"""
    if manifest is None:
        _set_setting(SETTING_MODELS_MANIFEST, None)
        return get_models_manifest()
    manifest = dict(_validate_manifest(manifest))
    manifest["updated_at"] = _iso_z(_utcnow())
    _set_setting(SETTING_MODELS_MANIFEST, json.dumps(manifest, ensure_ascii=False))
    return manifest


# --- 下載資訊（安裝檔版本、網址、原始碼連結）---------------------------------

_DOWNLOAD_STR_FIELDS = (
    "version", "installer_url", "sha256", "released_at",
    "release_notes", "source_url", "upstream_url",
)


def get_download_info() -> Dict[str, Any]:
    info = _default_download_info()
    stored = _get_json_setting(SETTING_DOWNLOAD_INFO)
    if isinstance(stored, dict):
        for key in info:
            if key in stored and stored[key] not in (None, ""):
                info[key] = stored[key]
    return info


def _validate_url(value: str, field: str) -> str:
    value = (value or "").strip()
    if not value:
        return ""
    if value.startswith("/") or value.startswith("https://") or value.startswith("http://"):
        return value
    raise ValueError(f"{field} 必須是 http(s):// 開頭的網址或以 / 開頭的站內路徑。")


def set_download_info(data: Dict[str, Any]) -> Dict[str, Any]:
    if not isinstance(data, dict):
        raise ValueError("下載資訊必須是 JSON 物件。")
    current = get_download_info()
    for key in _DOWNLOAD_STR_FIELDS:
        if key in data:
            current[key] = str(data[key] or "").strip()
    for key in ("installer_url", "source_url", "upstream_url"):
        current[key] = _validate_url(current[key], key)
    if not current["source_url"]:
        # AGPL-3.0：原始碼連結不可留空
        current["source_url"] = DEFAULT_SOURCE_URL
    if "size_mb" in data:
        raw = data["size_mb"]
        if raw in (None, ""):
            current["size_mb"] = None
        else:
            try:
                current["size_mb"] = round(float(raw), 1)
            except (TypeError, ValueError):
                raise ValueError("size_mb 必須是數字。")
    _set_setting(SETTING_DOWNLOAD_INFO, json.dumps(current, ensure_ascii=False))
    return current


# ---------------------------------------------------------------------------
# 簽發
# ---------------------------------------------------------------------------

def _build_payload(
    user: User, sub: UserSubscription, device_id: str, now: datetime
) -> Dict[str, Any]:
    iat = _to_unix(now)
    exp = _to_unix(now + OFFLINE_GRACE)
    if sub.current_period_end is not None:
        exp = min(exp, _to_unix(sub.current_period_end))
    return {
        "sub": user.user_id,
        "username": user.username,
        "device_id": device_id,
        "plan": sub.tier_code,
        "sub_status": sub.status,
        "sub_period_end": _iso_z(sub.current_period_end),
        "iat": iat,
        "exp": exp,
    }


def _device_to_dict(row: DeviceActivation, username: Optional[str] = None) -> Dict[str, Any]:
    data = {
        "id": row.id,
        "user_id": row.user_id,
        "device_id": row.device_id,
        "device_name": row.device_name,
        "activated_at": _iso_z(row.activated_at),
        "last_refresh_at": _iso_z(row.last_refresh_at),
        "is_revoked": row.is_revoked,
        "revoked_at": _iso_z(row.revoked_at),
        "revoked_by": row.revoked_by,
    }
    if username is not None:
        data["username"] = username
    return data


def _license_result(
    token: str, payload: Dict[str, Any], device: DeviceActivation,
    devices_used: int, max_devices: int,
) -> Dict[str, Any]:
    return {
        "token": token,
        "license": {
            "plan": payload["plan"],
            "sub_status": payload["sub_status"],
            "sub_period_end": payload["sub_period_end"],
            "iat": payload["iat"],
            "exp": payload["exp"],
            "devices_used": devices_used,
            "max_devices": max_devices,
        },
        "device": _device_to_dict(device),
    }


def _require_active_subscription(db, user_id: str, now: datetime) -> UserSubscription:
    sub = _subscription_snapshot(db, user_id)
    if sub is None or not is_subscription_active(
        sub.tier_code, sub.status, sub.current_period_end, now
    ):
        raise LicenseError(
            "SUBSCRIPTION_INACTIVE",
            "此帳號目前沒有有效的訂閱，請先到網站訂閱桌面版。",
            403,
        )
    return sub


def _clean_device_fields(device_id: Any, device_name: Any) -> Tuple[str, str]:
    device_id = str(device_id or "").strip()
    device_name = str(device_name or "").strip()[:DEVICE_NAME_MAX_LEN]
    if not device_id or len(device_id) > DEVICE_ID_MAX_LEN:
        raise LicenseError(
            "INVALID_REQUEST",
            f"device_id 為必填欄位，長度不可超過 {DEVICE_ID_MAX_LEN} 字元。",
            400,
        )
    return device_id, device_name


def activate(
    *, user_id: str, device_id: Any, device_name: Any
) -> Dict[str, Any]:
    """為已驗證帳密的用戶啟用一台裝置並簽發 token。

    同一台裝置（device_id 相同）重複啟用不會多佔名額；曾被撤銷的裝置
    重新啟用時需要有空的名額。
    """
    device_id, device_name = _clean_device_fields(device_id, device_name)
    _load_private_key()  # 金鑰缺漏時先失敗，不留下啟用紀錄
    now = _utcnow()

    with get_db() as db:
        user = db.get(User, user_id)
        if user is None or not user.is_active:
            raise LicenseError("ACCOUNT_DISABLED", "此帳號已停用。", 403)
        sub = _require_active_subscription(db, user_id, now)

        # 鎖住用戶的授權列，避免同時啟用兩台時超過上限
        _ensure_license_row(db, user_id, lock=True)
        max_devices = _effective_max_devices(db, user_id)

        row = db.execute(
            select(DeviceActivation).where(
                DeviceActivation.user_id == user_id,
                DeviceActivation.device_id == device_id,
            )
        ).scalar_one_or_none()

        if row is None or row.is_revoked:
            used = _active_device_count(db, user_id)
            if used >= max_devices:
                active_rows = db.execute(
                    select(DeviceActivation).where(
                        DeviceActivation.user_id == user_id,
                        DeviceActivation.is_revoked.is_(False),
                    ).order_by(DeviceActivation.activated_at)
                ).scalars().all()
                raise LicenseError(
                    "DEVICE_LIMIT_REACHED",
                    f"已達裝置上限（{max_devices} 台），請先在網站或其他裝置上停用一台。",
                    403,
                    extra={
                        "max_devices": max_devices,
                        "devices": [
                            {
                                "device_name": r.device_name,
                                "activated_at": _iso_z(r.activated_at),
                                "last_refresh_at": _iso_z(r.last_refresh_at),
                            }
                            for r in active_rows
                        ],
                    },
                )
            if row is None:
                row = DeviceActivation(user_id=user_id, device_id=device_id)
                db.add(row)
            row.is_revoked = False
            row.revoked_at = None
            row.revoked_by = None
            row.activated_at = now

        row.device_name = device_name or row.device_name or ""
        row.last_refresh_at = now
        db.flush()

        payload = _build_payload(user, sub, device_id, now)
        token = sign_payload(payload)
        used = _active_device_count(db, user_id)
        logger.info("[License] 用戶 %s 啟用裝置 %s（%d/%d）", user_id, device_id, used, max_devices)
        return _license_result(token, payload, row, used, max_devices)


def _find_device_for_token(db, payload: Dict[str, Any]) -> DeviceActivation:
    row = db.execute(
        select(DeviceActivation).where(
            DeviceActivation.user_id == str(payload["sub"]),
            DeviceActivation.device_id == str(payload["device_id"]),
        )
    ).scalar_one_or_none()
    if row is None:
        raise LicenseError("DEVICE_NOT_ACTIVATED", "此裝置尚未啟用，請重新登入啟用。", 403)
    # 撤銷後重新啟用會重設 activated_at；撤銷前簽發的舊 token 不能再續期
    stale = payload["iat"] < _to_unix(row.activated_at)
    if row.is_revoked or stale:
        raise LicenseError("DEVICE_REVOKED", "此裝置的授權已被撤銷，請重新登入啟用。", 403)
    return row


def refresh(token: str) -> Dict[str, Any]:
    """以舊 token（可已過期，簽章須正確）換發新 token。"""
    payload = verify_token(token, verify_exp=False)
    now = _utcnow()
    with get_db() as db:
        row = _find_device_for_token(db, payload)
        user = db.get(User, row.user_id)
        if user is None or not user.is_active:
            raise LicenseError("ACCOUNT_DISABLED", "此帳號已停用。", 403)
        sub = _require_active_subscription(db, user.user_id, now)

        row.last_refresh_at = now
        db.flush()
        new_payload = _build_payload(user, sub, row.device_id, now)
        new_token = sign_payload(new_payload)
        return _license_result(
            new_token, new_payload, row,
            _active_device_count(db, user.user_id),
            _effective_max_devices(db, user.user_id),
        )


def deactivate(token: str) -> Dict[str, Any]:
    """裝置自行停用（釋出名額）。重複呼叫視為成功。"""
    payload = verify_token(token, verify_exp=False)
    now = _utcnow()
    with get_db() as db:
        row = db.execute(
            select(DeviceActivation).where(
                DeviceActivation.user_id == str(payload["sub"]),
                DeviceActivation.device_id == str(payload["device_id"]),
            )
        ).scalar_one_or_none()
        if row is None:
            raise LicenseError("DEVICE_NOT_ACTIVATED", "此裝置尚未啟用。", 403)
        if payload["iat"] < _to_unix(row.activated_at):
            # 撤銷前的舊 token 不能停用之後重新啟用的同一台裝置
            raise LicenseError("DEVICE_REVOKED", "此裝置的授權已被撤銷。", 403)
        if not row.is_revoked:
            row.is_revoked = True
            row.revoked_at = now
            row.revoked_by = "user"
        return {"device": _device_to_dict(row)}


# ---------------------------------------------------------------------------
# 裝置管理（網站用戶自己 / 後台）
# ---------------------------------------------------------------------------

def list_user_devices(user_id: str, *, include_revoked: bool = False) -> List[Dict[str, Any]]:
    with get_db() as db:
        stmt = select(DeviceActivation).where(DeviceActivation.user_id == user_id)
        if not include_revoked:
            stmt = stmt.where(DeviceActivation.is_revoked.is_(False))
        rows = db.execute(stmt.order_by(DeviceActivation.activated_at.desc())).scalars().all()
        return [_device_to_dict(r) for r in rows]


def list_all_devices(
    *, include_revoked: bool = True, query: str = "", limit: int = 500
) -> List[Dict[str, Any]]:
    with get_db() as db:
        stmt = select(DeviceActivation, User.username).join(
            User, User.user_id == DeviceActivation.user_id
        )
        if not include_revoked:
            stmt = stmt.where(DeviceActivation.is_revoked.is_(False))
        query = (query or "").strip().lower()
        if query:
            like = f"%{query}%"
            stmt = stmt.where(
                func.lower(User.username).like(like)
                | func.lower(DeviceActivation.device_name).like(like)
                | func.lower(DeviceActivation.device_id).like(like)
            )
        stmt = stmt.order_by(DeviceActivation.activated_at.desc()).limit(limit)
        return [_device_to_dict(row, username) for row, username in db.execute(stmt).all()]


def revoke_device(activation_id: int, *, by: str, user_id: Optional[str] = None) -> Dict[str, Any]:
    """撤銷一台裝置。user_id 有值時只允許撤銷該用戶自己的裝置。"""
    now = _utcnow()
    with get_db() as db:
        row = db.get(DeviceActivation, activation_id)
        if row is None or (user_id is not None and row.user_id != user_id):
            raise LookupError("找不到此裝置。")
        if not row.is_revoked:
            row.is_revoked = True
            row.revoked_at = now
            row.revoked_by = by
            logger.info("[License] 裝置 %s（用戶 %s）已由 %s 撤銷", row.device_id, row.user_id, by)
        return _device_to_dict(row)


def list_license_overrides() -> Dict[str, int]:
    """{user_id: max_devices}，只列出有個別覆寫的用戶。"""
    with get_db() as db:
        rows = db.execute(
            select(DesktopLicense).where(DesktopLicense.max_devices.is_not(None))
        ).scalars().all()
        return {r.user_id: r.max_devices for r in rows}
