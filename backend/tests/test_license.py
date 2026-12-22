"""
桌面版授權伺服器測試：
  services/license_service.py   簽章、驗證、exp 上限、訂閱判斷
  POST /api/license/activate | refresh | deactivate
  GET  /api/license/models | public-key | download
  /api/admin/license/*          裝置撤銷、裝置上限、模型清單
  WEB_SIMULATION_ENABLED        網站模擬端點的開關
  alembic 008                   desktop 方案與舊方案停售

Run from backend/ directory:
    pytest tests/test_license.py -v
"""

import base64
import calendar
import json
import os
import subprocess
import sys
import tempfile
from datetime import datetime, timedelta

import pytest

_db_fd, _db_path = tempfile.mkstemp(suffix=".db", prefix="futuresreport_license_")
os.close(_db_fd)

_SECRET = "test-secret-key-for-license"


def _fresh_key():
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    raw = Ed25519PrivateKey.generate().private_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PrivateFormat.Raw,
        encryption_algorithm=serialization.NoEncryption(),
    )
    return base64.b64encode(raw).decode("ascii")


_SIGNING_KEY = _fresh_key()

os.environ["DATABASE_URL"] = f"sqlite:///{_db_path}"
os.environ["SECRET_KEY"] = _SECRET
os.environ["FLASK_DEBUG"] = "False"

PASSWORD = "licensepass123"


@pytest.fixture(scope="module")
def app():
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    os.environ["DATABASE_URL"] = f"sqlite:///{_db_path}"
    os.environ["SECRET_KEY"] = _SECRET
    from app import create_app
    application = create_app()
    application.config["TESTING"] = True
    yield application
    try:
        os.unlink(_db_path)
    except OSError:
        pass


@pytest.fixture(autouse=True)
def _signing_key(monkeypatch):
    monkeypatch.setenv("LICENSE_SIGNING_KEY", _SIGNING_KEY)
    monkeypatch.delenv("WEB_SIMULATION_ENABLED", raising=False)


@pytest.fixture(scope="module")
def client(app):
    return app.test_client()


def _h(token):
    return {"Authorization": f"Bearer {token}"}


def _register(client, username):
    resp = client.post("/api/auth/register", json={"username": username, "password": PASSWORD})
    assert resp.status_code == 201, resp.get_json()
    data = resp.get_json()["data"]
    return {"token": data["token"], "user_id": data["user"]["user_id"], "username": username}


@pytest.fixture(scope="module")
def admin(client):
    # 這個測試檔的資料庫裡第一個註冊的帳號會成為管理員
    return _register(client, "license_admin")


_counter = {"n": 0}


@pytest.fixture
def make_user(client, admin):
    def _make(tier_code="desktop", status="active", period_end=None, prefix="lic"):
        _counter["n"] += 1
        user = _register(client, f"{prefix}_{_counter['n']}")
        if tier_code:
            _set_sub(user["user_id"], tier_code, status, period_end)
        return user
    return _make


def _set_sub(user_id, tier_code, status="active", period_end=None):
    from sqlalchemy import select
    from app.db.database import get_db
    from app.db.models import UserSubscription
    with get_db() as db:
        row = db.execute(
            select(UserSubscription).where(UserSubscription.user_id == user_id)
        ).scalar_one_or_none()
        now = datetime.utcnow()
        if row is None:
            row = UserSubscription(user_id=user_id, tier_code=tier_code, created_at=now)
            db.add(row)
        row.tier_code = tier_code
        row.status = status
        row.current_period_end = period_end
        row.updated_at = now


def _activate(client, user, device_id="dev-1", device_name="Office PC"):
    return client.post("/api/license/activate", json={
        "username": user["username"], "password": PASSWORD,
        "device_id": device_id, "device_name": device_name,
    })


def _unix(dt):
    return calendar.timegm(dt.utctimetuple())


def _b64url_decode(text):
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _b64url_encode(raw):
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


# ---------------------------------------------------------------------------
# 簽章與驗證
# ---------------------------------------------------------------------------

def test_token_format_and_payload_fields(app, client, make_user):
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

    user = make_user()
    resp = _activate(client, user)
    assert resp.status_code == 200, resp.get_json()
    data = resp.get_json()["data"]
    token = data["token"]
    assert data["user"]["username"] == user["username"]
    assert "password_hash" not in data["user"]

    version, body, sig = token.split(".")
    assert version == "v1"
    assert "=" not in body and "=" not in sig
    payload = json.loads(_b64url_decode(body))
    assert set(payload) == {
        "sub", "username", "device_id", "plan", "sub_status",
        "sub_period_end", "iat", "exp",
    }
    assert payload["sub"] == user["user_id"]
    assert payload["username"] == user["username"]
    assert payload["device_id"] == "dev-1"
    assert payload["plan"] == "desktop"
    assert payload["sub_status"] == "active"
    assert payload["sub_period_end"] is None
    assert payload["exp"] - payload["iat"] == 7 * 24 * 3600

    # 桌面端只拿公鑰驗：簽章對象是 "v1.<payload>" 字串
    pub_resp = client.get("/api/license/public-key").get_json()["data"]
    assert pub_resp["algorithm"] == "Ed25519"
    pub = Ed25519PublicKey.from_public_bytes(base64.b64decode(pub_resp["public_key"]))
    pub.verify(_b64url_decode(sig), f"{version}.{body}".encode("ascii"))


def test_sign_verify_roundtrip(app):
    from app.services import license_service as lic
    payload = {"sub": "u", "username": "n", "device_id": "d", "plan": "desktop",
               "sub_status": "active", "sub_period_end": None,
               "iat": _unix(datetime.utcnow()), "exp": _unix(datetime.utcnow()) + 60}
    token = lic.sign_payload(payload)
    assert lic.verify_token(token) == payload


def test_tampered_tokens_are_rejected(app):
    from app.services import license_service as lic
    now = _unix(datetime.utcnow())
    payload = {"sub": "u1", "username": "n", "device_id": "d", "plan": "desktop",
               "sub_status": "active", "sub_period_end": None, "iat": now, "exp": now + 600}
    token = lic.sign_payload(payload)
    version, body, sig = token.split(".")

    forged = dict(payload, sub="someone_else", exp=now + 10 ** 8)
    forged_body = _b64url_encode(json.dumps(forged).encode())
    bad_sig = _b64url_encode(bytes(64))
    flipped = bytearray(_b64url_decode(sig))
    flipped[0] ^= 0x01

    candidates = [
        f"{version}.{forged_body}.{sig}",                 # 改 payload
        f"{version}.{body}.{bad_sig}",                    # 改簽章
        f"{version}.{body}.{_b64url_encode(bytes(flipped))}",
        f"v2.{body}.{sig}",                               # 改版本
        f"{body}.{sig}",                                  # 少一段
        "",
        "v1..",
    ]
    for bad in candidates:
        with pytest.raises(lic.LicenseError) as exc_info:
            lic.verify_token(bad)
        assert exc_info.value.code == "INVALID_TOKEN", bad

    # 用另一把私鑰簽的 token 也不行
    os.environ["LICENSE_SIGNING_KEY"] = _fresh_key()
    other = lic.sign_payload(payload)
    os.environ["LICENSE_SIGNING_KEY"] = _SIGNING_KEY
    with pytest.raises(lic.LicenseError) as exc_info:
        lic.verify_token(other)
    assert exc_info.value.code == "INVALID_TOKEN"


def test_tampered_token_rejected_by_refresh_endpoint(client, make_user):
    user = make_user()
    token = _activate(client, user, "tamper-dev").get_json()["data"]["token"]
    version, body, sig = token.split(".")
    payload = json.loads(_b64url_decode(body))
    payload["plan"] = "pro"
    forged = f"{version}.{_b64url_encode(json.dumps(payload).encode())}.{sig}"
    resp = client.post("/api/license/refresh", json={"token": forged})
    assert resp.status_code == 401
    assert resp.get_json()["code"] == "INVALID_TOKEN"


def test_verify_rejects_expired_unless_allowed(app):
    from app.services import license_service as lic
    past = _unix(datetime.utcnow() - timedelta(days=10))
    token = lic.sign_payload({"sub": "u", "username": "n", "device_id": "d", "plan": "desktop",
                              "sub_status": "active", "sub_period_end": None,
                              "iat": past, "exp": past + 60})
    with pytest.raises(lic.LicenseError) as exc_info:
        lic.verify_token(token)
    assert exc_info.value.code == "TOKEN_EXPIRED"
    assert lic.verify_token(token, verify_exp=False)["sub"] == "u"


def test_missing_signing_key_returns_503(client, make_user, monkeypatch):
    monkeypatch.delenv("LICENSE_SIGNING_KEY")
    user = make_user()
    resp = _activate(client, user, "nokey-dev")
    assert resp.status_code == 503
    assert resp.get_json()["code"] == "LICENSE_SIGNING_UNAVAILABLE"
    assert client.get("/api/license/public-key").status_code == 503
    # 沒有簽發成功就不能佔用裝置名額
    monkeypatch.setenv("LICENSE_SIGNING_KEY", _SIGNING_KEY)
    resp = client.get("/api/license/me", headers=_h(user["token"]))
    assert resp.get_json()["data"]["devices"] == []


# ---------------------------------------------------------------------------
# exp 不超過訂閱到期日
# ---------------------------------------------------------------------------

def test_exp_capped_at_subscription_period_end(client, make_user):
    period_end = (datetime.utcnow() + timedelta(days=3)).replace(microsecond=0)
    user = make_user(period_end=period_end)
    data = _activate(client, user, "cap-dev").get_json()["data"]
    payload = json.loads(_b64url_decode(data["token"].split(".")[1]))
    assert payload["exp"] == _unix(period_end)
    assert payload["sub_period_end"] == period_end.isoformat() + "Z"
    assert data["license"]["exp"] == payload["exp"]


def test_exp_is_seven_days_when_period_end_is_far(client, make_user):
    user = make_user(period_end=datetime.utcnow() + timedelta(days=30))
    payload = json.loads(_b64url_decode(
        _activate(client, user, "far-dev").get_json()["data"]["token"].split(".")[1]
    ))
    assert payload["exp"] - payload["iat"] == 7 * 24 * 3600


# ---------------------------------------------------------------------------
# 帳密、訂閱與錯誤碼
# ---------------------------------------------------------------------------

def test_activate_wrong_password(client, make_user):
    user = make_user()
    resp = client.post("/api/license/activate", json={
        "username": user["username"], "password": "wrong-password",
        "device_id": "x", "device_name": "x",
    })
    assert resp.status_code == 401
    assert resp.get_json()["code"] == "INVALID_CREDENTIALS"


def test_activate_requires_device_id(client, make_user):
    user = make_user()
    resp = _activate(client, user, device_id="")
    assert resp.status_code == 400
    assert resp.get_json()["code"] == "INVALID_REQUEST"


def test_activate_without_subscription(client, make_user):
    user = make_user(tier_code=None)
    resp = _activate(client, user)
    assert resp.status_code == 403
    assert resp.get_json()["code"] == "SUBSCRIPTION_INACTIVE"


@pytest.mark.parametrize("status", ["canceled", "past_due", "unpaid", "incomplete"])
def test_activate_with_inactive_desktop_status(client, make_user, status):
    user = make_user(status=status)
    resp = _activate(client, user)
    assert resp.status_code == 403
    assert resp.get_json()["code"] == "SUBSCRIPTION_INACTIVE"


def test_trialing_desktop_can_activate(client, make_user):
    user = make_user(status="trialing")
    assert _activate(client, user).status_code == 200


@pytest.mark.parametrize("tier", ["lite", "premium", "pro"])
def test_legacy_plan_within_period_can_activate(client, make_user, tier):
    period_end = (datetime.utcnow() + timedelta(days=12)).replace(microsecond=0)
    user = make_user(tier_code=tier, period_end=period_end)
    resp = _activate(client, user)
    assert resp.status_code == 200, resp.get_json()
    payload = json.loads(_b64url_decode(resp.get_json()["data"]["token"].split(".")[1]))
    assert payload["plan"] == tier
    assert payload["exp"] <= _unix(period_end)


def test_legacy_plan_after_period_end_is_rejected(client, make_user):
    user = make_user(tier_code="lite", period_end=datetime.utcnow() - timedelta(hours=1))
    resp = _activate(client, user)
    assert resp.status_code == 403
    assert resp.get_json()["code"] == "SUBSCRIPTION_INACTIVE"


def test_legacy_plan_without_period_end_is_rejected(client, make_user):
    user = make_user(tier_code="premium", period_end=None)
    resp = _activate(client, user)
    assert resp.status_code == 403
    assert resp.get_json()["code"] == "SUBSCRIPTION_INACTIVE"


def test_canceled_legacy_plan_within_period_is_rejected(client, make_user):
    # 例如後台退款：狀態已取消，但 current_period_end 還在未來
    user = make_user(tier_code="lite", status="canceled",
                     period_end=datetime.utcnow() + timedelta(days=10))
    resp = _activate(client, user)
    assert resp.status_code == 403
    assert resp.get_json()["code"] == "SUBSCRIPTION_INACTIVE"


def test_disabled_account_cannot_activate(client, admin, make_user):
    user = make_user()
    client.put(f"/api/admin/users/{user['user_id']}/active",
               json={"is_active": False}, headers=_h(admin["token"]))
    resp = _activate(client, user)
    assert resp.status_code == 401
    assert resp.get_json()["code"] == "INVALID_CREDENTIALS"


# ---------------------------------------------------------------------------
# 裝置上限
# ---------------------------------------------------------------------------

def test_device_limit_default_two(client, make_user):
    user = make_user()
    assert _activate(client, user, "a", "PC A").status_code == 200
    assert _activate(client, user, "b", "PC B").status_code == 200
    resp = _activate(client, user, "c", "PC C")
    assert resp.status_code == 403
    body = resp.get_json()
    assert body["code"] == "DEVICE_LIMIT_REACHED"
    assert body["max_devices"] == 2
    assert {d["device_name"] for d in body["devices"]} == {"PC A", "PC B"}
    assert "device_id" not in body["devices"][0]

    # 已啟用的同一台裝置重複啟用不佔名額
    again = _activate(client, user, "a", "PC A renamed")
    assert again.status_code == 200
    assert again.get_json()["data"]["license"]["devices_used"] == 2
    assert again.get_json()["data"]["device"]["device_name"] == "PC A renamed"


def test_deactivate_frees_a_slot(client, make_user):
    user = make_user()
    token_a = _activate(client, user, "a").get_json()["data"]["token"]
    _activate(client, user, "b")
    assert _activate(client, user, "c").status_code == 403

    resp = client.post("/api/license/deactivate", json={"token": token_a})
    assert resp.status_code == 200
    assert resp.get_json()["data"]["device"]["is_revoked"] is True
    # 重複停用視為成功
    assert client.post("/api/license/deactivate", json={"token": token_a}).status_code == 200
    assert _activate(client, user, "c").status_code == 200


def test_admin_can_change_device_limits(client, admin, make_user):
    user = make_user()
    for dev in ("a", "b"):
        _activate(client, user, dev)
    assert _activate(client, user, "c").status_code == 403

    # 個別用戶覆寫
    resp = client.put(f"/api/admin/license/users/{user['user_id']}/max-devices",
                      json={"max_devices": 3}, headers=_h(admin["token"]))
    assert resp.status_code == 200
    assert _activate(client, user, "c").status_code == 200
    assert _activate(client, user, "d").status_code == 403

    # 清除覆寫後回到全站預設；全站預設可由後台調整
    client.put(f"/api/admin/license/users/{user['user_id']}/max-devices",
               json={"max_devices": None}, headers=_h(admin["token"]))
    resp = client.put("/api/admin/license/settings", json={"max_devices": 5},
                      headers=_h(admin["token"]))
    assert resp.status_code == 200
    assert resp.get_json()["data"]["max_devices"] == 5
    assert _activate(client, user, "d").status_code == 200
    client.put("/api/admin/license/settings", json={"max_devices": 2},
               headers=_h(admin["token"]))

    bad = client.put("/api/admin/license/settings", json={"max_devices": 0},
                     headers=_h(admin["token"]))
    assert bad.status_code == 400


def test_admin_license_endpoints_require_admin(client, make_user):
    user = make_user()
    assert client.get("/api/admin/license/devices", headers=_h(user["token"])).status_code == 401
    assert client.put("/api/admin/license/settings", json={"max_devices": 9},
                      headers=_h(user["token"])).status_code == 401


# ---------------------------------------------------------------------------
# refresh
# ---------------------------------------------------------------------------

def test_refresh_issues_new_token(client, make_user):
    user = make_user()
    token = _activate(client, user, "r1").get_json()["data"]["token"]
    resp = client.post("/api/license/refresh", json={"token": token})
    assert resp.status_code == 200, resp.get_json()
    data = resp.get_json()["data"]
    assert data["token"].startswith("v1.")
    assert data["user"]["user_id"] == user["user_id"]
    assert data["device"]["last_refresh_at"] is not None


def test_refresh_accepts_expired_token(app, client, make_user, monkeypatch):
    from app.services import license_service as lic
    user = make_user()
    real_now = datetime.utcnow()
    # 在 10 天前啟用 → token 已過期
    monkeypatch.setattr(lic, "_utcnow", lambda: real_now - timedelta(days=10))
    old_token = _activate(client, user, "offline-dev").get_json()["data"]["token"]
    monkeypatch.setattr(lic, "_utcnow", lambda: real_now)
    with pytest.raises(lic.LicenseError):
        lic.verify_token(old_token)

    resp = client.post("/api/license/refresh", json={"token": old_token})
    assert resp.status_code == 200, resp.get_json()
    new_payload = lic.verify_token(resp.get_json()["data"]["token"])
    assert new_payload["exp"] > _unix(real_now)


def test_refresh_rejected_after_admin_revoke(client, admin, make_user):
    user = make_user()
    data = _activate(client, user, "revoke-me", "Laptop").get_json()["data"]
    token, activation_id = data["token"], data["device"]["id"]

    listing = client.get("/api/admin/license/devices?q=" + user["username"],
                         headers=_h(admin["token"])).get_json()["data"]["devices"]
    assert [d["id"] for d in listing] == [activation_id]
    assert listing[0]["username"] == user["username"]

    resp = client.post(f"/api/admin/license/devices/{activation_id}/revoke",
                       headers=_h(admin["token"]))
    assert resp.status_code == 200
    assert resp.get_json()["data"]["device"]["revoked_by"] == "admin"

    resp = client.post("/api/license/refresh", json={"token": token})
    assert resp.status_code == 403
    assert resp.get_json()["code"] == "DEVICE_REVOKED"


def test_reactivated_device_rejects_pre_revoke_token(app, client, make_user, monkeypatch):
    from app.services import license_service as lic
    user = make_user()
    real_now = datetime.utcnow()
    monkeypatch.setattr(lic, "_utcnow", lambda: real_now - timedelta(hours=1))
    old_token = _activate(client, user, "same-dev").get_json()["data"]["token"]
    client.post("/api/license/deactivate", json={"token": old_token})
    monkeypatch.setattr(lic, "_utcnow", lambda: real_now)

    new_token = _activate(client, user, "same-dev").get_json()["data"]["token"]
    assert client.post("/api/license/refresh", json={"token": new_token}).status_code == 200
    resp = client.post("/api/license/refresh", json={"token": old_token})
    assert resp.status_code == 403
    assert resp.get_json()["code"] == "DEVICE_REVOKED"


def test_refresh_after_subscription_canceled_returns_403(client, make_user):
    user = make_user()
    token = _activate(client, user, "cancel-dev").get_json()["data"]["token"]
    _set_sub(user["user_id"], "desktop", status="canceled")
    resp = client.post("/api/license/refresh", json={"token": token})
    assert resp.status_code == 403
    assert resp.get_json()["code"] == "SUBSCRIPTION_INACTIVE"


def test_refresh_after_legacy_period_ends_returns_403(client, make_user):
    user = make_user(tier_code="pro", period_end=datetime.utcnow() + timedelta(days=2))
    token = _activate(client, user, "legacy-dev").get_json()["data"]["token"]
    _set_sub(user["user_id"], "pro", period_end=datetime.utcnow() - timedelta(minutes=1))
    resp = client.post("/api/license/refresh", json={"token": token})
    assert resp.status_code == 403
    assert resp.get_json()["code"] == "SUBSCRIPTION_INACTIVE"


def test_refresh_after_subscription_removed_returns_403(client, admin, make_user):
    user = make_user()
    token = _activate(client, user, "removed-dev").get_json()["data"]["token"]
    client.put(f"/api/admin/users/{user['user_id']}/subscription",
               json={"tier_code": None}, headers=_h(admin["token"]))
    resp = client.post("/api/license/refresh", json={"token": token})
    assert resp.status_code == 403
    assert resp.get_json()["code"] == "SUBSCRIPTION_INACTIVE"


def test_admin_grant_clears_stale_period_end(client, admin, make_user):
    user = make_user(tier_code="desktop", status="canceled",
                     period_end=datetime.utcnow() - timedelta(days=40))
    assert _activate(client, user).status_code == 403
    client.put(f"/api/admin/users/{user['user_id']}/subscription",
               json={"tier_code": "desktop"}, headers=_h(admin["token"]))
    assert _activate(client, user).status_code == 200


def test_refresh_of_unknown_device(client, app):
    from app.services import license_service as lic
    now = _unix(datetime.utcnow())
    token = lic.sign_payload({"sub": "user_nobody", "username": "x", "device_id": "ghost",
                              "plan": "desktop", "sub_status": "active",
                              "sub_period_end": None, "iat": now, "exp": now + 60})
    resp = client.post("/api/license/refresh", json={"token": token})
    assert resp.status_code == 403
    assert resp.get_json()["code"] == "DEVICE_NOT_ACTIVATED"


def test_refresh_requires_token(client):
    resp = client.post("/api/license/refresh", json={})
    assert resp.status_code == 400
    assert resp.get_json()["code"] == "INVALID_REQUEST"


# ---------------------------------------------------------------------------
# 網站用戶自己的裝置
# ---------------------------------------------------------------------------

def test_user_can_list_and_deactivate_own_devices(client, make_user):
    user = make_user()
    other = make_user()
    data = _activate(client, user, "mine", "My PC").get_json()["data"]
    other_dev = _activate(client, other, "theirs").get_json()["data"]["device"]["id"]

    me = client.get("/api/license/me", headers=_h(user["token"])).get_json()["data"]
    assert me["status"]["active"] is True
    assert me["status"]["devices_used"] == 1
    assert me["status"]["max_devices"] == 2
    assert [d["device_name"] for d in me["devices"]] == ["My PC"]

    # 不能停用別人的裝置
    resp = client.post(f"/api/license/me/devices/{other_dev}/deactivate",
                       headers=_h(user["token"]))
    assert resp.status_code == 404

    resp = client.post(f"/api/license/me/devices/{data['device']['id']}/deactivate",
                       headers=_h(user["token"]))
    assert resp.status_code == 200
    resp = client.post("/api/license/refresh", json={"token": data["token"]})
    assert resp.get_json()["code"] == "DEVICE_REVOKED"


# ---------------------------------------------------------------------------
# 模型清單 manifest 與下載資訊
# ---------------------------------------------------------------------------

def test_default_models_manifest(client):
    data = client.get("/api/license/models").get_json()["data"]
    tags = {m["id"]: m for m in data["models"]}
    assert tags["standard"]["ollama_tag"] == "qwen3:14b"
    assert tags["standard"]["size_gb"] == 9.3
    assert tags["standard"]["requirements"] == [{"min_vram_gb": 12}]
    assert tags["high_quality"]["ollama_tag"] == "qwen3.8:27b"
    assert tags["high_quality"]["requirements"] == [{"min_vram_gb": 24}]
    assert tags["moe_fast"]["ollama_tag"] == "qwen3.6:35b"
    assert tags["moe_fast"]["size_gb"] == 23
    assert {"min_vram_gb": 16, "min_ram_gb": 32} in tags["moe_fast"]["requirements"]
    advanced = {m["ollama_tag"] for m in data["models"] if m["advanced"]}
    assert advanced == {"qwen3:32b", "qwen3:30b"}
    assert data["embedding"]["ollama_tag"] == "qwen3-embedding:0.6b"


def test_admin_can_edit_and_reset_models_manifest(client, admin):
    h = _h(admin["token"])
    manifest = {
        "version": 2,
        "models": [{"id": "tiny", "ollama_tag": "qwen3:4b", "size_gb": 2.5,
                    "requirements": [{"min_vram_gb": 6}]}],
        "embedding": {"ollama_tag": "qwen3-embedding:0.6b"},
    }
    resp = client.put("/api/admin/license/models", json={"manifest": manifest}, headers=h)
    assert resp.status_code == 200
    public = client.get("/api/license/models").get_json()["data"]
    assert [m["ollama_tag"] for m in public["models"]] == ["qwen3:4b"]
    assert public["updated_at"]

    bad = client.put("/api/admin/license/models",
                     json={"manifest": {"models": [{"id": "x"}], "embedding": {}}}, headers=h)
    assert bad.status_code == 400

    client.put("/api/admin/license/models", json={"reset": True}, headers=h)
    public = client.get("/api/license/models").get_json()["data"]
    assert public["models"][0]["ollama_tag"] == "qwen3:14b"


def test_download_info_defaults_and_admin_update(client, admin):
    info = client.get("/api/license/download").get_json()["data"]
    assert info["source_url"] == "https://github.com/faustochou/FuturesReport"
    assert info["installer_url"] == ""

    h = _h(admin["token"])
    resp = client.put("/api/admin/license/download", json={
        "version": "1.0.0",
        "installer_url": "https://report.nexorasocial.net/downloads/FuturesReport-Setup-1.0.0.exe",
        "size_mb": "812.4",
        "source_url": "",
    }, headers=h)
    assert resp.status_code == 200
    info = client.get("/api/license/download").get_json()["data"]
    assert info["version"] == "1.0.0"
    assert info["size_mb"] == 812.4
    # AGPL：原始碼連結清空時回到預設，不能留空
    assert info["source_url"] == "https://github.com/faustochou/FuturesReport"

    bad = client.put("/api/admin/license/download",
                     json={"installer_url": "javascript:alert(1)"}, headers=h)
    assert bad.status_code == 400


def test_admin_license_settings_summary(client, admin):
    data = client.get("/api/admin/license/settings",
                      headers=_h(admin["token"])).get_json()["data"]
    assert data["signing_configured"] is True
    assert data["public_key"]
    assert data["max_devices"] == 2
    assert data["web_simulation_enabled"] is False


# ---------------------------------------------------------------------------
# WEB_SIMULATION_ENABLED
# ---------------------------------------------------------------------------

_BLOCKED = [
    ("post", "/api/graph/ontology/generate"),
    ("post", "/api/graph/build"),
    ("post", "/api/simulation/create"),
    ("post", "/api/simulation/prepare"),
    ("post", "/api/simulation/start"),
    ("post", "/api/simulation/interview"),
    ("post", "/api/report/generate"),
    ("post", "/api/report/chat"),
]


@pytest.mark.parametrize("method,path", _BLOCKED)
def test_web_simulation_disabled_by_default(client, admin, method, path):
    resp = getattr(client, method)(path, json={}, headers=_h(admin["token"]))
    assert resp.status_code == 403
    assert resp.get_json()["code"] == "WEB_SIMULATION_DISABLED"


def test_read_only_endpoints_still_work_when_disabled(client, admin):
    for path in ("/api/graph/project/list", "/api/simulation/history", "/api/report/list"):
        resp = client.get(path, headers=_h(admin["token"]))
        body = resp.get_json() or {}
        assert body.get("code") != "WEB_SIMULATION_DISABLED", path
    assert client.get("/api/settings/site-mode").get_json()["data"] == {
        "web_simulation_enabled": False
    }


def test_web_simulation_can_be_enabled(client, admin, monkeypatch):
    monkeypatch.setenv("WEB_SIMULATION_ENABLED", "true")
    resp = client.post("/api/graph/build", json={}, headers=_h(admin["token"]))
    assert (resp.get_json() or {}).get("code") != "WEB_SIMULATION_DISABLED"
    assert client.get("/api/settings/site-mode").get_json()["data"]["web_simulation_enabled"] is True


# ---------------------------------------------------------------------------
# 方案
# ---------------------------------------------------------------------------

def test_desktop_plan_is_seeded_and_only_one_open(client, admin):
    h = _h(admin["token"])
    client.put("/api/admin/subscription/tiers/desktop", json={
        "stripe_price_id": "price_desktop_test",
        "feature_flags": {"desktop_license": True, "price_amount": 12, "price_currency": "usd"},
    }, headers=h)
    tiers = {t["tier_code"]: t for t in client.get("/api/subscription/tiers").get_json()["data"]["tiers"]}
    assert tiers["desktop"]["is_available"] is True
    assert tiers["desktop"]["price"] == {"amount": 12.0, "currency": "USD", "interval": "month"}
    assert all(not tiers[c]["is_available"] for c in ("lite", "premium", "pro"))


# ---------------------------------------------------------------------------
# alembic 008（在獨立的 SQLite 上從頭跑一遍 migration）
# ---------------------------------------------------------------------------

def test_alembic_008_adds_desktop_plan_and_retires_legacy(tmp_path):
    backend_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    if os.path.exists(os.path.join(backend_dir, "..", ".env")):
        pytest.skip("專案根目錄有 .env（alembic env.py 會以它覆寫 DATABASE_URL）")
    db_file = tmp_path / "migrate.db"
    env = dict(os.environ, DATABASE_URL=f"sqlite:///{db_file.as_posix()}")
    result = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=backend_dir, env=env, capture_output=True, text=True, timeout=120,
    )
    assert result.returncode == 0, result.stderr

    import sqlite3
    conn = sqlite3.connect(db_file)
    try:
        rows = {
            code: (bool(avail), json.loads(flags or "{}"))
            for code, avail, flags in conn.execute(
                "SELECT tier_code, is_available, feature_flags FROM subscription_tiers"
            )
        }
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    finally:
        conn.close()
    assert {"desktop_licenses", "device_activations"} <= tables
    assert rows["desktop"][0] is True
    assert rows["desktop"][1]["desktop_license"] is True
    for code in ("lite", "premium", "pro"):
        assert rows[code][0] is False
    for _, flags in rows.values():
        assert "sim_runs_per_month" not in flags

    down = subprocess.run(
        [sys.executable, "-m", "alembic", "downgrade", "007"],
        cwd=backend_dir, env=env, capture_output=True, text=True, timeout=120,
    )
    assert down.returncode == 0, down.stderr


def test_blocked_endpoint_still_requires_login_first(client):
    resp = client.post("/api/graph/build", json={})
    assert resp.status_code == 401
    assert resp.get_json()["code"] == "AUTH_REQUIRED"


def test_public_user_reports_desktop_entitlement(client, make_user):
    active = make_user(tier_code="lite", period_end=datetime.utcnow() + timedelta(days=5))
    expired = make_user(tier_code="lite", period_end=datetime.utcnow() - timedelta(days=1))
    me = client.get("/api/auth/me", headers=_h(active["token"])).get_json()["data"]["user"]
    assert me["desktop_entitled"] is True
    assert me["subscription"]["current_period_end"].endswith("Z")
    me = client.get("/api/auth/me", headers=_h(expired["token"])).get_json()["data"]["user"]
    assert me["desktop_entitled"] is False
