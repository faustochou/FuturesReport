"""
Graph backend selection (services/graph_store.py).

The desktop edition uses a bundled Neo4j Community (one shared database, projects
partitioned by group_id) instead of FalkorDB. The important property: deleting one
project's graph must only touch that group_id.

The integration test runs against a real Neo4j when NEO4J_TEST_PASSWORD is set
(optionally NEO4J_TEST_URI, default bolt://127.0.0.1:7687); otherwise it is skipped.

Run from backend/ directory:
    pytest tests/test_graph_store.py -v
"""

import asyncio
import os
import sys
import uuid
from datetime import datetime, timezone

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from graphiti_core.driver.neo4j_driver import Neo4jDriver  # noqa: E402

from app.services import graph_store  # noqa: E402


def test_default_backend_is_falkordb_with_database_per_graph(monkeypatch):
    # the FalkorDB client connects on construction, so only check what things are built with
    monkeypatch.delenv("GRAPH_BACKEND", raising=False)
    client_kw, driver_kw = {}, {}
    monkeypatch.setattr(graph_store, "FalkorDB", lambda **kw: client_kw.update(kw) or "client")
    monkeypatch.setattr(graph_store, "FalkorDriver", lambda **kw: driver_kw.update(kw) or "falkor")
    assert graph_store.make_graph_driver("fr_abc") == "falkor"
    assert driver_kw == {"falkor_db": "client", "database": "fr_abc"}
    assert client_kw["socket_timeout"] == graph_store.FALKORDB_SOCKET_TIMEOUT


def test_neo4j_backend_uses_shared_database(monkeypatch):
    monkeypatch.setenv("GRAPH_BACKEND", "neo4j")
    monkeypatch.setenv("NEO4J_URI", "bolt://127.0.0.1:7999")
    driver = graph_store.make_graph_driver("fr_abc")
    assert isinstance(driver, Neo4jDriver)
    assert driver._database == "neo4j"
    asyncio.run(driver.close())


class _RecordingDriver:
    def __init__(self):
        self.queries = []
        self.closed = False

    async def execute_query(self, query, **params):
        self.queries.append((query, params))

    async def close(self):
        self.closed = True


@pytest.mark.parametrize("backend,expected_query,expected_params", [
    ("neo4j", "MATCH (n) WHERE n.group_id = $group_id DETACH DELETE n", {"group_id": "fr_x"}),
    ("falkordb", "MATCH (n) DETACH DELETE n", {}),
])
def test_delete_graph_scope(monkeypatch, backend, expected_query, expected_params):
    monkeypatch.setenv("GRAPH_BACKEND", backend)
    recorder = _RecordingDriver()
    monkeypatch.setattr(graph_store, "make_graph_driver", lambda graph_id=None: recorder)
    graph_store.delete_graph("fr_x")
    assert recorder.queries == [(expected_query, expected_params)]
    assert recorder.closed


@pytest.mark.skipif(not os.environ.get("NEO4J_TEST_PASSWORD"), reason="needs a running Neo4j (NEO4J_TEST_PASSWORD)")
def test_neo4j_projects_are_isolated(monkeypatch):
    from graphiti_core.edges import EntityEdge
    from graphiti_core.nodes import EntityNode

    from app.utils.zep_paging import fetch_nodes_and_edges

    monkeypatch.setenv("GRAPH_BACKEND", "neo4j")
    monkeypatch.setenv("NEO4J_URI", os.environ.get("NEO4J_TEST_URI", "bolt://127.0.0.1:7687"))
    monkeypatch.setenv("NEO4J_PASSWORD", os.environ["NEO4J_TEST_PASSWORD"])
    keep, drop = f"fr_t{uuid.uuid4().hex[:8]}", f"fr_t{uuid.uuid4().hex[:8]}"
    now = datetime.now(timezone.utc)

    async def seed(group):
        driver = graph_store.make_graph_driver(group)
        try:
            a = EntityNode(name=f"{group}-A", group_id=group, labels=["Entity"], created_at=now,
                           name_embedding=[0.1] * 768, summary="")
            b = EntityNode(name=f"{group}-B", group_id=group, labels=["Entity"], created_at=now,
                           name_embedding=[0.2] * 768, summary="")
            await a.save(driver)
            await b.save(driver)
            await EntityEdge(source_node_uuid=a.uuid, target_node_uuid=b.uuid, name="RELATES", fact="A relates to B",
                             group_id=group, created_at=now, fact_embedding=[0.3] * 768, episodes=[]).save(driver)
        finally:
            await driver.close()

    async def seed_both():
        await seed(keep)
        await seed(drop)

    asyncio.run(seed_both())
    try:
        graph_store.delete_graph(drop)
        nodes, edges = fetch_nodes_and_edges(graph_store.make_graph_driver(keep), keep, close_driver=True)
        assert sorted(n.name for n in nodes) == [f"{keep}-A", f"{keep}-B"]
        assert len(edges) == 1 and edges.is_complete
        gone_nodes, gone_edges = fetch_nodes_and_edges(graph_store.make_graph_driver(drop), drop, close_driver=True)
        assert list(gone_nodes) == [] and list(gone_edges) == []
    finally:
        graph_store.delete_graph(keep)
        graph_store.delete_graph(drop)
