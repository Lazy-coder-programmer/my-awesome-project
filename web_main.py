from wxauto import WeChat
from bot import ScheduledSender, MessageListener
from database import DatabaseManager
from config_loader import ConfigLoader
from send_queue import SendQueueService
import sqlite3
from waitress import serve


def create_runtime_objects(cfg: ConfigLoader):
    """创建并启动核心运行时对象：WeChat、DB、发送队列、调度器、监听器。"""
    # 初始化微信实例
    wx = WeChat()

    # 数据库
    db_path = cfg.get_db_path()
    db = DatabaseManager(db_path=db_path)

    # 发送队列
    send_queue = SendQueueService(
        wechat_instance=wx,
        max_queue_size=1000,
        worker_thread_name="WebSendQueue"
    )
    send_queue.start()

    # 调度器（会自行开启调度线程）
    scheduler = ScheduledSender(wx, db_manager=db, send_queue=send_queue)

    # 监听器（默认不强制启动）
    listener = MessageListener(
        wx,
        db_manager=db,
        scheduler_instance=scheduler,
        admin_users=cfg.get_admin_users(),
        command_prefix=cfg.get_task_command_prefix(),
        service_users=cfg.get_service_users(),
        service_command_prefix=cfg.get_service_command_prefix(),
        send_queue=send_queue,
        service_groups=cfg.get_service_groups()
    )

    # 同步配置中的服务用户到数据库（默认将通行密钥设置为用户名）
    try:
        db.ensure_service_users_from_config(cfg.get_service_users())
        db.upsert_permanent_service_codes_from_config(cfg.get_permanent_service_codes())
        # 同步特权邀请码（一次性、无保质期、使用即失效）
        for code in cfg.get_privileged_service_codes():
            try:
                # 插入为 active=1, is_permanent=0, max_uses=1, 无 expires_at, code_type='privileged'
                conn = sqlite3.connect(db.db_path, timeout=5)
                cur = conn.cursor()
                cur.execute('''
                    INSERT INTO service_codes (code, is_permanent, source, active, created_at, expires_at, max_uses, used_count, note, code_type)
                    VALUES (?, 0, 'config', 1, CURRENT_TIMESTAMP, NULL, 1, 0, 'privileged-from-config', 'privileged')
                    ON CONFLICT(code) DO UPDATE SET code_type='privileged', active=1, max_uses=1
                ''', (code,))
                conn.commit(); conn.close()
            except Exception:
                pass
    except Exception as e:
        print(f"⚠️ 同步配置服务用户失败: {e}")

    return wx, db, send_queue, scheduler, listener


def build_flask_app():
    # 读取配置
    cfg = ConfigLoader('config.ini')

    # 创建运行对象
    wx, db, send_queue, scheduler, listener = create_runtime_objects(cfg)

    # 构建 Flask 应用
    from webapp import create_app
    app = create_app(cfg=cfg, db=db, scheduler=scheduler, send_queue=send_queue, listener=listener)
    return app, cfg, scheduler, listener, send_queue


def main():
    app, cfg, scheduler, listener, send_queue = build_flask_app()

    host = cfg.get_web_host()
    port = cfg.get_web_port()
    debug = cfg.get_web_debug()

    # 使用 waitress 提供更稳定的生产级 WSGI 服务
    try:
        serve(app, host=host, port=port, threads=16)
    except KeyboardInterrupt:
        print("\nWeb 服务已停止")
    finally:
        print("🔄 正在停止后台线程...")
        try:
            listener.stop_listening()
        except Exception:
            pass
        try:
            scheduler.stop()
        except Exception:
            pass
        try:
            send_queue.stop(timeout=10.0)
        except Exception:
            pass
        print("✅ 后台线程已停止")


if __name__ == '__main__':
    main()

