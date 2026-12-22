"""
桌面版的本機模型管理：硬體偵測、依硬體推薦模型、透過本機 Ollama 下載／刪除模型。

模型清單（manifest）由網站 /api/license/models 提供，可隨時更新；連不上時用上次快取，
再不行就用程式內建的預設清單（license_service.default_models_manifest）。
只允許下載清單內的模型（含向量模型），避免任意拉取。
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import threading
import time
from typing import Any, Dict, List, Optional

import httpx

from . import desktop_mode
from .license_service import default_models_manifest
from ..utils.logger import get_logger

logger = get_logger("futuresreport.desktop.models")

MANIFEST_CACHE_FILE = "models_manifest.json"
MANIFEST_TTL = 6 * 3600
OLLAMA_TIMEOUT = 10.0

_pulls: Dict[str, Dict[str, Any]] = {}
_pulls_lock = threading.Lock()
_manifest_cache: Dict[str, Any] = {"at": 0.0, "data": None}


class LocalModelError(Exception):
    def __init__(self, code: str, message: str, status: int = 400):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


# ---------------------------------------------------------------------------
# 硬體偵測
# ---------------------------------------------------------------------------

def _run(cmd: List[str], timeout: float = 10.0) -> Optional[str]:
    kwargs: Dict[str, Any] = {}
    if sys.platform == "win32":
        kwargs["creationflags"] = 0x08000000  # CREATE_NO_WINDOW
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, **kwargs)
    except (OSError, subprocess.SubprocessError):
        return None
    return out.stdout if out.returncode == 0 else None


def detect_gpus() -> List[Dict[str, Any]]:
    """NVIDIA 顯示卡（nvidia-smi）。沒有 NVIDIA 卡或沒裝驅動時回傳空清單。"""
    exe = shutil.which("nvidia-smi") or (
        r"C:\Windows\System32\nvidia-smi.exe" if sys.platform == "win32" else None
    )
    if not exe:
        return []
    out = _run([exe, "--query-gpu=name,memory.total,memory.free",
                "--format=csv,noheader,nounits"])
    gpus = []
    for line in (out or "").splitlines():
        parts = [p.strip() for p in line.split(",")]
        if len(parts) != 3:
            continue
        try:
            gpus.append({
                "name": parts[0],
                "vram_gb": round(float(parts[1]) / 1024, 1),
                "vram_free_gb": round(float(parts[2]) / 1024, 1),
            })
        except ValueError:
            continue
    return gpus


def detect_disks() -> List[Dict[str, Any]]:
    import psutil

    disks = []
    for part in psutil.disk_partitions(all=False):
        if "cdrom" in (part.opts or "") or not part.fstype:
            continue
        try:
            usage = psutil.disk_usage(part.mountpoint)
        except (OSError, PermissionError):
            continue
        disks.append({
            "mountpoint": part.mountpoint,
            "fstype": part.fstype,
            "total_gb": round(usage.total / 1024 ** 3, 1),
            "free_gb": round(usage.free / 1024 ** 3, 1),
        })
    return disks


def detect_hardware() -> Dict[str, Any]:
    import psutil

    gpus = detect_gpus()
    return {
        "gpus": gpus,
        "max_vram_gb": max((g["vram_gb"] for g in gpus), default=0.0),
        "ram_gb": round(psutil.virtual_memory().total / 1024 ** 3, 1),
        "cpu_count": psutil.cpu_count(logical=True),
        "disks": detect_disks(),
    }


# ---------------------------------------------------------------------------
# 模型清單與推薦
# ---------------------------------------------------------------------------

def _valid_manifest(data: Any) -> bool:
    return (
        isinstance(data, dict)
        and isinstance(data.get("models"), list)
        and all(isinstance(m, dict) and m.get("ollama_tag") for m in data["models"])
    )


def get_manifest(force: bool = False) -> Dict[str, Any]:
    now = time.time()
    if not force and _manifest_cache["data"] and now - _manifest_cache["at"] < MANIFEST_TTL:
        return _manifest_cache["data"]

    from .desktop_license import server_url

    cache_path = os.path.join(desktop_mode.data_dir(), MANIFEST_CACHE_FILE)
    manifest = None
    try:
        resp = httpx.get(f"{server_url()}/api/license/models", timeout=8.0)
        data = resp.json().get("data") if resp.status_code == 200 else None
        if _valid_manifest(data):
            manifest = data
            desktop_mode.write_json_file(cache_path, data)
    except (httpx.HTTPError, ValueError) as exc:
        logger.info("無法取得網站模型清單，改用快取：%s", exc)

    if manifest is None:
        cached = desktop_mode.read_json_file(cache_path)
        manifest = cached if _valid_manifest(cached) else default_models_manifest()

    _manifest_cache.update(at=now, data=manifest)
    return manifest


def _meets(req: Dict[str, Any], hw: Dict[str, Any]) -> bool:
    return (hw["max_vram_gb"] >= float(req.get("min_vram_gb", 0))
            and hw["ram_gb"] >= float(req.get("min_ram_gb", 0)))


def model_fits(model: Dict[str, Any], hw: Dict[str, Any]) -> bool:
    reqs = model.get("requirements") or []
    return not reqs or any(_meets(r, hw) for r in reqs)


VRAM_HEADROOM_GB = 3.0  # context（KV cache）與向量模型需要的顯示記憶體


def recommend(manifest: Dict[str, Any], hw: Dict[str, Any]) -> Dict[str, Any]:
    """推薦方案（不含進階選項）：

    1. 符合硬體需求、且模型本身放得進顯示卡並留下 VRAM_HEADROOM_GB 的方案中挑最大的；
    2. 否則挑符合需求、標示為 recommended 的方案，再否則挑符合需求中最小的；
    3. 都不符合時建議 recommended 的方案，並標示 fits=False（會部分用 CPU 跑，較慢）。
    """
    models = [m for m in manifest.get("models", []) if not m.get("advanced")]
    fitting = [m for m in models if model_fits(m, hw)]
    size = lambda m: float(m.get("size_gb") or 0)  # noqa: E731
    roomy = [m for m in fitting if size(m) + VRAM_HEADROOM_GB <= hw["max_vram_gb"]]
    if roomy:
        best = max(roomy, key=size)
    elif fitting:
        best = next((m for m in fitting if m.get("recommended")), None) or min(fitting, key=size)
    else:
        best = None
    if best is not None:
        return {"ollama_tag": best["ollama_tag"], "id": best.get("id"), "fits": True}
    fallback = next((m for m in models if m.get("recommended")), models[0] if models else None)
    if fallback is None:
        return {"ollama_tag": None, "id": None, "fits": False}
    return {"ollama_tag": fallback["ollama_tag"], "id": fallback.get("id"), "fits": False}


def embedding_tag(manifest: Optional[Dict[str, Any]] = None) -> str:
    manifest = manifest or get_manifest()
    tag = (manifest.get("embedding") or {}).get("ollama_tag")
    return tag or os.environ.get("LOCAL_EMBEDDING_MODEL", "qwen3-embedding:0.6b")


def allowed_tags(manifest: Optional[Dict[str, Any]] = None) -> List[str]:
    manifest = manifest or get_manifest()
    return [m["ollama_tag"] for m in manifest.get("models", [])] + [embedding_tag(manifest)]


# ---------------------------------------------------------------------------
# Ollama
# ---------------------------------------------------------------------------

def _normalize(tag: str) -> str:
    return tag if ":" in tag else f"{tag}:latest"


def ollama_version() -> Optional[str]:
    try:
        resp = httpx.get(f"{desktop_mode.ollama_base_url()}/api/version", timeout=3.0)
        return resp.json().get("version") if resp.status_code == 200 else None
    except (httpx.HTTPError, ValueError):
        return None


def installed_models() -> List[Dict[str, Any]]:
    try:
        resp = httpx.get(f"{desktop_mode.ollama_base_url()}/api/tags", timeout=OLLAMA_TIMEOUT)
        resp.raise_for_status()
        models = resp.json().get("models") or []
    except (httpx.HTTPError, ValueError) as exc:
        raise LocalModelError("OLLAMA_UNAVAILABLE", "本機模型服務（Ollama）沒有回應。", 503) from exc
    return [
        {"name": m.get("name"), "size_gb": round((m.get("size") or 0) / 1024 ** 3, 2),
         "modified_at": m.get("modified_at")}
        for m in models
    ]


def is_installed(tag: str, installed: Optional[List[Dict[str, Any]]] = None) -> bool:
    installed = installed_models() if installed is None else installed
    names = {_normalize(m["name"] or "") for m in installed}
    return _normalize(tag) in names


def _check_allowed(tag: str) -> str:
    tag = (tag or "").strip()
    if not tag or tag not in allowed_tags():
        raise LocalModelError("MODEL_NOT_ALLOWED", "此模型不在可用清單中。", 400)
    return tag


def _pull_worker(tag: str) -> None:
    url = f"{desktop_mode.ollama_base_url()}/api/pull"
    try:
        with httpx.stream("POST", url, json={"model": tag, "stream": True},
                          timeout=httpx.Timeout(OLLAMA_TIMEOUT, read=600.0)) as resp:
            if resp.status_code != 200:
                resp.read()
                raise LocalModelError("PULL_FAILED", f"下載失敗（HTTP {resp.status_code}）。", 502)
            for line in resp.iter_lines():
                if not line.strip():
                    continue
                try:
                    event = json.loads(line)
                except ValueError:
                    continue
                with _pulls_lock:
                    p = _pulls[tag]
                    if event.get("error"):
                        p.update(state="error", error=event["error"])
                        return
                    p["status"] = event.get("status") or p["status"]
                    if event.get("total"):
                        p["total"] = event["total"]
                        p["completed"] = event.get("completed") or 0
                    if event.get("status") == "success":
                        p.update(state="done", completed=p.get("total") or 0)
        with _pulls_lock:
            if _pulls[tag]["state"] == "running":
                _pulls[tag]["state"] = "done"
    except LocalModelError as exc:
        with _pulls_lock:
            _pulls[tag].update(state="error", error=exc.message)
    except httpx.HTTPError as exc:
        with _pulls_lock:
            _pulls[tag].update(state="error", error=f"下載中斷：{exc}")
    finally:
        with _pulls_lock:
            _pulls[tag]["finished_at"] = time.time()


def start_pull(tag: str) -> Dict[str, Any]:
    tag = _check_allowed(tag)
    with _pulls_lock:
        current = _pulls.get(tag)
        if current and current["state"] == "running":
            return dict(current)
        _pulls[tag] = {"tag": tag, "state": "running", "status": "starting",
                       "completed": 0, "total": 0, "error": None,
                       "started_at": time.time(), "finished_at": None}
        snapshot = dict(_pulls[tag])
    threading.Thread(target=_pull_worker, args=(tag,), name=f"ollama-pull-{tag}",
                     daemon=True).start()
    return snapshot


def pull_progress() -> List[Dict[str, Any]]:
    with _pulls_lock:
        return [dict(p) for p in _pulls.values()]


def delete_model(tag: str) -> None:
    tag = _check_allowed(tag)
    try:
        resp = httpx.request("DELETE", f"{desktop_mode.ollama_base_url()}/api/delete",
                             json={"model": tag}, timeout=OLLAMA_TIMEOUT)
    except httpx.HTTPError as exc:
        raise LocalModelError("OLLAMA_UNAVAILABLE", "本機模型服務（Ollama）沒有回應。", 503) from exc
    if resp.status_code not in (200, 404):
        raise LocalModelError("DELETE_FAILED", f"刪除失敗（HTTP {resp.status_code}）。", 502)
    with _pulls_lock:
        _pulls.pop(tag, None)
    if desktop_mode.load_settings()["model"] == tag:
        desktop_mode.save_settings(model=None)


def select_model(tag: str) -> Dict[str, Any]:
    tag = _check_allowed(tag)
    manifest = get_manifest()
    if tag == embedding_tag(manifest):
        raise LocalModelError("MODEL_NOT_ALLOWED", "向量模型不能當作主要模型。", 400)
    installed = installed_models()
    if not is_installed(tag, installed):
        raise LocalModelError("MODEL_NOT_INSTALLED", "請先下載此模型。", 400)
    if not is_installed(embedding_tag(manifest), installed):
        raise LocalModelError("EMBEDDING_NOT_INSTALLED", "請先下載向量模型。", 400)
    return desktop_mode.save_settings(model=tag)


def set_models_dir(path: str) -> Dict[str, Any]:
    """變更模型存放資料夾。Ollama 要重新啟動才會生效（由桌面殼層負責）。"""
    path = (path or "").strip()
    if not path or not os.path.isabs(path):
        raise LocalModelError("INVALID_PATH", "請選擇完整的資料夾路徑。", 400)
    try:
        os.makedirs(path, exist_ok=True)
        probe = os.path.join(path, ".fr-write-test")
        with open(probe, "w", encoding="utf-8") as fh:
            fh.write("ok")
        os.remove(probe)
    except OSError as exc:
        raise LocalModelError("PATH_NOT_WRITABLE", f"無法寫入這個資料夾：{exc}", 400) from exc
    free_gb = round(shutil.disk_usage(path).free / 1024 ** 3, 1)
    settings = desktop_mode.save_settings(models_dir=os.path.normpath(path))
    return {**settings, "free_gb": free_gb, "restart_required": True}
