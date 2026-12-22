"""
桌面版（APP_MODE=desktop）的執行模式層。

桌面版把同一套後端跑在使用者電腦上（Electron 啟動，只綁 127.0.0.1）：
- 只有一個本機使用者（LOCAL_USERNAME），不需要登入網站帳號以外的帳密；
- 是否可用由「桌面授權」決定（見 desktop_license.py：網站簽發、內嵌公鑰驗簽、
  至少每 7 天連網更新一次）；
- LLM 一律是本機 Ollama（provider "local"），模型由使用者在設定精靈中挑選；
- 網站端的功能（後台、Stripe 訂閱、授權伺服器、API 金鑰設定、平台模型）全部關閉。

授權失效時只保留唯讀（GET）請求，讓使用者仍能查看與匯出既有的專案和報告，
以及 /api/desktop/* 的重新啟用流程。
"""

from __future__ import annotations

import json
import os
import tempfile
import threading
from typing import Any, Dict, Optional

from flask import g, jsonify, request

from ..config import Config
from ..utils.logger import get_logger

logger = get_logger("futuresreport.desktop")

APP_MODE_ENV = "APP_MODE"
DATA_DIR_ENV = "DESKTOP_DATA_DIR"
SETTINGS_FILE = "desktop_settings.json"

LOCAL_USERNAME = "local"
DEFAULT_LOCAL_LLM_BASE_URL = "http://127.0.0.1:11434/v1"

# 桌面版不提供的網站端 API（前綴比對）
UNAVAILABLE_PREFIXES = (
    "/api/admin",
    "/api/subscription",
    "/api/license",
)
# /api/auth 底下仍可用的端點；其餘（註冊、登入、API 金鑰、平台模型）在桌面版關閉
AUTH_ALLOWED = frozenset({"/api/auth/me", "/api/auth/providers", "/api/auth/logout"})

_settings_lock = threading.Lock()


def is_desktop() -> bool:
    return os.environ.get(APP_MODE_ENV, "server").strip().lower() == "desktop"


def data_dir() -> str:
    path = os.environ.get(DATA_DIR_ENV) or Config.DATA_FOLDER
    path = os.path.abspath(path)
    os.makedirs(path, exist_ok=True)
    return path


def local_llm_base_url() -> str:
    return (os.environ.get("LOCAL_LLM_BASE_URL") or DEFAULT_LOCAL_LLM_BASE_URL).rstrip("/")


def ollama_base_url() -> str:
    """Ollama 原生 API 的根網址（/v1 是 OpenAI 相容層）。"""
    base = local_llm_base_url()
    return base[: -len("/v1")] if base.endswith("/v1") else base


# ---------------------------------------------------------------------------
# 桌面設定檔（所選模型、模型存放資料夾）
# ---------------------------------------------------------------------------

def _settings_path() -> str:
    return os.path.join(data_dir(), SETTINGS_FILE)


def read_json_file(path: str) -> Dict[str, Any]:
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as exc:
        logger.warning("無法讀取 %s：%s", path, exc)
        return {}


def write_json_file(path: str, data: Dict[str, Any]) -> None:
    """原子寫入（先寫暫存檔再取代），避免當機時留下半個檔案。"""
    directory = os.path.dirname(path)
    os.makedirs(directory, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".tmp-", dir=directory)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


def load_settings() -> Dict[str, Any]:
    data = read_json_file(_settings_path())
    return {
        "model": data.get("model") or None,
        "models_dir": data.get("models_dir") or None,
    }


def save_settings(**updates: Any) -> Dict[str, Any]:
    with _settings_lock:
        current = read_json_file(_settings_path())
        current.update(updates)
        write_json_file(_settings_path(), current)
    return load_settings()


def local_llm_config() -> Optional[Dict[str, str]]:
    """桌面版的 LLM 設定；尚未選模型時回傳 None（前端會導向設定精靈）。"""
    model = load_settings()["model"]
    if not model:
        return None
    return {
        "provider": "local",
        "model": model,
        "base_url": local_llm_base_url(),
        "api_key": "local",
    }


# ---------------------------------------------------------------------------
# 本機使用者
# ---------------------------------------------------------------------------

def local_user() -> Dict[str, Any]:
    """取得（必要時建立）唯一的本機使用者。"""
    from ..models.user import UserManager

    user = UserManager.get_user_by_username(LOCAL_USERNAME)
    if user:
        return user
    return UserManager.ensure_local_user(LOCAL_USERNAME)


# ---------------------------------------------------------------------------
# 請求守門
# ---------------------------------------------------------------------------

def _error(code: str, message: str, status: int, **extra: Any):
    body = {"success": False, "error": message, "code": code}
    body.update(extra)
    return jsonify(body), status


def _is_unavailable(path: str) -> bool:
    if any(path == p or path.startswith(p + "/") for p in UNAVAILABLE_PREFIXES):
        return True
    if path.startswith("/api/auth/") and path not in AUTH_ALLOWED:
        return True
    return False


def register_desktop_guard(app) -> None:
    """只在 desktop 模式註冊：關閉網站端功能，並依授權狀態放行請求。"""
    from . import desktop_license

    @app.before_request
    def _desktop_guard():
        path = request.path or ""
        if not path.startswith("/api/"):
            return None  # 前端靜態檔與 /health
        if path.startswith("/api/desktop/") or request.method == "OPTIONS":
            return None
        if _is_unavailable(path):
            return _error(
                "DESKTOP_UNAVAILABLE",
                "桌面版不提供此功能，請到網站管理帳號與訂閱。",
                404,
            )

        status = desktop_license.status()
        g.desktop_license = status
        if status["state"] == "active" or request.method in ("GET", "HEAD"):
            return None
        return _error(
            "LICENSE_REQUIRED",
            "桌面授權未啟用或已過期，請連網重新驗證。既有的專案與報告仍可查看與匯出。",
            403,
            license=status,
        )
