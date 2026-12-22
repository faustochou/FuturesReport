"""
圖資料庫後端（GRAPH_BACKEND）：建立 Graphiti driver 與刪除圖譜的唯一入口。

- falkordb（預設，網站 / Docker 部署）：每個 graph_id 對應 FalkorDB 裡一個獨立命名的
  圖（database=graph_id），刪圖就是清空那張圖。
- neo4j（桌面版）：FalkorDB 沒有 Windows 原生版本，桌面版改用隨附的 Neo4j Community。
  Community 版只有一個資料庫，所有專案共用，靠 group_id（= graph_id）分區——
  graphiti-core 對 Neo4j 的 clone() 是 no-op，所有讀取 / 搜尋本來就帶 group_ids 篩選，
  刪圖則改成只刪該 group_id 的節點。

2026-12-22 評估過 graphiti-core 0.29.2 內建的 Kuzu（內嵌式）後端：Kuzu 上游已封存，
graphiti 也標註棄用，實測 add_episode 直接失敗（KuzuDriver 沒有 _database、
edge_name_and_fact 全文索引不存在），所以不採用。
"""

import asyncio
import logging
import os
from typing import Optional

from falkordb.asyncio import FalkorDB
from graphiti_core.driver.driver import GraphDriver
from graphiti_core.driver.falkordb_driver import FalkorDriver
from graphiti_core.driver.neo4j_driver import Neo4jDriver
from neo4j.exceptions import ServiceUnavailable, SessionExpired
from redis.exceptions import ConnectionError as RedisConnectionError, TimeoutError as RedisTimeoutError

DEFAULT_FALKORDB_HOST = "localhost"
DEFAULT_FALKORDB_PORT = 6379

# 見 graphiti_factory 的說明：FalkorDriver 自己組裝的 client 沒有 socket 逾時，
# 伺服器不回應時會無限期卡住，所以自己組一個有逾時的 client 傳進去。
FALKORDB_SOCKET_CONNECT_TIMEOUT = 10
FALKORDB_SOCKET_TIMEOUT = 30

DEFAULT_NEO4J_URI = "bolt://127.0.0.1:7687"
NEO4J_DATABASE = "neo4j"

# 圖資料庫連不上 / 連線中斷（兩種後端）。建圖遇到這類例外會回報成「圖資料庫連線失敗」，
# 而不是誤報成 LLM 抽取失敗。
GRAPH_CONNECTION_ERRORS = (RedisConnectionError, RedisTimeoutError, ServiceUnavailable, SessionExpired)

# Neo4j 對「查詢用到尚不存在的屬性」等情況會回傳 WARNING 通知，neo4j 驅動把每一則都
# 連同整段 Cypher 印到 log（空圖譜的第一次搜尋就有好幾則），對使用者沒有意義。
logging.getLogger("neo4j.notifications").setLevel(logging.ERROR)


def graph_backend() -> str:
    return (os.environ.get("GRAPH_BACKEND") or "falkordb").strip().lower()


def make_graph_driver(graph_id: Optional[str] = None) -> GraphDriver:
    """回傳指向 graph_id 的 driver。呼叫端用完要 close()（見 zep_paging 的 close_driver）。"""
    if graph_backend() == "neo4j":
        return Neo4jDriver(
            uri=os.environ.get("NEO4J_URI", DEFAULT_NEO4J_URI),
            user=os.environ.get("NEO4J_USER", "neo4j"),
            password=os.environ.get("NEO4J_PASSWORD", ""),
            database=NEO4J_DATABASE,
        )

    falkor_client = FalkorDB(
        host=os.environ.get("FALKORDB_HOST", DEFAULT_FALKORDB_HOST),
        port=int(os.environ.get("FALKORDB_PORT", str(DEFAULT_FALKORDB_PORT))),
        password=os.environ.get("FALKORDB_PASSWORD") or None,
        socket_connect_timeout=FALKORDB_SOCKET_CONNECT_TIMEOUT,
        socket_timeout=FALKORDB_SOCKET_TIMEOUT,
    )
    return FalkorDriver(falkor_db=falkor_client, database=graph_id or "default_db")


def delete_graph(graph_id: str) -> None:
    """刪除一個圖譜的所有節點 / 邊 / episode。不需要 LLM 設定（見 graph_builder.delete_graph_by_id）。"""
    driver = make_graph_driver(graph_id)
    if graph_backend() == "neo4j":
        # 共用資料庫：只能刪這個 group_id 的東西
        query, params = "MATCH (n) WHERE n.group_id = $group_id DETACH DELETE n", {"group_id": graph_id}
    else:
        # database=graph_id 是關鍵：少了它會在預設的空 database 上執行，變成靜默的 no-op
        query, params = "MATCH (n) DETACH DELETE n", {}

    async def _clear():
        try:
            await driver.execute_query(query, **params)
        finally:
            await driver.close()

    asyncio.run(_clear())
