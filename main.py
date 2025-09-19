from wxauto import WeChat
import threading
from bot import ScheduledSender, MessageListener
from database import DatabaseManager
from config_loader import ConfigLoader
from send_queue import SendQueueService


def main():
    # 加载配置
    cfg = ConfigLoader('config.ini')

    # 初始化微信实例
    wx = WeChat()

    # 初始化数据库管理器（支持从配置文件读取路径）
    db_path = cfg.get_db_path()
    db = DatabaseManager(db_path=db_path)

    # 初始化发送队列服务
    send_queue = SendQueueService(
        wechat_instance=wx,
        max_queue_size=1000,
        worker_thread_name="MainSendQueue"
    )

    # 创建调度器与监听器，并注入数据库和发送队列
    scheduler = ScheduledSender(
        wx,
        db_manager=db,
        send_queue=send_queue,
        default_expire_days_admin=cfg.get_default_expire_days_admin(),
        default_expire_days_service=cfg.get_default_expire_days_service()
    )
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

    # 后台启动 Web 服务（与微信自动化并行）
    def _start_web_in_background(cfg, db, scheduler, send_queue, listener):
        def _run():
            try:
                from webapp import create_app
                from waitress import serve
                app = create_app(cfg=cfg, db=db, scheduler=scheduler, send_queue=send_queue, listener=listener)
                host = cfg.get_web_host()
                port = cfg.get_web_port()
                # 使用较小线程数，降低上下文切换开销；如访问量大可调高
                serve(app, host=host, port=port, threads=2)
            except Exception as e:
                print(f"❌ Web 服务启动异常: {e}")

        t = threading.Thread(target=_run, name="WebServer", daemon=True)
        t.start()
        return t

    try:
        # 启动发送队列服务
        if not send_queue.start():
            print("❌ 发送队列服务启动失败")
            return

        print("✅ 发送队列服务已启动")

        # ========== 配置监听规则（示例） ==========
        # 监听 yzjiang 当发送 "111" 时，回复 "222"（精确匹配）
        listener.add_listen_rule(
            rule_id='rule_yz_111',
            target_user='yzjiang',
            trigger_content='111',
            reply_message='222',
            match_type='exact',      # exact=精确匹配, fuzzy=模糊匹配, startswith=开头匹配, endswith=结尾匹配
            case_sensitive=False     # 是否区分大小写
        )

        # 同步配置中的服务用户到数据库（默认将通行密钥设置为用户名）
        try:
            db.ensure_service_users_from_config(cfg.get_service_users())
            db.upsert_permanent_service_codes_from_config(cfg.get_permanent_service_codes())
            # 同步特权邀请码
            import sqlite3
            for code in cfg.get_privileged_service_codes():
                try:
                    conn = sqlite3.connect(db_path)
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
            print(f"⚠️ 同步配置服务用户/服务码失败: {e}")

        # 启动监听（会为涉及到的用户统一注册 AddListenChat 回调）
        listener.start_listening()

        # 启动 Web 控制台（守护线程，不阻塞主流程）
        web_thread = _start_web_in_background(cfg, db, scheduler, send_queue, listener)
        if web_thread and web_thread.is_alive():
            print("🌐 Web 管理控制台已启动 (后台线程)")

        print("程序运行中，按 Ctrl+C 停止...")

        # ========== 配置定时任务（示例） ==========
        # 每天12:00给"你"发"在干嘛"
        scheduler.add_daily_task(task_id='task_yz', target_user='yzjiang', hour=20, minute=16, message='这也是你们老板叫画的吗')

        # 保持程序运行（监听线程 + 定时调度线程）
        wx.KeepRunning()

    except KeyboardInterrupt:
        print("\n程序已停止")
    except Exception as e:
        print(f"启动或运行过程中发生错误: {e}")
    finally:
        # 退出清理
        print("🔄 正在停止服务...")
        try:
            scheduler.stop()
        except Exception:
            pass
        try:
            listener.stop_listening()
        except Exception:
            pass
        try:
            send_queue.stop(timeout=10.0)
        except Exception:
            pass
        print("✅ 所有服务已停止")


if __name__ == '__main__':
    main()