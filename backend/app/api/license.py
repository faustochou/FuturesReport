"""
桌面版授權 API。

POST /api/license/activate     {username, password, device_id, device_name}
POST /api/license/refresh      {token}            舊 token 可已過期，簽章須正確
POST /api/license/deactivate   {token}
GET  /api/license/models       模型清單 manifest（後台可編輯）
GET  /api/license/public-key   驗簽用公鑰
GET  /api/license/download     安裝檔版本、網址、原始碼連結（下載頁用）
GET  /api/license/me           網站登入用戶的授權狀態與裝置清單
POST /api/license/me/devices/<id>/deactivate   網站上自行停用裝置

錯誤回應格式：{"success": false, "error": "...", "code": "<錯誤碼>"}
token 格式見 services/license_service.py。
"""

from flask import jsonify, request

from . import license_bp
from ..models.user import UserManager
from ..services import license_service as lic
from ..utils.auth import current_user, require_auth


def _error(exc: lic.LicenseError):
    body = {"success": False, "error": exc.message, "code": exc.code}
    body.update(exc.extra)
    return jsonify(body), exc.http_status


def _token_from_body() -> str:
    data = request.get_json(silent=True) or {}
    return str(data.get("token") or "").strip()


@license_bp.route("/activate", methods=["POST"])
def activate():
    data = request.get_json(silent=True) or {}
    username = str(data.get("username") or "")
    password = str(data.get("password") or "")
    if not username or not password:
        return _error(lic.LicenseError(
            "INVALID_REQUEST", "username 與 password 為必填欄位。", 400
        ))

    user = UserManager.authenticate(username=username, password=password)
    if not user:
        return _error(lic.LicenseError(
            "INVALID_CREDENTIALS", "帳號或密碼錯誤。", 401
        ))

    try:
        result = lic.activate(
            user_id=user["user_id"],
            device_id=data.get("device_id"),
            device_name=data.get("device_name"),
        )
    except lic.LicenseError as exc:
        return _error(exc)

    fresh = UserManager.get_user(user["user_id"]) or user
    result["user"] = UserManager.public_user(fresh)
    return jsonify({"success": True, "data": result})


@license_bp.route("/refresh", methods=["POST"])
def refresh():
    token = _token_from_body()
    if not token:
        return _error(lic.LicenseError("INVALID_REQUEST", "token 為必填欄位。", 400))
    try:
        result = lic.refresh(token)
    except lic.LicenseError as exc:
        return _error(exc)

    user = UserManager.get_user(result["device"]["user_id"])
    result["user"] = UserManager.public_user(user) if user else None
    return jsonify({"success": True, "data": result})


@license_bp.route("/deactivate", methods=["POST"])
def deactivate():
    token = _token_from_body()
    if not token:
        return _error(lic.LicenseError("INVALID_REQUEST", "token 為必填欄位。", 400))
    try:
        result = lic.deactivate(token)
    except lic.LicenseError as exc:
        return _error(exc)
    return jsonify({"success": True, "data": result})


@license_bp.route("/models", methods=["GET"])
def models_manifest():
    return jsonify({"success": True, "data": lic.get_models_manifest()})


@license_bp.route("/public-key", methods=["GET"])
def public_key():
    try:
        key = lic.public_key_b64()
    except lic.LicenseError as exc:
        return _error(exc)
    return jsonify({
        "success": True,
        "data": {
            "algorithm": "Ed25519",
            "format": "raw-base64",
            "token_version": lic.TOKEN_VERSION,
            "public_key": key,
        },
    })


@license_bp.route("/download", methods=["GET"])
def download_info():
    data = lic.get_download_info()
    data["max_devices"] = lic.get_default_max_devices()
    data["offline_days"] = lic.OFFLINE_GRACE.days
    return jsonify({"success": True, "data": data})


@license_bp.route("/me", methods=["GET"])
@require_auth
def my_license():
    user = current_user()
    return jsonify({
        "success": True,
        "data": {
            "status": lic.user_license_status(user["user_id"]),
            "devices": lic.list_user_devices(user["user_id"]),
        },
    })


@license_bp.route("/me/devices/<int:activation_id>/deactivate", methods=["POST"])
@require_auth
def deactivate_my_device(activation_id: int):
    user = current_user()
    try:
        device = lic.revoke_device(activation_id, by="user", user_id=user["user_id"])
    except LookupError as exc:
        return jsonify({"success": False, "error": str(exc), "code": "DEVICE_NOT_FOUND"}), 404
    return jsonify({"success": True, "data": {"device": device}})
