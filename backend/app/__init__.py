"""
Futures Report Backend - Flask应用工厂
"""

import os
import warnings

# 抑制 multiprocessing resource_tracker 的警告（来自第三方库如 transformers）
# 需要在所有其他导入之前设置
warnings.filterwarnings("ignore", message=".*resource_tracker.*")

from flask import Flask, request
from flask_cors import CORS

from .config import Config
from .utils.logger import setup_logger, get_logger


def _init_database(logger) -> None:
    """Initialise the database engine and seed reference data.

    Schema management strategy
    --------------------------
    Production (Docker + PostgreSQL):
        Alembic migrations run BEFORE this function is called — via the
        Dockerfile CMD (`alembic upgrade head && python run.py`).
        create_tables() is a no-op here because all tables already exist.

    Local development (SQLite fallback, no Dockerfile):
        Alembic is NOT run automatically.  create_tables() acts as a safety
        net: it creates any missing tables so the app can start without a
        manual `alembic upgrade head`.
    """
    from .db.database import init_engine, create_tables, seed_subscription_tiers
    init_engine()
    create_tables()          # no-op when alembic already ran; safety net for local dev
    seed_subscription_tiers()
    logger.info("数据库初始化完成")


def _register_frontend(app) -> None:
    """Serve the production frontend build (frontend/dist) from Flask.

    The Docker image runs `vite build` at image-build time, so in production a single
    process serves both the SPA and the /api routes. When frontend/dist does not exist
    (local development) nothing is registered and the Vite dev server (port 3000, which
    proxies /api to this backend) is used as before.
    """
    dist_dir = os.path.abspath(
        os.environ.get('FRONTEND_DIST_DIR')
        or os.path.join(os.path.dirname(__file__), '..', '..', 'frontend', 'dist')
    )
    if not os.path.isfile(os.path.join(dist_dir, 'index.html')):
        return

    from flask import abort, send_from_directory
    from werkzeug.security import safe_join

    @app.route('/', defaults={'path': ''})
    @app.route('/<path:path>')
    def frontend(path):
        # Unknown API paths must stay a 404, never fall through to the SPA shell.
        if path == 'api' or path.startswith('api/'):
            abort(404)

        full_path = safe_join(dist_dir, path) if path else None
        if full_path and os.path.isfile(full_path):
            response = send_from_directory(dist_dir, path)
            # Vite emits content-hashed files under /assets, safe to cache for a year.
            if path.startswith('assets/'):
                response.headers['Cache-Control'] = 'public, max-age=31536000, immutable'
            return response

        # SPA fallback (vue-router history mode): index.html must never be cached.
        response = send_from_directory(dist_dir, 'index.html')
        response.headers['Cache-Control'] = 'no-cache'
        return response


def create_app(config_class=Config):
    """Flask应用工厂函数"""
    app = Flask(__name__)
    app.config.from_object(config_class)

    # 设置JSON编码：确保中文直接显示（而不是 \uXXXX 格式）
    # Flask >= 2.3 使用 app.json.ensure_ascii，旧版本使用 JSON_AS_ASCII 配置
    if hasattr(app, 'json') and hasattr(app.json, 'ensure_ascii'):
        app.json.ensure_ascii = False

    # 设置日志
    logger = setup_logger('futuresreport')
    
    # 只在 reloader 子进程中打印启动信息（避免 debug 模式下打印两次）
    is_reloader_process = os.environ.get('WERKZEUG_RUN_MAIN') == 'true'
    debug_mode = app.config.get('DEBUG', False)
    should_log_startup = not debug_mode or is_reloader_process
    
    if should_log_startup:
        logger.info("=" * 50)
        logger.info("Futures Report Backend 启动中...")
        logger.info("=" * 50)

    # 初始化数据库（建表 / 检查连接）—— 无条件执行，create_all() 是幂等的
    _init_database(logger)

    # 启用CORS
    CORS(app, resources={r"/api/*": {"origins": "*"}})
    
    # 注册模拟进程清理函数（确保服务器关闭时终止所有模拟进程）
    from .services.simulation_runner import SimulationRunner
    SimulationRunner.register_cleanup()
    if should_log_startup:
        logger.info("已注册模拟进程清理函数")
    
    # 请求日志中间件
    @app.before_request
    def log_request():
        logger = get_logger('futuresreport.request')
        logger.debug(f"请求: {request.method} {request.path}")
        if request.content_type and 'json' in request.content_type:
            logger.debug(f"请求体: {request.get_json(silent=True)}")
    
    @app.after_request
    def log_response(response):
        logger = get_logger('futuresreport.request')
        logger.debug(f"响应: {response.status_code}")
        return response
    
    # 桌面版（APP_MODE=desktop）：关闭网站端功能，并依桌面授权状态放行请求
    from .services import desktop_mode
    desktop = desktop_mode.is_desktop()
    if desktop:
        desktop_mode.register_desktop_guard(app)
        desktop_mode.local_user()

    # 网站改为帐号／下载站：WEB_SIMULATION_ENABLED 关闭时挡下新建专案、建图、模拟、报告生成
    # （桌面版一律视为启用）
    from .services.site_mode import register_web_simulation_guard
    register_web_simulation_guard(app)

    # 注册蓝图
    from .api import graph_bp, simulation_bp, report_bp, auth_bp, admin_bp, subscription_bp, settings_bp, license_bp
    app.register_blueprint(auth_bp, url_prefix='/api/auth')
    app.register_blueprint(admin_bp, url_prefix='/api/admin')
    app.register_blueprint(subscription_bp, url_prefix='/api/subscription')
    app.register_blueprint(settings_bp, url_prefix='/api/settings')
    app.register_blueprint(license_bp, url_prefix='/api/license')
    app.register_blueprint(graph_bp, url_prefix='/api/graph')
    app.register_blueprint(simulation_bp, url_prefix='/api/simulation')
    app.register_blueprint(report_bp, url_prefix='/api/report')
    if desktop:
        from .api.desktop import desktop_bp
        app.register_blueprint(desktop_bp, url_prefix='/api/desktop')
        if os.environ.get('DESKTOP_LICENSE_AUTO_REFRESH', '1') != '0':
            from .services import desktop_license
            desktop_license.start_refresher()
        if should_log_startup:
            logger.info("桌面版模式：本机 LLM 位于 %s", desktop_mode.local_llm_base_url())
    
    # 健康检查 (容器编排 / K8s 探针友好 + 资源报告)
    @app.route('/health')
    def health():
        from datetime import datetime
        data = {
            'status': 'ok',
            'service': 'Futures Report Backend',
            'time': datetime.now().isoformat(),
        }
        try:
            import psutil
            vm = psutil.virtual_memory()
            data['memory'] = {
                'total_mb': round(vm.total / 1024 / 1024, 1),
                'available_mb': round(vm.available / 1024 / 1024, 1),
                'percent': vm.percent,
            }
            data['cpu_percent'] = psutil.cpu_percent(interval=0.1)
        except Exception:
            data['memory'] = {'note': 'psutil not available'}
        return data

    # 生产环境：由 Flask 直接提供前端正式建置（frontend/dist）；开发环境不存在 dist 时略过
    _register_frontend(app)

    if should_log_startup:
        logger.info("Futures Report Backend 启动完成")
    
    return app

