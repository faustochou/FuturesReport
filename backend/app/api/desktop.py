"""
桌面版專用 API（只在 APP_MODE=desktop 時註冊）。

/api/desktop/status            模式、授權狀態、本機使用者 session、模型設定
/api/desktop/license/activate  用網站帳密啟用這台電腦
/api/desktop/license/refresh   立即連網更新授權
/api/desktop/license/deactivate 釋放這台電腦的裝置名額
/api/desktop/hardware          顯示卡、記憶體、磁碟
/api/desktop/models            模型清單、已安裝、推薦、下載進度
/api/desktop/models/pull       下載模型（背景），GET 取進度
/api/desktop/models/select     選擇主要模型
/api/desktop/models/<tag>      DELETE 刪除模型
/api/desktop/settings          PUT 模型存放資料夾
"""

from flask import Blueprint, jsonify, request

from ..models.user import UserManager
from ..services import desktop_license, desktop_mode, local_models

desktop_bp = Blueprint("desktop", __name__)


def _ok(data):
    return jsonify({"success": True, "data": data})


def _fail(exc):
    return jsonify({"success": False, "error": exc.message, "code": exc.code}), exc.status


def _setup_state(settings, installed=None):
    """設定精靈是否完成：已選模型，且主要模型與向量模型都已安裝。"""
    if not settings["model"]:
        return False
    try:
        installed = local_models.installed_models() if installed is None else installed
    except local_models.LocalModelError:
        return True  # Ollama 暫時沒回應時不要把使用者趕回精靈
    return (local_models.is_installed(settings["model"], installed)
            and local_models.is_installed(local_models.embedding_tag(), installed))


@desktop_bp.route("/status", methods=["GET"])
def status():
    user = desktop_mode.local_user()
    settings = desktop_mode.load_settings()
    version = local_models.ollama_version()
    return _ok({
        "mode": "desktop",
        "license": desktop_license.status(),
        # 本機只綁 127.0.0.1；沿用網站版前端的 token 流程
        "token": UserManager.issue_token(user["user_id"]),
        "user": UserManager.public_user(user),
        "settings": settings,
        "ollama": {"reachable": version is not None, "version": version},
        "setup_complete": _setup_state(settings) if version is not None else bool(settings["model"]),
    })


@desktop_bp.route("/license/activate", methods=["POST"])
def activate():
    data = request.get_json(silent=True) or {}
    try:
        result = desktop_license.activate(
            str(data.get("username") or "").strip(), str(data.get("password") or "")
        )
    except desktop_license.DesktopLicenseError as exc:
        return _fail(exc)
    return _ok({"license": result})


@desktop_bp.route("/license/refresh", methods=["POST"])
def refresh():
    try:
        result = desktop_license.refresh()
    except desktop_license.DesktopLicenseError as exc:
        return _fail(exc)
    return _ok({"license": result})


@desktop_bp.route("/license/deactivate", methods=["POST"])
def deactivate():
    try:
        result = desktop_license.deactivate()
    except desktop_license.DesktopLicenseError as exc:
        return _fail(exc)
    return _ok({"license": result})


@desktop_bp.route("/hardware", methods=["GET"])
def hardware():
    return _ok(local_models.detect_hardware())


@desktop_bp.route("/models", methods=["GET"])
def models():
    manifest = local_models.get_manifest(force=request.args.get("refresh") == "1")
    hw = local_models.detect_hardware()
    try:
        installed = local_models.installed_models()
        ollama_ok = True
    except local_models.LocalModelError:
        installed, ollama_ok = [], False

    catalogue = []
    for m in manifest.get("models", []):
        catalogue.append({
            **m,
            "fits": local_models.model_fits(m, hw),
            "installed": local_models.is_installed(m["ollama_tag"], installed),
        })
    emb = local_models.embedding_tag(manifest)
    settings = desktop_mode.load_settings()
    return _ok({
        "models": catalogue,
        "embedding": {**(manifest.get("embedding") or {}), "ollama_tag": emb,
                      "installed": local_models.is_installed(emb, installed)},
        "installed": installed,
        "recommendation": local_models.recommend(manifest, hw),
        "hardware": hw,
        "selected": settings["model"],
        "models_dir": settings["models_dir"],
        "pulls": local_models.pull_progress(),
        "ollama_reachable": ollama_ok,
        "setup_complete": _setup_state(settings, installed) if ollama_ok else bool(settings["model"]),
    })


@desktop_bp.route("/models/pull", methods=["GET", "POST"])
def pull():
    if request.method == "GET":
        return _ok({"pulls": local_models.pull_progress()})
    data = request.get_json(silent=True) or {}
    try:
        return _ok(local_models.start_pull(str(data.get("tag") or "")))
    except local_models.LocalModelError as exc:
        return _fail(exc)


@desktop_bp.route("/models/select", methods=["POST"])
def select():
    data = request.get_json(silent=True) or {}
    try:
        settings = local_models.select_model(str(data.get("tag") or ""))
    except local_models.LocalModelError as exc:
        return _fail(exc)
    return _ok({"settings": settings,
                "user": UserManager.public_user(desktop_mode.local_user())})


@desktop_bp.route("/models/<path:tag>", methods=["DELETE"])
def delete(tag):
    try:
        local_models.delete_model(tag)
    except local_models.LocalModelError as exc:
        return _fail(exc)
    return _ok({"deleted": tag, "settings": desktop_mode.load_settings()})


@desktop_bp.route("/settings", methods=["PUT"])
def update_settings():
    data = request.get_json(silent=True) or {}
    try:
        result = local_models.set_models_dir(str(data.get("models_dir") or ""))
    except local_models.LocalModelError as exc:
        return _fail(exc)
    return _ok(result)
