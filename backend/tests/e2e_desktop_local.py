"""
Desktop edition end-to-end check: the app's own graph-build and read services
running fully locally — Ollama (provider "local") + Neo4j (GRAPH_BACKEND=neo4j).
Not collected by pytest. Run from backend/ with Ollama and Neo4j up:

    GRAPH_BACKEND=neo4j NEO4J_PASSWORD=... LOCAL_TEST_MODEL=qwen3:4b \
        python tests/e2e_desktop_local.py
"""

import os
import sys
import time
import uuid
import warnings

warnings.filterwarnings("ignore", category=DeprecationWarning)
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.services import graph_store  # noqa: E402
from app.services.graph_builder import GraphBuilderService  # noqa: E402
from app.services.zep_tools import ZepToolsService  # noqa: E402
from app.utils.locale import set_locale  # noqa: E402

MODEL = os.environ.get("LOCAL_TEST_MODEL", "qwen3:4b")
CHUNKS = [
    "聯合國環境規劃署（UNEP）與台北市政府在 2026 年簽署氣候合作備忘錄，長榮海運承諾在台北港導入岸電設備。",
    "台北市政府表示，長榮海運的岸電計畫將減少港區碳排放；基隆漁會則擔心港區擴建影響漁獲。",
    "環保團體地球公民基金會呼籲政府公開岸電計畫的環境影響評估，並邀請漁民參與說明會。",
]


def main():
    assert graph_store.graph_backend() == "neo4j", "set GRAPH_BACKEND=neo4j"
    set_locale("zh-TW")
    config = {"provider": "local", "model": MODEL, "api_key": "local", "base_url": ""}
    graph_id = f"fr_e2e{uuid.uuid4().hex[:10]}"
    service = GraphBuilderService(config)
    progress = []
    started = time.monotonic()
    try:
        service.add_text_batches(graph_id, CHUNKS, progress_callback=lambda msg, p: progress.append(round(p, 2)))
        build_secs = time.monotonic() - started
        data = service.get_graph_data(graph_id)
        nodes, edges = data["nodes"], data["edges"]
        print(f"model={MODEL} chunks={len(CHUNKS)} build={build_secs:.0f}s progress={progress}")
        print("nodes:", [n["name"] for n in nodes])
        print("edges:", [e.get("fact") for e in edges])
        assert len(nodes) >= 4 and len(edges) >= 2, "graph too small"

        result = ZepToolsService(config).search_graph(graph_id, "岸電", limit=5)
        facts = getattr(result, "facts", None) or result.get("facts", [])
        print("search 岸電:", facts[:3])
        assert any("岸電" in f for f in facts), "search found nothing"
        print("E2E OK")
    finally:
        graph_store.delete_graph(graph_id)


if __name__ == "__main__":
    main()
