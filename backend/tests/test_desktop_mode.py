"""
桌面版（APP_MODE=desktop）：本機使用者、授權守門、授權用戶端、模型管理。

授權伺服器用 FakeLicenseServer 模擬：以測試金鑰呼叫 license_service.sign_payload 簽發，
和網站實際簽發的格式完全相同。Ollama 以 monkeypatch 取代。
"""

import os
import sys
import tempfile
import time
from contextlib import contextmanager

import httpx
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

_tmpdir = tempfile.mkdtemp(prefix="fr_desktop_")
_db_path = os.path.join(_tmpdir, "desktop.db")
_SECRET = "desktop-mode-test-secret"

from app.services import license_service  # noqa: E402

PRIV, PUB = license_service.generate_keypair()
OTHER_PRIV, _ = license_service.generate_keypair()


@pytest.fixture(scope="module")
def app():
    saved = {k: os.environ.get(k) for k in (
        "DATABASE_URL", "SECRET_KEY", "APP_MODE", "DESKTOP_DATA_DIR",
        "DESKTOP_LICENSE_AUTO_REFRESH", "LICENSE_SERVER_URL")}
    os.environ.update(
        DATABASE_URL=f"sqlite:///{_db_path}",
        SECRET_KEY=_SECRET,
        APP_MODE="desktop",
        DESKTOP_DATA_DIR=os.path.join(_tmpdir, "data"),
        DESKTOP_LICENSE_AUTO_REFRESH="0",
        LICENSE_SERVER_URL="https://licence.test",
    )
    from app import create_app
    application = create_app()
    application.config["TESTING"] = True
    yield application
    for k, v in saved.items():
        if v is None:
            os.environ.pop(k, None)
        else:
            os.environ[k] = v


@pytest.fixture
def client(app):
    return app.test_client()


@pytest.fixture(autouse=True)
def _keys_and_clean_state(app, monkeypatch):
    monkeypatch.setenv("LICENSE_PUBLIC_KEY", PUB)
    monkeypatch.setenv("LICENSE_SIGNING_KEY", PRIV)
    from app.services import desktop_mode, local_models
    data = desktop_mode.data_dir()
    for name in ("license.json", "desktop_settings.json", "models_manifest.json"):
        try:
            os.remove(os.path.join(data, name))
        except FileNotFoundError:
            pass
    local_models._manifest_cache.update(at=0.0, data=None)
    local_models._pulls.clear()
    # 網站模型清單：一律連不上，使用內建預設清單
    monkeypatch.setattr(local_models.httpx, "get", _offline_get)
    yield


def _offline_get(url, **kwargs):
    raise httpx.ConnectError("offline", request=httpx.Request("GET", url))


class FakeLicenseServer:
    """模擬網站 /api/license/*。"""

    def __init__(self):
        self.calls = []
        self.reject = None          # 錯誤碼：refresh 被拒
        self.offline = False
        self.sign_key = PRIV
        self.override_device = None
        self.ttl = 7 * 86400

    def _token(self, device_id, now=None):
        now = int(now or time.time())
        os.environ["LICENSE_SIGNING_KEY"] = self.sign_key
        try:
            return license_service.sign_payload({
                "sub": "u-1", "username": "alice", "device_id": self.override_device or device_id,
                "plan": "desktop", "sub_status": "active", "sub_period_end": None,
                "iat": now, "exp": now + self.ttl,
            })
        finally:
            os.environ["LICENSE_SIGNING_KEY"] = PRIV

    def post(self, url, json=None, timeout=None):
        path = url.rsplit("/api/license/", 1)[1]
        self.calls.append((path, json))
        req = httpx.Request("POST", url)
        if self.offline:
            raise httpx.ConnectError("offline", request=req)
        if path == "activate":
            if json["password"] != "correct-horse":
                return httpx.Response(401, json={"success": False, "code": "INVALID_CREDENTIALS",
                                                 "error": "帳號或密碼錯誤。"}, request=req)
            return httpx.Response(200, json={"success": True, "data": {
                "token": self._token(json["device_id"])}}, request=req)
        payload = license_service.verify_token(json["token"], verify_exp=False,
                                               public_key=_pub_key())
        if path == "refresh":
            if self.reject:
                return httpx.Response(403, json={"success": False, "code": self.reject,
                                                 "error": "rejected"}, request=req)
            return httpx.Response(200, json={"success": True, "data": {
                "token": self._token(payload["device_id"])}}, request=req)
        if path == "deactivate":
            return httpx.Response(200, json={"success": True, "data": {}}, request=req)
        raise AssertionError(path)


def _pub_key():
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    return Ed25519PublicKey.from_public_bytes(license_service._decode_key_material(PUB))


@pytest.fixture
def server(monkeypatch):
    from app.services import desktop_license
    fake = FakeLicenseServer()
    monkeypatch.setattr(desktop_license.httpx, "post", fake.post)
    return fake


def _activate(client, password="correct-horse"):
    return client.post("/api/desktop/license/activate",
                       json={"username": "alice", "password": password})


# ---------------------------------------------------------------------------
# 本機使用者與守門
# ---------------------------------------------------------------------------

def test_status_unactivated_gives_local_session(client):
    data = client.get("/api/desktop/status").get_json()["data"]
    assert data["mode"] == "desktop"
    assert data["license"]["state"] == "unactivated"
    assert data["token"]
    user = data["user"]
    assert user["username"] == "local" and user["desktop"] is True
    assert user["is_admin"] is False and user["llm_configured"] is False
    assert data["setup_complete"] is False


def test_current_user_needs_no_bearer_token(client):
    resp = client.get("/api/auth/me")
    assert resp.status_code == 200
    assert resp.get_json()["data"]["user"]["username"] == "local"


@pytest.mark.parametrize("method,path", [
    ("POST", "/api/auth/register"),
    ("POST", "/api/auth/login"),
    ("PUT", "/api/auth/llm-config"),
    ("GET", "/api/auth/platform-models"),
    ("GET", "/api/admin/users"),
    ("POST", "/api/subscription/checkout"),
    ("POST", "/api/license/activate"),
])
def test_website_features_are_unavailable(client, method, path):
    resp = client.open(path, method=method, json={})
    assert resp.status_code == 404
    assert resp.get_json()["code"] == "DESKTOP_UNAVAILABLE"


def test_writes_need_licence_but_reads_still_work(client):
    resp = client.post("/api/graph/ontology/generate", data={})
    assert resp.status_code == 403
    body = resp.get_json()
    assert body["code"] == "LICENSE_REQUIRED" and body["license"]["state"] == "unactivated"
    assert client.get("/api/graph/project/list").status_code == 200


def test_web_simulation_always_enabled_on_desktop(app):
    from app.services.site_mode import web_simulation_enabled
    assert web_simulation_enabled() is True


# ---------------------------------------------------------------------------
# 授權
# ---------------------------------------------------------------------------

def test_activate_unlocks_writes(client, server):
    resp = _activate(client)
    assert resp.status_code == 200, resp.get_json()
    lic = resp.get_json()["data"]["license"]
    assert lic["state"] == "active" and lic["username"] == "alice" and lic["plan"] == "desktop"
    call = server.calls[0][1]
    assert call["device_id"].startswith("fr-") and call["device_name"]

    resp = client.post("/api/graph/ontology/generate", data={})
    assert resp.get_json().get("code") != "LICENSE_REQUIRED"


def test_wrong_password_reports_server_error(client, server):
    resp = _activate(client, password="nope")
    assert resp.status_code == 401
    assert resp.get_json()["code"] == "INVALID_CREDENTIALS"
    assert client.get("/api/desktop/status").get_json()["data"]["license"]["state"] == "unactivated"


def test_token_signed_by_another_key_is_refused(client, server):
    server.sign_key = OTHER_PRIV
    resp = _activate(client)
    assert resp.status_code == 502 and resp.get_json()["code"] == "INVALID_TOKEN"
    assert client.get("/api/desktop/status").get_json()["data"]["license"]["state"] == "unactivated"


def test_token_for_another_device_is_refused(client, server):
    server.override_device = "fr-someone-else"
    resp = _activate(client)
    assert resp.get_json()["code"] == "INVALID_TOKEN"


def test_offline_expiry_and_recovery(client, server):
    from app.services import desktop_license
    _activate(client)
    exp = time.time() + server.ttl
    assert desktop_license.status(now=exp - 60)["state"] == "active"
    assert desktop_license.status(now=exp + 1)["state"] == "expired"

    server.offline = True
    with pytest.raises(desktop_license.DesktopLicenseError) as err:
        desktop_license.refresh()
    assert err.value.code == "NETWORK"
    st = desktop_license.status()
    assert st["state"] == "active" and st["last_error"]["code"] == "NETWORK"  # 離線不會丟掉 token

    server.offline = False
    assert desktop_license.refresh()["state"] == "active"
    assert desktop_license.status()["last_error"] is None


@pytest.mark.parametrize("code", ["SUBSCRIPTION_INACTIVE", "DEVICE_REVOKED"])
def test_server_rejection_locks_immediately(client, server, code):
    from app.services import desktop_license
    _activate(client)
    server.reject = code
    resp = client.post("/api/desktop/license/refresh")
    assert resp.status_code == 403
    st = desktop_license.status()
    assert st["state"] == "revoked" and st["reason"] == code
    assert client.post("/api/graph/ontology/generate", data={}).get_json()["code"] == "LICENSE_REQUIRED"

    server.reject = None
    assert _activate(client).get_json()["data"]["license"]["state"] == "active"


def test_clock_rollback_is_detected(client, server):
    from app.services import desktop_license
    _activate(client)
    assert desktop_license.status(now=time.time() - 3 * 86400)["state"] == "clock_error"


def test_refresh_if_due_every_24_hours(client, server):
    from app.services import desktop_license
    _activate(client)
    server.calls.clear()
    assert desktop_license.refresh_if_due(now=time.time() + 3600) is False
    assert server.calls == []
    assert desktop_license.refresh_if_due(now=time.time() + 25 * 3600) is True
    assert [c[0] for c in server.calls] == ["refresh"]


def test_deactivate_releases_seat(client, server):
    _activate(client)
    resp = client.post("/api/desktop/license/deactivate")
    assert resp.status_code == 200
    assert resp.get_json()["data"]["license"]["state"] == "unactivated"
    assert server.calls[-1][0] == "deactivate"


def test_missing_public_key_is_misconfigured(client, monkeypatch):
    monkeypatch.delenv("LICENSE_PUBLIC_KEY")
    st = client.get("/api/desktop/status").get_json()["data"]["license"]
    assert st["state"] == "misconfigured"


# ---------------------------------------------------------------------------
# 模型管理
# ---------------------------------------------------------------------------

def _hw(vram, ram=32):
    return {"max_vram_gb": vram, "ram_gb": ram}


@pytest.mark.parametrize("vram,ram,tag,fits", [
    (6, 32, "qwen3:14b", False),     # 開發機 GTX 1660：沒有方案符合，建議標準方案（較慢）
    (12, 32, "qwen3:14b", True),
    (16, 32, "qwen3:14b", True),     # MoE 符合需求但放不進顯示卡，保守建議標準方案
    (24, 64, "qwen3.8:27b", True),   # 23 GB 的 MoE 在 24 GB 卡上沒有 context 空間
    (48, 64, "qwen3.6:35b", True),
])
def test_recommendation(vram, ram, tag, fits):
    from app.services import local_models
    rec = local_models.recommend(license_service.default_models_manifest(), _hw(vram, ram))
    assert (rec["ollama_tag"], rec["fits"]) == (tag, fits)


def _fake_installed(monkeypatch, names):
    from app.services import local_models
    monkeypatch.setattr(local_models, "installed_models",
                        lambda: [{"name": n, "size_gb": 1.0, "modified_at": None} for n in names])


def test_select_model_configures_local_llm(client, monkeypatch):
    from app.models.user import UserManager
    from app.services import desktop_mode
    _fake_installed(monkeypatch, ["qwen3:14b", "qwen3-embedding:0.6b"])

    resp = client.post("/api/desktop/models/select", json={"tag": "qwen3:14b"})
    assert resp.status_code == 200, resp.get_json()
    assert resp.get_json()["data"]["user"]["llm_configured"] is True

    user = desktop_mode.local_user()
    assert UserManager.get_llm_config(user["user_id"]) == {
        "provider": "local", "model": "qwen3:14b",
        "base_url": "http://127.0.0.1:11434/v1", "api_key": "local",
    }


@pytest.mark.parametrize("installed,tag,code", [
    (["qwen3-embedding:0.6b"], "qwen3:14b", "MODEL_NOT_INSTALLED"),
    (["qwen3:14b"], "qwen3:14b", "EMBEDDING_NOT_INSTALLED"),
    (["llama9:400b"], "llama9:400b", "MODEL_NOT_ALLOWED"),
    (["qwen3-embedding:0.6b"], "qwen3-embedding:0.6b", "MODEL_NOT_ALLOWED"),
])
def test_select_model_rejections(client, monkeypatch, installed, tag, code):
    _fake_installed(monkeypatch, installed)
    resp = client.post("/api/desktop/models/select", json={"tag": tag})
    assert resp.status_code == 400 and resp.get_json()["code"] == code


def test_pull_streams_progress(client, monkeypatch):
    from app.services import local_models
    events = [
        '{"status":"pulling manifest"}',
        '{"status":"pulling abc","total":1000,"completed":250}',
        '{"status":"pulling abc","total":1000,"completed":1000}',
        '{"status":"success"}',
    ]

    class _Resp:
        status_code = 200

        def iter_lines(self):
            return iter(events)

        def read(self):
            return b""

    @contextmanager
    def fake_stream(method, url, json=None, timeout=None):
        assert url == "http://127.0.0.1:11434/api/pull" and json == {"model": "qwen3:14b", "stream": True}
        yield _Resp()

    monkeypatch.setattr(local_models.httpx, "stream", fake_stream)
    resp = client.post("/api/desktop/models/pull", json={"tag": "qwen3:14b"})
    assert resp.status_code == 200
    for _ in range(100):
        pulls = client.get("/api/desktop/models/pull").get_json()["data"]["pulls"]
        if pulls and pulls[0]["state"] != "running":
            break
        time.sleep(0.02)
    assert pulls[0]["state"] == "done" and pulls[0]["completed"] == 1000

    bad = client.post("/api/desktop/models/pull", json={"tag": "evil/model:latest"})
    assert bad.status_code == 400 and bad.get_json()["code"] == "MODEL_NOT_ALLOWED"


def test_models_listing_marks_fit_and_installed(client, monkeypatch):
    from app.services import local_models
    _fake_installed(monkeypatch, ["qwen3:14b"])
    monkeypatch.setattr(local_models, "detect_hardware",
                        lambda: {"gpus": [], "max_vram_gb": 12.0, "ram_gb": 32.0,
                                 "cpu_count": 8, "disks": []})
    data = client.get("/api/desktop/models").get_json()["data"]
    by_tag = {m["ollama_tag"]: m for m in data["models"]}
    assert by_tag["qwen3:14b"]["installed"] and by_tag["qwen3:14b"]["fits"]
    assert not by_tag["qwen3.8:27b"]["fits"]
    assert data["embedding"]["installed"] is False
    assert data["recommendation"]["ollama_tag"] == "qwen3:14b"


def test_models_dir_validation(client, tmp_path):
    ok = client.put("/api/desktop/settings", json={"models_dir": str(tmp_path / "models")})
    assert ok.status_code == 200, ok.get_json()
    data = ok.get_json()["data"]
    assert data["restart_required"] is True and data["models_dir"].endswith("models")
    bad = client.put("/api/desktop/settings", json={"models_dir": "relative/dir"})
    assert bad.status_code == 400 and bad.get_json()["code"] == "INVALID_PATH"


def test_server_mode_has_no_desktop_api(monkeypatch):
    """APP_MODE 不是 desktop 時（網站），/api/desktop 不存在、行為不變。"""
    from app.services import desktop_mode
    monkeypatch.setenv("APP_MODE", "server")
    assert desktop_mode.is_desktop() is False
