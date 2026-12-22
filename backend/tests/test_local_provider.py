"""
Desktop edition's local model provider ("local" = bundled Ollama, OpenAI-compatible
/v1 on 127.0.0.1). Checked on the real request bodies via an httpx mock transport,
matching what was verified against Ollama 0.40 on 2026-12-22:
- json_schema response_format (constrained decoding, valid JSON even from small models)
- reasoning_effort="none" (Qwen3 otherwise thinks first: 53 s vs 12 s per extraction)
- embeddings ask the server for 768 dimensions from qwen3-embedding:0.6b
- no API key needed, default base URL is the local Ollama

Run from backend/ directory:
    pytest tests/test_local_provider.py -v
"""

import asyncio
import json
import os
import sys

import httpx
from pydantic import BaseModel

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from graphiti_core.prompts.models import Message  # noqa: E402

from app.services import graphiti_factory as gf  # noqa: E402
from app.utils import llm_client as llm_module  # noqa: E402


class _Answer(BaseModel):
    ok: bool


def _mock_openai(monkeypatch, seen):
    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        seen.append({"url": str(request.url), "auth": request.headers.get("authorization"), "body": body})
        if request.url.path.endswith("/embeddings"):
            dims = body.get("dimensions", 1024)
            return httpx.Response(200, json={
                "object": "list", "model": body["model"],
                "data": [{"object": "embedding", "index": 0, "embedding": [0.1] * dims}],
                "usage": {"prompt_tokens": 1, "total_tokens": 1},
            })
        return httpx.Response(200, json={
            "id": "x", "object": "chat.completion", "created": 0, "model": body["model"],
            "choices": [{"index": 0, "finish_reason": "stop",
                         "message": {"role": "assistant", "content": "{\"ok\": true}"}}],
            "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
        })

    real = gf.AsyncOpenAI
    monkeypatch.setattr(gf, "AsyncOpenAI", lambda **kw: real(
        **kw, http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler))))


def test_graph_build_requests_use_schema_no_reasoning_and_local_defaults(monkeypatch):
    monkeypatch.delenv("LOCAL_LLM_BASE_URL", raising=False)
    seen = []
    _mock_openai(monkeypatch, seen)
    llm, embedder = gf._build_llm_and_embedder("local", "", "qwen3:14b", "")

    result = asyncio.run(llm.generate_response(
        [Message(role="system", content="s"), Message(role="user", content="u")], response_model=_Answer,
    ))
    vector = asyncio.run(embedder.create(input_data="台北市政府"))

    assert result == {"ok": True}
    chat, emb = seen
    assert chat["url"] == "http://127.0.0.1:11434/v1/chat/completions"
    assert chat["body"]["model"] == "qwen3:14b"
    assert chat["body"]["reasoning_effort"] == "none"
    assert chat["body"]["response_format"]["type"] == "json_schema"
    # no schema pasted into the prompt in json_schema mode
    assert "Respond with a JSON object" not in chat["body"]["messages"][-1]["content"]
    assert chat["auth"] == "Bearer local"

    assert emb["url"] == "http://127.0.0.1:11434/v1/embeddings"
    assert emb["body"]["model"] == "qwen3-embedding:0.6b"
    assert emb["body"]["dimensions"] == gf.GRAPHITI_EMBEDDING_DIM
    assert len(vector) == gf.GRAPHITI_EMBEDDING_DIM


def test_local_base_url_can_be_moved(monkeypatch):
    # the desktop launcher picks a free port for Ollama
    monkeypatch.setenv("LOCAL_LLM_BASE_URL", "http://127.0.0.1:52811/v1")
    seen = []
    _mock_openai(monkeypatch, seen)
    llm, _ = gf._build_llm_and_embedder("local", "", "qwen3.6:35b", "")
    asyncio.run(llm.generate_response([Message(role="user", content="u")], response_model=_Answer))
    assert seen[0]["url"] == "http://127.0.0.1:52811/v1/chat/completions"


def test_local_client_has_long_timeout():
    llm, _ = gf._build_llm_and_embedder("local", "", "qwen3:14b", "")
    assert llm.client.timeout == gf.LOCAL_LLM_TIMEOUT_SECONDS >= 600


def test_cloud_providers_unchanged(monkeypatch):
    seen = []
    _mock_openai(monkeypatch, seen)
    llm, _ = gf._build_llm_and_embedder("deepseek", "k", "deepseek-v4-pro", "https://example.invalid/v1")
    asyncio.run(llm.generate_response([Message(role="user", content="u")], response_model=_Answer))
    body = seen[0]["body"]
    assert "reasoning_effort" not in body
    assert body["response_format"] == {"type": "json_object"}


def test_report_llm_client_local(monkeypatch):
    monkeypatch.delenv("LOCAL_LLM_BASE_URL", raising=False)
    seen = []

    def handler(request):
        seen.append(json.loads(request.content))
        return httpx.Response(200, json={
            "id": "x", "object": "chat.completion", "created": 0, "model": "qwen3:14b",
            "choices": [{"index": 0, "finish_reason": "stop",
                         "message": {"role": "assistant", "content": "{\"a\": 1}"}}],
            "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
        })

    real = llm_module.OpenAI
    monkeypatch.setattr(llm_module, "OpenAI", lambda **kw: real(
        **kw, http_client=httpx.Client(transport=httpx.MockTransport(handler))))
    client = llm_module.LLMClient(api_key="", base_url="", model="qwen3:14b", provider="local")
    assert str(client.client.base_url) == "http://127.0.0.1:11434/v1/"
    assert client.client.timeout >= 600
    assert client.chat_json([{"role": "user", "content": "x"}]) == {"a": 1}
    assert seen[0]["reasoning_effort"] == "none"
    assert seen[0]["response_format"] == {"type": "json_object"}


def test_simulation_model_points_at_local_ollama(tmp_path):
    """scripts/run_parallel_simulation.create_model with LLM_PROVIDER=local (run in a
    subprocess: importing the script patches builtins.open and stdout on Windows)."""
    import subprocess

    backend = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    probe = (
        "import json, sys; sys.path.insert(0, 'scripts');"
        "import run_parallel_simulation as r;"
        "m = r.create_model({});"
        "print('PROBE' + json.dumps({'url': str(m._url), 'model': str(m.model_type),"
        " 'reasoning': m.model_config_dict.get('reasoning_effort'), 'timeout': m._timeout}))"
    )
    env = {k: v for k, v in os.environ.items() if not k.startswith(("LLM_", "OPENAI_"))}
    env.update(LLM_PROVIDER="local", LLM_MODEL_NAME="qwen3:14b", LLM_API_KEY="",
               LOCAL_LLM_BASE_URL="http://127.0.0.1:52811/v1")
    out = subprocess.run([sys.executable, "-c", probe], cwd=backend, env=env,
                         capture_output=True, text=True, encoding="utf-8", timeout=300)
    line = next((l for l in out.stdout.splitlines() if l.startswith("PROBE")), None)
    assert line, out.stdout[-2000:] + out.stderr[-2000:]
    info = json.loads(line[len("PROBE"):])
    assert info == {"url": "http://127.0.0.1:52811/v1", "model": "qwen3:14b",
                    "reasoning": "none", "timeout": 900.0}
