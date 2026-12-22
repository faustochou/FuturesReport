"""
網站運作模式：網站改為「帳號／訂閱／下載站」後，模擬改在桌面版上執行。

WEB_SIMULATION_ENABLED（預設 false）關閉時，會呼叫 LLM 或建立新資料的端點
（新建專案、建圖、模擬、訪談、報告生成與對話）一律回傳
403 ``WEB_SIMULATION_DISABLED``。既有專案、模擬與報告的查看、下載與刪除照常。
"""

import os

from flask import jsonify, request

ENV_KEY = "WEB_SIMULATION_ENABLED"

# blueprint 名稱.函式名稱（Flask endpoint）
BLOCKED_ENDPOINTS = frozenset({
    # 專案與圖譜
    "graph.generate_ontology",
    "graph.build_graph",
    "graph.reset_project",
    # 模擬
    "simulation.create_simulation",
    "simulation.prepare_simulation",
    "simulation.generate_profiles",
    "simulation.start_simulation",
    "simulation.interview_agent",
    "simulation.interview_agents_batch",
    "simulation.interview_all_agents",
    # 報告
    "report.generate_report",
    "report.chat_with_report_agent",
    "report.search_graph_tool",
    "report.get_graph_statistics_tool",
})


def web_simulation_enabled() -> bool:
    """每次呼叫都重新讀取環境變數（方便測試與不重啟切換）。桌面版一律啟用。"""
    from .desktop_mode import is_desktop
    if is_desktop():
        return True
    return os.environ.get(ENV_KEY, "false").strip().lower() in ("1", "true", "yes", "on")


def register_web_simulation_guard(app) -> None:
    @app.before_request
    def _block_web_simulation():
        if request.endpoint in BLOCKED_ENDPOINTS and not web_simulation_enabled():
            # 未登入時維持原本的 401，讓前端照常導向登入
            from ..utils.auth import current_user
            if not current_user():
                return jsonify({
                    "success": False,
                    "error": "Please log in before using this feature.",
                    "code": "AUTH_REQUIRED",
                }), 401
            return jsonify({
                "success": False,
                "error": "網站已不提供線上模擬，請下載桌面版在自己的電腦上執行。"
                         "既有的專案與報告仍可查看與下載。",
                "code": "WEB_SIMULATION_DISABLED",
            }), 403
        return None
