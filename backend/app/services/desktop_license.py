"""
桌面版的授權用戶端。

網站（license_service.py）簽發 Ed25519 token：``v1.<payload>.<sig>``，
exp = 簽發時間 + 7 天（不超過訂閱到期日）。桌面版：

- 以內嵌公鑰（環境變數 LICENSE_PUBLIC_KEY，由安裝檔寫入）離線驗簽，不信任網路上取得的公鑰；
- token 綁定本機 device_id（安裝時產生、存在資料夾內）；
- 背景每 24 小時連網 refresh 一次；離線最多撐到 exp（7 天）；
- 網站明確拒絕（裝置被解除、訂閱失效、帳號停用）時立即鎖定；
- 若系統時間被調回（早於曾看過的時間超過一天）視為時鐘異常並鎖定，連網 refresh 後恢復。

狀態 state：
  unactivated  從未啟用（或已解除）
  active       可正常使用
  expired      token 已過期（超過 7 天沒連網，或訂閱到期）
  revoked      網站拒絕 refresh（reason 為網站回傳的錯誤碼）
  clock_error  系統時間異常
  invalid      token 簽章或裝置不符
  misconfigured 安裝檔缺少公鑰
"""

from __future__ import annotations

import os
import platform
import threading
import time
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, Optional

import httpx
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from . import desktop_mode
from .license_service import LicenseError, _decode_key_material, verify_token
from ..utils.logger import get_logger

logger = get_logger("futuresreport.desktop.license")

PUBLIC_KEY_ENV = "LICENSE_PUBLIC_KEY"
SERVER_URL_ENV = "LICENSE_SERVER_URL"
DEFAULT_SERVER_URL = "https://report.nexorasocial.net"
STATE_FILE = "license.json"

REFRESH_INTERVAL = 24 * 3600
CHECK_INTERVAL = 15 * 60
CLOCK_TOLERANCE = 24 * 3600
HTTP_TIMEOUT = 20.0

# 網站明確拒絕 refresh 的錯誤碼：立即鎖定並丟棄 token
REJECTING_CODES = frozenset({
    "DEVICE_REVOKED",
    "DEVICE_NOT_ACTIVATED",
    "SUBSCRIPTION_INACTIVE",
    "ACCOUNT_DISABLED",
    "INVALID_TOKEN",
})

_lock = threading.RLock()
_refresher: Optional[threading.Thread] = None
_stop = threading.Event()


class DesktopLicenseError(Exception):
    def __init__(self, code: str, message: str, status: int = 400):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


# ---------------------------------------------------------------------------
# 狀態檔
# ---------------------------------------------------------------------------

def _state_path() -> str:
    return os.path.join(desktop_mode.data_dir(), STATE_FILE)


def _load() -> Dict[str, Any]:
    return desktop_mode.read_json_file(_state_path())


def _save(state: Dict[str, Any]) -> None:
    desktop_mode.write_json_file(_state_path(), state)


def device_id() -> str:
    """本機裝置識別碼：第一次呼叫時產生並保存，之後固定不變。"""
    with _lock:
        state = _load()
        if not state.get("device_id"):
            state["device_id"] = f"fr-{uuid.uuid4()}"
            _save(state)
        return state["device_id"]


def device_name() -> str:
    return (platform.node() or "Windows PC")[:200]


def server_url() -> str:
    return (os.environ.get(SERVER_URL_ENV) or DEFAULT_SERVER_URL).rstrip("/")


def _public_key() -> Optional[Ed25519PublicKey]:
    raw = os.environ.get(PUBLIC_KEY_ENV, "").strip()
    if not raw:
        return None
    try:
        key = _decode_key_material(raw)
        return Ed25519PublicKey.from_public_bytes(key)
    except ValueError:
        logger.error("%s 格式錯誤", PUBLIC_KEY_ENV)
        return None


def _iso(ts: Optional[float]) -> Optional[str]:
    if not ts:
        return None
    return datetime.fromtimestamp(ts, tz=timezone.utc).isoformat().replace("+00:00", "Z")


# ---------------------------------------------------------------------------
# 狀態判斷
# ---------------------------------------------------------------------------

def _verify(token: str, key: Ed25519PublicKey) -> Optional[Dict[str, Any]]:
    try:
        return verify_token(token, verify_exp=False, public_key=key)
    except LicenseError:
        return None


def status(now: Optional[float] = None) -> Dict[str, Any]:
    """目前授權狀態。now 只給測試／預估用；只有以真實時鐘呼叫時才會更新 last_seen。"""
    real_clock = now is None
    now = time.time() if now is None else now
    with _lock:
        state = _load()
        result: Dict[str, Any] = {
            "state": "unactivated",
            "reason": state.get("reason"),
            "username": state.get("username"),
            "plan": None,
            "sub_status": None,
            "sub_period_end": None,
            "expires_at": None,
            "last_refresh_at": _iso(state.get("last_refresh_at")),
            "last_error": state.get("last_error"),
            "device_id": state.get("device_id"),
            "server_url": server_url(),
        }

        key = _public_key()
        if key is None:
            result["state"] = "misconfigured"
            return result

        token = state.get("token")
        if not token:
            if state.get("reason"):
                result["state"] = "revoked"
            return result

        payload = _verify(token, key)
        if payload is None or payload.get("device_id") != state.get("device_id"):
            result["state"] = "invalid"
            return result

        result.update(
            username=payload.get("username") or state.get("username"),
            plan=payload.get("plan"),
            sub_status=payload.get("sub_status"),
            sub_period_end=payload.get("sub_period_end"),
            expires_at=_iso(payload["exp"]),
        )

        last_seen = float(state.get("last_seen", 0) or 0)
        if now + CLOCK_TOLERANCE < last_seen or now + CLOCK_TOLERANCE < payload["iat"]:
            result["state"] = "clock_error"
            return result
        if real_clock and now > last_seen + 3600:
            state["last_seen"] = now
            _save(state)

        result["state"] = "active" if payload["exp"] > now else "expired"
        return result


def is_active() -> bool:
    return status()["state"] == "active"


# ---------------------------------------------------------------------------
# 與網站溝通
# ---------------------------------------------------------------------------

def _post(path: str, body: Dict[str, Any]) -> Dict[str, Any]:
    """POST 到網站授權 API；回傳 data，或丟出 DesktopLicenseError。"""
    url = f"{server_url()}/api/license/{path}"
    try:
        resp = httpx.post(url, json=body, timeout=HTTP_TIMEOUT)
    except httpx.HTTPError as exc:
        logger.warning("授權伺服器連線失敗：%s", exc)
        raise DesktopLicenseError("NETWORK", "無法連線到授權伺服器，請確認網路後再試。", 503)
    try:
        data = resp.json()
    except ValueError:
        data = {}
    if resp.status_code >= 400 or not data.get("success"):
        raise DesktopLicenseError(
            data.get("code") or f"HTTP_{resp.status_code}",
            data.get("error") or f"授權伺服器回應錯誤（HTTP {resp.status_code}）。",
            resp.status_code if resp.status_code >= 400 else 502,
        )
    return data.get("data") or {}


def _accept_token(state: Dict[str, Any], data: Dict[str, Any], now: float) -> None:
    key = _public_key()
    if key is None:
        raise DesktopLicenseError("MISCONFIGURED", "安裝檔缺少授權公鑰，請重新安裝。", 500)
    token = data.get("token") or ""
    payload = _verify(token, key)
    if payload is None or payload.get("device_id") != state["device_id"]:
        # 簽章不符：不是我們的網站簽發的（或被竄改），不接受
        raise DesktopLicenseError("INVALID_TOKEN", "授權伺服器回傳的憑證無法驗證。", 502)
    state.update(
        token=token,
        username=payload.get("username"),
        last_refresh_at=now,
        last_seen=max(float(state.get("last_seen", 0) or 0), now),
        last_error=None,
        reason=None,
    )


def activate(username: str, password: str) -> Dict[str, Any]:
    if not username or not password:
        raise DesktopLicenseError("INVALID_REQUEST", "請輸入網站帳號與密碼。", 400)
    dev = device_id()
    data = _post("activate", {
        "username": username,
        "password": password,
        "device_id": dev,
        "device_name": device_name(),
    })
    with _lock:
        state = _load()
        _accept_token(state, data, time.time())
        _save(state)
    return status()


def refresh() -> Dict[str, Any]:
    with _lock:
        state = _load()
        token = state.get("token")
    if not token:
        raise DesktopLicenseError("NOT_ACTIVATED", "尚未啟用桌面授權。", 400)

    now = time.time()
    try:
        data = _post("refresh", {"token": token})
    except DesktopLicenseError as exc:
        with _lock:
            state = _load()
            if exc.code in REJECTING_CODES:
                logger.warning("網站拒絕授權更新：%s", exc.code)
                state.pop("token", None)
                state["reason"] = exc.code
            state["last_error"] = {"code": exc.code, "message": exc.message, "at": _iso(now)}
            _save(state)
        raise

    with _lock:
        state = _load()
        _accept_token(state, data, now)
        _save(state)
    return status()


def deactivate() -> Dict[str, Any]:
    """在網站上釋放這台裝置的名額，並清除本機 token。"""
    with _lock:
        token = _load().get("token")
    if token:
        _post("deactivate", {"token": token})
    with _lock:
        state = _load()
        for field in ("token", "reason", "last_error", "last_refresh_at"):
            state.pop(field, None)
        _save(state)
    return status()


# ---------------------------------------------------------------------------
# 背景更新
# ---------------------------------------------------------------------------

def refresh_if_due(now: Optional[float] = None) -> bool:
    """有 token 且距上次更新超過 24 小時（或已過期）時連網更新；回傳是否有嘗試。"""
    now = time.time() if now is None else now
    with _lock:
        state = _load()
        if not state.get("token"):
            return False
        last = float(state.get("last_refresh_at", 0) or 0)
    current = status(now)["state"]
    if current not in ("active", "expired", "clock_error"):
        return False
    if current == "active" and now - last < REFRESH_INTERVAL:
        return False
    try:
        refresh()
    except DesktopLicenseError as exc:
        logger.info("背景授權更新失敗：%s", exc.code)
    return True


def _refresh_loop() -> None:
    while not _stop.is_set():
        try:
            refresh_if_due()
        except Exception:  # 背景執行緒不能死
            logger.exception("背景授權更新發生例外")
        _stop.wait(CHECK_INTERVAL)


def start_refresher() -> None:
    global _refresher
    if _refresher is not None and _refresher.is_alive():
        return
    _stop.clear()
    _refresher = threading.Thread(target=_refresh_loop, name="desktop-license-refresh", daemon=True)
    _refresher.start()


def stop_refresher() -> None:
    _stop.set()
