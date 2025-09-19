from typing import Optional
from flask import Flask


def create_app(cfg, db, scheduler, send_queue, listener) -> Flask:
    """应用工厂：注入核心对象并注册蓝图。"""
    app = Flask(__name__, template_folder='templates', static_folder='static')
    app.config['SECRET_KEY'] = cfg.get_web_secret_key()
    
    # Session配置 - 确保session持久化
    app.config['PERMANENT_SESSION_LIFETIME'] = 86400  # 24小时
    app.config['SESSION_COOKIE_SECURE'] = False  # 开发环境设为False
    app.config['SESSION_COOKIE_HTTPONLY'] = True
    app.config['SESSION_COOKIE_SAMESITE'] = 'Lax'
    
    app.config['WX_CFG'] = cfg
    app.config['WX_DB'] = db
    app.config['WX_SCHEDULER'] = scheduler
    app.config['WX_QUEUE'] = send_queue
    app.config['WX_LISTENER'] = listener

    # 注册蓝图
    from .views.admin import admin_bp
    from .views.service import service_bp
    from .views.api import api_bp
    from .routes.ai_import import ai_import_bp
    app.register_blueprint(admin_bp, url_prefix='/admin')
    app.register_blueprint(service_bp, url_prefix='/service')
    app.register_blueprint(api_bp, url_prefix='/api')
    app.register_blueprint(ai_import_bp)

    @app.get('/')
    def index():
        from flask import redirect, url_for
        return redirect(url_for('admin.dashboard'))

    @app.get('/healthz')
    def healthz():
        from flask import jsonify
        try:
            db_ok = True if app.config.get('WX_DB') is not None else False
            queue = app.config.get('WX_QUEUE')
            queue_ok = bool(queue and queue.running)
            return jsonify({'ok': True, 'db': db_ok, 'queue_running': queue_ok})
        except Exception:
            return jsonify({'ok': False}), 500

    @app.get('/favicon.ico')
    def favicon():
        from flask import send_from_directory
        return send_from_directory(app.static_folder, 'favicon.ico', mimetype='image/vnd.microsoft.icon')

    return app

