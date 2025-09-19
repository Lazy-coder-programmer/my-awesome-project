from wxauto import WeChat
import time
import threading
import datetime
import random
from typing import Dict, List, Tuple, Optional, Set
from database import DatabaseManager
from send_queue import SendQueueService, MessagePriority


class ScheduledSender:
    """定时发送消息管理器"""
    
    def __init__(self, wechat_instance, db_manager: Optional[DatabaseManager] = None, 
                 send_queue: Optional[SendQueueService] = None,
                 default_expire_days_admin: Optional[int] = None,
                 default_expire_days_service: Optional[int] = None):
        self.wx = wechat_instance
        self.db: Optional[DatabaseManager] = db_manager
        self.send_queue = send_queue  # 发送队列服务
        self.tasks: Dict[str, Dict] = {}  # 存储所有定时任务
        self.running = True
        self.lock = threading.Lock()
        self.default_expire_days_admin = default_expire_days_admin
        self.default_expire_days_service = default_expire_days_service
        
        # 如果提供了数据库，启动时尝试从数据库加载任务
        if self.db is not None:
            try:
                loaded = self.db.load_scheduled_tasks()
                # loaded是以task_id为key的dict
                for tid, task in loaded.items():
                    # 确保必要字段存在
                    task.setdefault('enabled', True)
                    self.tasks[tid] = task
                if loaded:
                    print(f"🗂️ 已从数据库加载 {len(loaded)} 个定时任务")
            except Exception as e:
                print(f"⚠️ 加载数据库定时任务失败: {e}")
        
        # 启动定时任务检查线程
        self.scheduler_thread = threading.Thread(target=self._scheduler_loop, daemon=True)
        self.scheduler_thread.start()
    
    def add_daily_task(self, task_id: str, target_user: str, hour: int, minute: int, message: str, 
                      exact: bool = True, random_range_minutes: Optional[int] = None,
                      created_by: Optional[str] = None, created_role: Optional[str] = 'admin',
                      expire_days: Optional[int] = None):
        """
        添加每日定时发送任务
        """
        with self.lock:
            expire_at = self._compute_default_expire(created_role, expire_days)
            self.tasks[task_id] = {
                'type': 'daily',
                'target_user': target_user,
                'hour': hour,
                'minute': minute,
                'message': message,
                'exact': exact,
                'random_range_minutes': random_range_minutes,
                'last_sent_date': None,
                'random_send_time': None,  # 存储当日随机确定的发送时间
                'random_target_date': None,  # 随机时间对应的目标日期（用于避免重复生成）
                'enabled': True,
                'expire_at': expire_at,
                'created_by': created_by,
                'created_role': created_role
            }
            if self.db is not None:
                data = self.tasks[task_id].copy(); data['task_id'] = task_id
                self.db.save_scheduled_task(data)
        
        if random_range_minutes:
            print(f"✅ 已添加每日随机定时任务: {task_id} -> 每天{hour:02d}:{minute:02d}±{random_range_minutes}分钟内随机向{target_user}发送'{message}'")
        else:
            print(f"✅ 已添加每日定时任务: {task_id} -> 每天{hour:02d}:{minute:02d}向{target_user}发送'{message}'")
    
    def add_weekly_task(self, task_id: str, target_user: str, weekday: int, hour: int, minute: int, message: str, 
                       exact: bool = True, random_range_minutes: Optional[int] = None,
                       created_by: Optional[str] = None, created_role: Optional[str] = 'admin',
                       expire_days: Optional[int] = None):
        """
        添加每周定时发送任务
        """
        with self.lock:
            expire_at = self._compute_default_expire(created_role, expire_days)
            self.tasks[task_id] = {
                'type': 'weekly',
                'target_user': target_user,
                'weekday': weekday,
                'hour': hour,
                'minute': minute,
                'message': message,
                'exact': exact,
                'random_range_minutes': random_range_minutes,
                'last_sent_date': None,
                'random_send_time': None,  # 存储本周随机确定的发送时间
                'random_target_date': None,  # 随机时间对应的目标日期
                'enabled': True,
                'expire_at': expire_at,
                'created_by': created_by,
                'created_role': created_role
            }
            if self.db is not None:
                data = self.tasks[task_id].copy(); data['task_id'] = task_id
                self.db.save_scheduled_task(data)
        
        if random_range_minutes:
            print(f"✅ 已添加每周随机定时任务: {task_id} -> 周{['一','二','三','四','五','六','日'][weekday]}{hour:02d}:{minute:02d}±{random_range_minutes}分钟内随机向{target_user}发送'{message}'")
        else:
            print(f"✅ 已添加每周定时任务: {task_id} -> 周{['一','二','三','四','五','六','日'][weekday]}{hour:02d}:{minute:02d}向{target_user}发送'{message}'")
    
    def add_specific_date_task(self, task_id: str, target_user: str, specific_date: datetime.date, 
                              hour: int, minute: int, message: str, exact: bool = True, 
                              random_range_minutes: Optional[int] = None, is_yearly_repeat: bool = False,
                              created_by: Optional[str] = None, created_role: Optional[str] = 'admin',
                              expire_days: Optional[int] = None):
        """
        添加指定日期定时发送任务
        
        Args:
            task_id: 任务ID
            target_user: 目标用户
            specific_date: 指定日期
            hour: 小时
            minute: 分钟
            message: 消息内容
            exact: 是否精确匹配
            random_range_minutes: 随机时间范围（分钟）
            is_yearly_repeat: 是否每年重复
            created_by: 创建者
            created_role: 创建者角色
            expire_days: 过期天数
        """
        with self.lock:
            expire_at = self._compute_default_expire(created_role, expire_days)
            self.tasks[task_id] = {
                'type': 'specific_date',
                'target_user': target_user,
                'specific_date': specific_date,
                'hour': hour,
                'minute': minute,
                'message': message,
                'exact': exact,
                'random_range_minutes': random_range_minutes,
                'is_yearly_repeat': is_yearly_repeat,
                'last_sent_date': None,
                'random_send_time': None,  # 存储当日随机确定的发送时间
                'random_target_date': None,  # 随机时间对应的目标日期
                'enabled': True,
                'expire_at': expire_at,
                'created_by': created_by,
                'created_role': created_role
            }
            if self.db is not None:
                data = self.tasks[task_id].copy(); data['task_id'] = task_id
                self.db.save_scheduled_task(data)
        
        repeat_desc = "每年重复" if is_yearly_repeat else "一次性"
        if random_range_minutes:
            print(f"✅ 已添加指定日期随机定时任务: {task_id} -> {specific_date} {hour:02d}:{minute:02d}±{random_range_minutes}分钟内随机向{target_user}发送'{message}' ({repeat_desc})")
        else:
            print(f"✅ 已添加指定日期定时任务: {task_id} -> {specific_date} {hour:02d}:{minute:02d}向{target_user}发送'{message}' ({repeat_desc})")

    def add_random_range_task(self, task_id: str, target_user: str, start_hour: int, start_minute: int,
                             end_hour: int, end_minute: int, message: str, task_type: str = 'daily',
                             weekday: Optional[int] = None, exact: bool = True,
                             created_by: Optional[str] = None, created_role: Optional[str] = 'admin',
                             expire_days: Optional[int] = None):
        """
        添加随机时间段发送任务（在指定时间段内随机选择发送时间）
        """
        start_minutes = start_hour * 60 + start_minute
        end_minutes = end_hour * 60 + end_minute
        if start_minutes >= end_minutes:
            print(f"❌ 时间段设置错误: 开始时间不能晚于或等于结束时间")
            return False
        with self.lock:
            expire_at = self._compute_default_expire(created_role, expire_days)
            self.tasks[task_id] = {
                'type': task_type,
                'target_user': target_user,
                'start_hour': start_hour,
                'start_minute': start_minute,
                'end_hour': end_hour,
                'end_minute': end_minute,
                'message': message,
                'exact': exact,
                'is_range_task': True,  # 标识这是时间段任务
                'weekday': weekday if task_type == 'weekly' else None,
                'last_sent_date': None,
                'random_send_time': None,  # 存储随机确定的发送时间
                'random_target_date': None,
                'enabled': True,
                'expire_at': expire_at,
                'created_by': created_by,
                'created_role': created_role
            }
            if self.db is not None:
                data = self.tasks[task_id].copy(); data['task_id'] = task_id
                self.db.save_scheduled_task(data)
        time_range_desc = f"{start_hour:02d}:{start_minute:02d}-{end_hour:02d}:{end_minute:02d}"
        if task_type == 'weekly':
            weekday_names = ['周一', '周二', '周三', '周四', '周五', '周六', '周日']
            if weekday is not None:
                print(f"✅ 已添加每周随机时间段任务: {task_id} -> 每{weekday_names[weekday]} {time_range_desc}内随机向{target_user}发送'{message}'")
            else:
                print(f"✅ 已添加每周随机时间段任务: {task_id} -> 每周 {time_range_desc}内随机向{target_user}发送'{message}'")
        else:
            print(f"✅ 已添加每日随机时间段任务: {task_id} -> 每天 {time_range_desc}内随机向{target_user}发送'{message}'")
        return True

    def remove_task(self, task_id: str):
        """移除定时任务"""
        with self.lock:
            if task_id in self.tasks:
                del self.tasks[task_id]
                if self.db is not None:
                    self.db.delete_scheduled_task(task_id)
                print(f"❌ 已移除定时任务: {task_id}")
                return True
            else:
                print(f"⚠️ 未找到任务: {task_id}")
                return False

    def remove_tasks_by_filter(self, created_role: Optional[str] = None, created_by: Optional[str] = None,
                               target_user: Optional[str] = None, target_users: Optional[List[str]] = None) -> Tuple[int, List[str]]:
        """按条件批量删除任务，返回删除数量与任务ID列表。"""
        with self.lock:
            keys_to_delete: List[str] = []
            for task_id, task in list(self.tasks.items()):
                if created_role and task.get('created_role', 'admin') != created_role:
                    continue
                if created_by and task.get('created_by') != created_by:
                    continue
                if target_user and task.get('target_user') != target_user:
                    continue
                if target_users and task.get('target_user') not in set(target_users):
                    continue
                keys_to_delete.append(task_id)

            for tid in keys_to_delete:
                del self.tasks[tid]
                if self.db is not None:
                    try:
                        self.db.delete_scheduled_task(tid)
                    except Exception as e:
                        print(f"⚠️ 删除任务 {tid} 时数据库异常: {e}")
            print(f"❌ 批量移除定时任务: {len(keys_to_delete)} 个 -> {', '.join(keys_to_delete) if keys_to_delete else '无'}")
            return len(keys_to_delete), keys_to_delete
    
    def enable_task(self, task_id: str, by_role: Optional[str] = None):
        """启用定时任务"""
        with self.lock:
            if task_id in self.tasks:
                self.tasks[task_id]['enabled'] = True
                # 若启用操作由服务用户发起，默认续约30天
                try:
                    if by_role == 'service':
                        today = datetime.datetime.now().date()
                        self.tasks[task_id]['expire_at'] = today + datetime.timedelta(days=30)
                except Exception:
                    pass
                if self.db is not None:
                    data = self.tasks[task_id].copy(); data['task_id'] = task_id
                    self.db.save_scheduled_task(data)
                print(f"▶️ 已启用任务: {task_id}")
                return True
            return False
    
    def disable_task(self, task_id: str):
        """禁用定时任务"""
        with self.lock:
            if task_id in self.tasks:
                self.tasks[task_id]['enabled'] = False
                if self.db is not None:
                    data = self.tasks[task_id].copy(); data['task_id'] = task_id
                    self.db.save_scheduled_task(data)
                print(f"⏸️ 已禁用任务: {task_id}")
                return True
            return False
    
    def _generate_random_time(self, task):
        """为任务生成随机发送时间"""
        if task.get('is_range_task'):
            # 时间段任务：在开始和结束时间之间随机选择
            start_minutes = task['start_hour'] * 60 + task['start_minute']
            end_minutes = task['end_hour'] * 60 + task['end_minute']
            random_minutes = random.randint(start_minutes, end_minutes)
            hour = random_minutes // 60
            minute = random_minutes % 60
            return hour, minute
        
        elif task.get('random_range_minutes'):
            # 固定时间±随机范围任务
            base_minutes = task['hour'] * 60 + task['minute']
            range_minutes = task['random_range_minutes']
            min_minutes = max(0, base_minutes - range_minutes)
            max_minutes = min(1439, base_minutes + range_minutes)  # 1439 = 23:59
            random_minutes = random.randint(min_minutes, max_minutes)
            hour = random_minutes // 60
            minute = random_minutes % 60
            return hour, minute
        
        return task['hour'], task['minute']

    def _compute_default_expire(self, created_role: Optional[str], expire_days: Optional[int]):
        """计算默认到期日: 管理员默认永久(None)，服务用户默认30天；显式传入 expire_days 优先生效。"""
        try:
            if isinstance(expire_days, int):
                if expire_days > 0:
                    return datetime.datetime.now().date() + datetime.timedelta(days=expire_days)
                # 小于等于0 表示永久
                return None
            role = (created_role or 'admin')
            if role == 'admin':
                admin_days = self.default_expire_days_admin
                if isinstance(admin_days, int) and admin_days > 0:
                    return datetime.datetime.now().date() + datetime.timedelta(days=admin_days)
                return None
            if role == 'service':
                service_days = self.default_expire_days_service
                if isinstance(service_days, int) and service_days > 0:
                    return datetime.datetime.now().date() + datetime.timedelta(days=service_days)
                return None
            return None
        except Exception:
            return None
    
    def _expected_target_date(self, task, now):
        """计算任务应当对应的目标日期（用于随机时间绑定）"""
        if task['type'] == 'daily':
            return now.date()
        elif task['type'] == 'weekly':
            target_weekday = task.get('weekday')
            if target_weekday is not None:
                days_ahead = (target_weekday - now.weekday()) % 7
                return (now + datetime.timedelta(days=days_ahead)).date()
            return now.date()
        return now.date()
    
    def _should_reset_random_time(self, task, now):
        """判断是否需要重新生成随机时间（基于目标日期是否变化）"""
        expected_date = self._expected_target_date(task, now)
        return task.get('random_send_time') is None or task.get('random_target_date') != expected_date
    
    def _activate_chat_safely(self, target_user: str) -> bool:
        """尽量将微信与目标会话唤醒到前台，提升在最小化场景下的发送成功率（开源版能力）。"""
        try:
            # 优先直接切换到目标聊天窗口
            self.wx.ChatWith(target_user)
            time.sleep(0.4)
            return True
        except Exception:
            # 某些情况下先刷新会话列表再尝试切换
            try:
                # 修复：使用字符串方法名检查，避免属性访问错误
                if hasattr(self.wx, 'GetSessionList'):
                    try:
                        self.wx.GetSessionList()
                    except Exception:
                        pass
                self.wx.ChatWith(target_user)
                time.sleep(0.5)
                return True
            except Exception:
                return False

    def _safe_send_text(self, target_user: str, message: str, exact: bool = True) -> Tuple[bool, bool, str]:
        """在发送前尽量唤醒窗口并切换到目标会话，带回退与重试。返回 (ok, fallback_used, err_msg)。"""
        max_attempts = 3
        last_err = ''
        for attempt in range(1, max_attempts + 1):
            activated = self._activate_chat_safely(target_user)
            if not activated:
                last_err = '无法激活聊天窗口'
                time.sleep(0.5)
                continue

            # 先按配置的精确/非精确尝试
            try:
                resp = self.wx.SendMsg(message, who=target_user, exact=exact)
                ok = getattr(resp, 'success', True)
                err_msg = getattr(resp, 'message', '') if not ok else ''
            except Exception as e:
                ok = False
                err_msg = str(e)

            fallback_used = False

            # 若失败且允许回退到非精确
            if not ok and exact:
                try:
                    resp2 = self.wx.SendMsg(message, who=target_user, exact=False)
                    ok = getattr(resp2, 'success', True)
                    err_msg = getattr(resp2, 'message', '') if not ok else ''
                    fallback_used = ok
                except Exception as e2:
                    ok = False
                    err_msg = str(e2)

            # 再次失败时，尝试在已激活的当前会话直接发送（不带 who）
            if not ok:
                try:
                    self.wx.SendMsg(message)
                    ok = True
                except Exception as e3:
                    ok = False
                    err_msg = str(e3)

            if ok:
                return True, fallback_used, ''

            # 失败则等待后重试
            last_err = err_msg or last_err or '未知原因'
            # 针对常见的无效句柄/控件查找失败错误，尝试重新绑定 WeChat 句柄
            try_rebind = any(key in last_err for key in ['无效的窗口句柄', 'SetWindowPos', 'Find Control Timeout'])
            if try_rebind:
                try:
                    self.wx = WeChat()
                except Exception:
                    pass
            time.sleep(0.8)

        return False, False, last_err
    
    def _scheduler_loop(self):
        """定时任务调度循环 - 使用发送队列，缩小锁粒度"""
        while self.running:
            try:
                now = datetime.datetime.now()
                
                # 第一阶段：在锁内快速收集需要发送的任务
                pending_tasks = []
                with self.lock:
                    for task_id, task in self.tasks.items():
                        if not task['enabled']:
                            continue
                        # 到期自动禁用
                        try:
                            expire_at = task.get('expire_at')
                            if expire_at and isinstance(expire_at, datetime.date):
                                if datetime.datetime.now().date() > expire_at:
                                    task['enabled'] = False
                                    if self.db is not None:
                                        data = task.copy(); data['task_id'] = task_id
                                        self.db.save_scheduled_task(data)
                                    print(f"⏸️ 任务已过期，自动禁用: {task_id} (到期 {expire_at})")
                                    continue
                        except Exception:
                            pass
                        
                        should_send = False
                        send_hour, send_minute = task.get('hour', 0), task.get('minute', 0)
                        
                        # 处理随机时间生成
                        if task.get('is_range_task') or task.get('random_range_minutes'):
                            if self._should_reset_random_time(task, now):
                                send_hour, send_minute = self._generate_random_time(task)
                                task['random_send_time'] = (send_hour, send_minute)
                                task['random_target_date'] = self._expected_target_date(task, now)
                                print(f"🎲 任务 {task_id} 生成随机发送时间: {send_hour:02d}:{send_minute:02d} (目标日期 {task['random_target_date']})")
                            else:
                                send_hour, send_minute = task['random_send_time']
                        
                        # 检查是否应该发送
                        if task['type'] == 'daily':
                            if (now.hour == send_hour and 
                                now.minute == send_minute and 
                                task['last_sent_date'] != now.date()):
                                should_send = True
                        elif task['type'] == 'weekly':
                            task_weekday = task.get('weekday')
                            if (task_weekday is not None and 
                                now.weekday() == task_weekday and
                                now.hour == send_hour and 
                                now.minute == send_minute and 
                                task['last_sent_date'] != now.date()):
                                should_send = True
                        elif task['type'] == 'specific_date':
                            # 检查指定日期任务
                            specific_date = task.get('specific_date')
                            if specific_date:
                                # 计算当前年份对应的指定日期
                                current_year_date = datetime.date(now.year, specific_date.month, specific_date.day)
                                
                                # 如果任务已过期且不是每年重复，则跳过
                                if current_year_date < now.date() and not task.get('is_yearly_repeat', False):
                                    continue
                                
                                # 检查是否到了指定日期和时间
                                if (now.date() == current_year_date and
                                    now.hour == send_hour and 
                                    now.minute == send_minute and 
                                    task['last_sent_date'] != now.date()):
                                    should_send = True
                        
                        if should_send:
                            # 制作任务快照（避免在锁外访问可变对象）
                            task_snapshot = {
                                'task_id': task_id,
                                'target_user': task['target_user'],
                                'message': task['message'],
                                'exact': task.get('exact', True),
                                'send_hour': send_hour,
                                'send_minute': send_minute,
                                'is_random': task.get('is_range_task') or task.get('random_range_minutes')
                            }
                            pending_tasks.append(task_snapshot)
                
                # 第二阶段：释放锁后处理发送任务
                for task_snapshot in pending_tasks:
                    self._handle_scheduled_task(task_snapshot, now)
                
                time.sleep(5)  # 每5秒检查一次
                
            except Exception as e:
                print(f"❌ 定时任务调度器错误: {e}")
                time.sleep(10)
    
    def _handle_scheduled_task(self, task_snapshot: Dict, trigger_time: datetime.datetime):
        """处理单个定时任务的发送"""
        task_id = task_snapshot['task_id']
        
        def on_send_complete(success: bool, error_msg: str, callback_task_id: str):
            """发送完成回调"""
            try:
                # 发送完成后更新任务状态
                if success:
                    with self.lock:
                        if task_id in self.tasks:
                            self.tasks[task_id]['last_sent_date'] = trigger_time.date()
                            # 持久化状态更新
                            if self.db is not None:
                                data = self.tasks[task_id].copy()
                                data['task_id'] = task_id
                                self.db.save_scheduled_task(data)
                                # 记录执行成功日志
                                self.db.log_execution('scheduled_task', task_id, 
                                                    task_snapshot['target_user'], 
                                                    task_snapshot['message'], 'success')
                    
                    time_desc = f"{task_snapshot['send_hour']:02d}:{task_snapshot['send_minute']:02d}"
                    if task_snapshot['is_random']:
                        print(f"📤 随机定时任务 {task_id} 执行成功: 已在 {time_desc} 向 {task_snapshot['target_user']} 发送 '{task_snapshot['message']}'")
                    else:
                        print(f"📤 定时任务 {task_id} 执行成功: 已向 {task_snapshot['target_user']} 发送 '{task_snapshot['message']}'")
                else:
                    # 发送失败：记录失败日志，不更新 last_sent_date
                    reason = error_msg or '未知原因'
                    print(f"❌ 定时任务 {task_id} 发送失败: {reason} -> 目标: {task_snapshot['target_user']}")
                    if self.db is not None:
                        self.db.log_execution('scheduled_task', task_id, 
                                            task_snapshot['target_user'], 
                                            task_snapshot['message'], 'failed', reason)
            except Exception as e:
                print(f"❌ 定时任务 {task_id} 回调处理异常: {e}")
        
        # 通过发送队列发送消息
        if self.send_queue:
            success = self.send_queue.send_text(
                task_id=f"scheduled_{task_id}",
                target_user=task_snapshot['target_user'],
                message=task_snapshot['message'],
                exact_match=task_snapshot['exact'],
                priority=MessagePriority.NORMAL,
                callback=on_send_complete,
                max_retries=3
            )
            if not success:
                print(f"❌ 定时任务 {task_id} 加入发送队列失败")
                if self.db is not None:
                    self.db.log_execution('scheduled_task', task_id, 
                                        task_snapshot['target_user'], 
                                        task_snapshot['message'], 'failed', '加入发送队列失败')
        else:
            # 回退到直接发送（兼容旧版本）
            print(f"⚠️ 未配置发送队列，回退到直接发送: {task_id}")
            try:
                ok, fallback_used, err_msg = self._safe_send_text(
                    target_user=task_snapshot['target_user'],
                    message=task_snapshot['message'],
                    exact=task_snapshot['exact']
                )
                on_send_complete(ok, err_msg, task_id)
            except Exception as e:
                on_send_complete(False, str(e), task_id)

    def list_tasks(self):
        """列出所有定时任务"""
        with self.lock:
            if not self.tasks:
                print("📝 当前没有定时任务")
                return
            
            print("📋 当前定时任务列表:")
            for task_id, task in self.tasks.items():
                status = "✅启用" if task['enabled'] else "⏸️禁用"
                
                if task.get('is_range_task'):
                    # 时间段任务
                    time_range = f"{task['start_hour']:02d}:{task['start_minute']:02d}-{task['end_hour']:02d}:{task['end_minute']:02d}"
                    if task['type'] == 'weekly':
                        weekday_names = ['周一', '周二', '周三', '周四', '周五', '周六', '周日']
                        weekday = task.get('weekday', 0)
                        print(f"  {task_id}: [{status}] 每{weekday_names[weekday]} {time_range}随机 -> {task['target_user']} | '{task['message']}'")
                    else:
                        print(f"  {task_id}: [{status}] 每天 {time_range}随机 -> {task['target_user']} | '{task['message']}'")
                        
                elif task.get('random_range_minutes'):
                    # 固定时间±随机范围任务
                    base_time = f"{task['hour']:02d}:{task['minute']:02d}"
                    range_desc = f"±{task['random_range_minutes']}分钟"
                    if task['type'] == 'weekly':
                        weekday_names = ['周一', '周二', '周三', '周四', '周五', '周六', '周日']
                        weekday = task.get('weekday', 0)
                        print(f"  {task_id}: [{status}] 每{weekday_names[weekday]}{base_time}{range_desc}随机 -> {task['target_user']} | '{task['message']}'")
                    else:
                        print(f"  {task_id}: [{status}] 每天{base_time}{range_desc}随机 -> {task['target_user']} | '{task['message']}'")
                        
                else:
                    # 普通定时任务
                    if task['type'] == 'daily':
                        print(f"  {task_id}: [{status}] 每天{task['hour']:02d}:{task['minute']:02d} -> {task['target_user']} | '{task['message']}'")
                    elif task['type'] == 'weekly':
                        weekday_names = ['周一', '周二', '周三', '周四', '周五', '周六', '周日']
                        weekday = task.get('weekday', 0)
                        print(f"  {task_id}: [{status}] 每{weekday_names[weekday]}{task['hour']:02d}:{task['minute']:02d} -> {task['target_user']} | '{task['message']}'")
                
                # 显示随机时间信息
                if task.get('random_send_time'):
                    rand_hour, rand_minute = task['random_send_time']
                    print(f"    🎲 当前随机时间: {rand_hour:02d}:{rand_minute:02d} (目标日期 {task.get('random_target_date')})")
                # 显示到期信息
                expire_at = task.get('expire_at')
                expire_desc = str(expire_at) if expire_at else '永久'
                print(f"    ⏳ 到期: {expire_desc}")

    def get_tasks_overview_text(self) -> str:
        """返回任务列表的文本摘要，适合直接发送给管理员。"""
        lines = []
        with self.lock:
            if not self.tasks:
                return "📝 当前没有定时任务"
            enabled_count = sum(1 for t in self.tasks.values() if t.get('enabled'))
            lines.append(f"📋 当前定时任务列表 (共{len(self.tasks)}，启用{enabled_count})")
            for task_id, task in self.tasks.items():
                display_id = task_id.split('__', 1)[1] if isinstance(task_id, str) and '__' in task_id else task_id
                status = "✅启用" if task['enabled'] else "⏸️禁用"
                if task.get('is_range_task'):
                    time_range = f"{task['start_hour']:02d}:{task['start_minute']:02d}-{task['end_hour']:02d}:{task['end_minute']:02d}"
                    if task['type'] == 'weekly':
                        weekday_names = ['周一', '周二', '周三', '周四', '周五', '周六', '周日']
                        weekday = task.get('weekday', 0)
                        lines.append(f"- {display_id}: [{status}] 每{weekday_names[weekday]} {time_range}随机 -> {task['target_user']} | '{task['message']}'")
                    else:
                        lines.append(f"- {display_id}: [{status}] 每天 {time_range}随机 -> {task['target_user']} | '{task['message']}'")
                elif task.get('random_range_minutes'):
                    base_time = f"{task['hour']:02d}:{task['minute']:02d}"
                    range_desc = f"±{task['random_range_minutes']}分钟"
                    if task['type'] == 'weekly':
                        weekday_names = ['周一', '周二', '周三', '周四', '周五', '周六', '周日']
                        weekday = task.get('weekday', 0)
                        lines.append(f"- {display_id}: [{status}] 每{weekday_names[weekday]}{base_time}{range_desc}随机 -> {task['target_user']} | '{task['message']}'")
                    else:
                        lines.append(f"- {display_id}: [{status}] 每天{base_time}{range_desc}随机 -> {task['target_user']} | '{task['message']}'")
                else:
                    if task['type'] == 'daily':
                        lines.append(f"- {display_id}: [{status}] 每天{task['hour']:02d}:{task['minute']:02d} -> {task['target_user']} | '{task['message']}'")
                    elif task['type'] == 'weekly':
                        weekday_names = ['周一', '周二', '周三', '周四', '周五', '周六', '周日']
                        weekday = task.get('weekday', 0)
                        lines.append(f"- {display_id}: [{status}] 每{weekday_names[weekday]}{task['hour']:02d}:{task['minute']:02d} -> {task['target_user']} | '{task['message']}'")
                if task.get('random_send_time'):
                    rand_hour, rand_minute = task['random_send_time']
                    lines.append(f"    🎲 当前随机时间: {rand_hour:02d}:{rand_minute:02d} (目标日期 {task.get('random_target_date')})")
                expire_at = task.get('expire_at')
                expire_desc = str(expire_at) if expire_at else '永久'
                lines.append(f"    ⏳ 到期: {expire_desc}")
        return "\n".join(lines)

    def get_tasks_overview_text_for_user(self, target_user: str) -> str:
        """返回仅包含发给某个 target_user 的任务摘要文本（服务用户视图）。"""
        lines = []
        with self.lock:
            filtered = {tid: t for tid, t in self.tasks.items() if t.get('target_user') == target_user}
            if not filtered:
                return f"📝 当前没有发给 {target_user} 的定时任务"
            enabled_count = sum(1 for t in filtered.values() if t.get('enabled'))
            lines.append(f"📋 发给 {target_user} 的定时任务 (共{len(filtered)}，启用{enabled_count})")
            for task_id, task in filtered.items():
                display_id = task_id.split('__', 1)[1] if isinstance(task_id, str) and '__' in task_id else task_id
                status = "✅启用" if task['enabled'] else "⏸️禁用"
                if task.get('is_range_task'):
                    time_range = f"{task['start_hour']:02d}:{task['start_minute']:02d}-{task['end_hour']:02d}:{task['end_minute']:02d}"
                    if task['type'] == 'weekly':
                        weekday_names = ['周一', '周二', '周三', '周四', '周五', '周六', '周日']
                        weekday = task.get('weekday', 0)
                        lines.append(f"- {display_id}: [{status}] 每{weekday_names[weekday]} {time_range}随机 | '{task['message']}'")
                    else:
                        lines.append(f"- {display_id}: [{status}] 每天 {time_range}随机 | '{task['message']}'")
                elif task.get('random_range_minutes'):
                    base_time = f"{task['hour']:02d}:{task['minute']:02d}"
                    range_desc = f"±{task['random_range_minutes']}分钟"
                    if task['type'] == 'weekly':
                        weekday_names = ['周一', '周二', '周三', '周四', '周五', '周六', '周日']
                        weekday = task.get('weekday', 0)
                        lines.append(f"- {display_id}: [{status}] 每{weekday_names[weekday]}{base_time}{range_desc}随机 | '{task['message']}'")
                    else:
                        lines.append(f"- {display_id}: [{status}] 每天{base_time}{range_desc}随机 | '{task['message']}'")
                else:
                    if task['type'] == 'daily':
                        lines.append(f"- {display_id}: [{status}] 每天{task['hour']:02d}:{task['minute']:02d} | '{task['message']}'")
                    elif task['type'] == 'weekly':
                        weekday_names = ['周一', '周二', '周三', '周四', '周五', '周六', '周日']
                        weekday = task.get('weekday', 0)
                        lines.append(f"- {display_id}: [{status}] 每{weekday_names[weekday]}{task['hour']:02d}:{task['minute']:02d} | '{task['message']}'")
                if task.get('random_send_time'):
                    rand_hour, rand_minute = task['random_send_time']
                    lines.append(f"    🎲 当前随机时间: {rand_hour:02d}:{rand_minute:02d} (目标日期 {task.get('random_target_date')})")
                expire_at = task.get('expire_at')
                expire_desc = str(expire_at) if expire_at else '永久'
                lines.append(f"    ⏳ 到期: {expire_desc}")
        return "\n".join(lines)

    def stop(self):
        """停止定时任务调度器"""
        self.running = False
        if self.scheduler_thread.is_alive():
            self.scheduler_thread.join()


class MessageListener:
    """消息监听和自动回复管理器"""
    
    def __init__(self, wechat_instance, db_manager: Optional[DatabaseManager] = None, 
                 scheduler_instance: Optional['ScheduledSender'] = None, 
                 admin_users: Optional[List[str]] = None, command_prefix: str = '!task', 
                 service_users: Optional[List[str]] = None, service_command_prefix: str = '!set',
                 send_queue: Optional[SendQueueService] = None, service_groups: Optional[List[str]] = None):
        self.wx = wechat_instance
        self.db: Optional[DatabaseManager] = db_manager
        self.scheduler: Optional['ScheduledSender'] = scheduler_instance  # 用于命令管理任务
        self.send_queue = send_queue  # 发送队列服务
        self.admin_users = set(admin_users or ['yzjiang'])  # 管理员标识集合（个人或群聊名）
        self.service_users = set(service_users or [])  # 服务用户集合（个人或群聊名）
        self.command_prefix = command_prefix  # 管理命令前缀
        self.service_command_prefix = service_command_prefix  # 服务用户命令前缀
        self.service_groups = set(service_groups or [])  # 服务群聊集合（群名）
        # 无效目标缓存（避免不断尝试导致卡死）：name -> 最近判定为无效的时间戳
        self._invalid_targets_cache: Dict[str, float] = {}
        # 无效缓存有效期（秒）。在此期间内不会重复尝试
        self._invalid_cache_ttl_seconds: int = 600
        # 首次启动快速失败标记：第一次 start_listening 时若 ChatWith 失败，直接标为本次运行永久无效
        self._first_listen_attempt_done: bool = False
        self._permanent_invalid_targets: Set[str] = set()
        # 非首次检测失败计数与阈值（连续失败2次则永久放弃并告警）
        self._failed_detection_counts: Dict[str, int] = {}
        self._permanent_fail_threshold: int = 2
        self._notified_permanent_targets: Set[str] = set()
        # 获取当前账号昵称，用于群聊@的精确匹配
        self.self_nickname: Optional[str] = None
        try:
            nick = getattr(self.wx, 'nickname', None)
            if isinstance(nick, str) and nick.strip():
                self.self_nickname = nick.strip()
                print(f"🤖 当前账号昵称: {self.self_nickname}")
        except Exception:
            pass
        self.listen_rules: Dict[str, Dict] = {}
        self.lock = threading.Lock()
        self.is_listening = False
        self.monitor_thread = None  # 监听状态监控线程
        self.monitor_running = False  # 监控线程运行标志
        # 启动时如果提供数据库，加载已有规则
        if self.db is not None:
            try:
                loaded = self.db.load_listen_rules()
                for rid, rule in loaded.items():
                    rule.setdefault('enabled', True)
                    rule.setdefault('trigger_count', 0)
                    self.listen_rules[rid] = rule
                if loaded:
                    print(f"🗂️ 已从数据库加载 {len(loaded)} 条监听规则")
            except Exception as e:
                print(f"⚠️ 加载数据库监听规则失败: {e}")

    def add_listen_rule(self, rule_id: str, target_user: str, trigger_content: str, 
                       reply_message: str, match_type: str = 'exact', case_sensitive: bool = False):
        with self.lock:
            self.listen_rules[rule_id] = {
                'target_user': target_user,
                'trigger_content': trigger_content,
                'reply_message': reply_message,
                'match_type': match_type,
                'case_sensitive': case_sensitive,
                'enabled': True,
                'trigger_count': 0  # 触发次数统计
            }
            if self.db is not None:
                data = self.listen_rules[rule_id].copy(); data['rule_id'] = rule_id
                self.db.save_listen_rule(data)
        match_type_desc = {
            'exact': '精确匹配',
            'fuzzy': '模糊匹配',
            'startswith': '开头匹配',
            'endswith': '结尾匹配'
        }
        case_desc = '区分大小写' if case_sensitive else '不区分大小写'
        print(f"✅ 已添加监听规则: {rule_id} -> 监听{target_user}发送'{trigger_content}'({match_type_desc[match_type]},{case_desc})时回复'{reply_message}'")
    
    def remove_listen_rule(self, rule_id: str):
        """移除监听规则"""
        with self.lock:
            if rule_id in self.listen_rules:
                del self.listen_rules[rule_id]
                if self.db is not None:
                    self.db.delete_listen_rule(rule_id)
                print(f"❌ 已移除监听规则: {rule_id}")
                return True
            else:
                print(f"⚠️ 未找到规则: {rule_id}")
                return False
    
    def enable_rule(self, rule_id: str):
        """启用监听规则"""
        with self.lock:
            if rule_id in self.listen_rules:
                self.listen_rules[rule_id]['enabled'] = True
                if self.db is not None:
                    data = self.listen_rules[rule_id].copy(); data['rule_id'] = rule_id
                    self.db.save_listen_rule(data)
                print(f"▶️ 已启用规则: {rule_id}")
                return True
            return False
    
    def disable_rule(self, rule_id: str):
        """禁用监听规则"""
        with self.lock:
            if rule_id in self.listen_rules:
                self.listen_rules[rule_id]['enabled'] = False
                if self.db is not None:
                    data = self.listen_rules[rule_id].copy(); data['rule_id'] = rule_id
                    self.db.save_listen_rule(data)
                print(f"⏸️ 已禁用规则: {rule_id}")
                return True
            return False
    
    def list_rules(self):
        """列出所有监听规则"""
        with self.lock:
            if not self.listen_rules:
                print("📝 当前没有监听规则")
                return
            
            print("📋 当前监听规则列表:")
            for rule_id, rule in self.listen_rules.items():
                status = "✅启用" if rule['enabled'] else "⏸️禁用"
                match_type_desc = {
                    'exact': '精确',
                    'fuzzy': '模糊',
                    'startswith': '开头',
                    'endswith': '结尾'
                }
                case_desc = '区分大小写' if rule['case_sensitive'] else '不区分'
                print(f"  {rule_id}: [{status}] {rule['target_user']} -> '{rule['trigger_content']}'({match_type_desc[rule['match_type']]},{case_desc}) => '{rule['reply_message']}' [触发{rule['trigger_count']}次]")
    
    def _match_content(self, content: str, trigger: str, match_type: str, case_sensitive: bool) -> bool:
        """判断内容是否匹配触发条件"""
        if not case_sensitive:
            content = content.lower()
            trigger = trigger.lower()
        
        if match_type == 'exact':
            return content.strip() == trigger.strip()
        elif match_type == 'fuzzy':
            return trigger in content
        elif match_type == 'startswith':
            return content.strip().startswith(trigger)
        elif match_type == 'endswith':
            return content.strip().endswith(trigger)
        else:
            return False
    
    def _message_callback(self, msg, chat):
        """统一的消息回调处理函数"""
        print(f"📨 收到来自 {chat.who} 的消息:")
        print(f"消息类型: {msg.type}")
        print(f"发送者: {msg.sender}")
        print(f"内容: {msg.content}")
        print(f"时间: {datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")

        # 优先处理命令（管理员: command_prefix, 服务用户: service_command_prefix）
        try:
            if hasattr(msg, 'content') and isinstance(msg.content, str):
                content = msg.content.strip()
                chat_who = getattr(chat, 'who', None)
                # 服务群聊：当@本账号昵称时处理测试规则（@昵称 且 包含"你好" -> 回复"你好"）
                try:
                    if chat_who in self.service_groups and isinstance(content, str):
                        normalized = content.replace('\u2005', ' ').replace('\xa0', ' ').strip()
                        mentioned = False
                        if self.self_nickname:
                            # 支持 @昵称、@昵称:、@昵称：、@昵称[普通空格]、@昵称[U+2005]、@昵称[NBSP]
                            mention_tokens = [
                                f"@{self.self_nickname}",
                                f"@{self.self_nickname} ",
                                f"@{self.self_nickname}:",
                                f"@{self.self_nickname}：",
                                f"@{self.self_nickname}\u2005",
                                f"@{self.self_nickname}\xa0",
                            ]
                            mentioned = any(tok in content or tok in normalized for tok in mention_tokens)
                        # 仅当无法获取昵称时，才兜底使用任意@符号（兼容性策略）
                        if not mentioned and (self.self_nickname is None) and ('@' in normalized):
                            mentioned = True
                        if mentioned and ('你好' in normalized):
                            self._send_command_reply(chat, '你好')
                            print("✅ 服务群聊@触发: 已回复 你好")
                            print('-' * 50)
                            return
                except Exception as e:
                    print(f"⚠️ 服务群聊@处理异常: {e}")
                # 管理员命令
                if self._is_admin_context(msg, chat) and content.startswith(self.command_prefix):
                    handled = self._handle_admin_task_command(content, chat, is_service=False)
                    if handled:
                        print('-' * 50)
                        return
                # 服务用户命令（仅服务用户上下文）
                if (chat_who in self.service_users) and content.startswith(self.service_command_prefix):
                    # 将服务命令前缀标准化为管理员命令前缀再复用解析逻辑
                    translated = self.command_prefix + content[len(self.service_command_prefix):]
                    handled = self._handle_admin_task_command(translated, chat, is_service=True)
                    if handled:
                        print('-' * 50)
                        return
        except Exception as e:
            print(f"⚠️ 处理管理员命令时发生错误: {e}")
        
        # 检查所有启用的监听规则
        matched_rules = []
        with self.lock:
            for rule_id, rule in self.listen_rules.items():
                if not rule['enabled']:
                    continue
                
                # 检查发送者是否匹配
                if msg.sender == rule['target_user']:
                    print(f"🔍 检查规则 {rule_id} - 发送者匹配: {msg.sender}")
                    # 检查内容是否匹配
                    if hasattr(msg, 'content') and msg.content:
                        content_match = self._match_content(str(msg.content), rule['trigger_content'], 
                                             rule['match_type'], rule['case_sensitive'])
                        print(f"🔍 内容匹配检查: '{msg.content}' vs '{rule['trigger_content']}' -> {content_match}")
                        
                        if content_match:
                            matched_rules.append((rule_id, rule))
                            print(f"🎯 规则 {rule_id} 触发！准备发送回复...")
                            break  # 只触发第一个匹配的规则
        
        # 执行匹配到的规则
        for rule_id, rule in matched_rules:
            self._send_rule_reply(rule_id, rule, chat)
        
        print('-' * 50)
    
    def _send_rule_reply(self, rule_id: str, rule: Dict, chat):
        """发送规则回复消息"""
        print(f"📤 发送回复消息: '{rule['reply_message']}'")
        
        def on_reply_complete(success: bool, error_msg: str, callback_task_id: str):
            """回复完成回调"""
            try:
                if success:
                    with self.lock:
                        if rule_id in self.listen_rules:
                            self.listen_rules[rule_id]['trigger_count'] += 1
                    # 持久化触发次数
                    if self.db is not None:
                        self.db.update_rule_trigger_count(rule_id)
                        self.db.log_execution('listen_rule', rule_id, rule['target_user'], rule['reply_message'], 'success')
                    print(f"✅ 已回复 '{rule['reply_message']}' 给 {rule['target_user']} (规则: {rule_id})")
                else:
                    print(f"❌ 发送回复失败: {error_msg}")
                    if self.db is not None:
                        self.db.log_execution('listen_rule', rule_id, rule['target_user'], rule['reply_message'], 'failed', error_msg)
            except Exception as e:
                print(f"❌ 监听规则 {rule_id} 回调处理异常: {e}")
        
        # 通过发送队列发送回复
        if self.send_queue:
            success = self.send_queue.send_text(
                task_id=f"rule_{rule_id}_{int(time.time())}",
                target_user=rule['target_user'],
                message=rule['reply_message'],
                exact_match=True,
                priority=MessagePriority.HIGH,  # 监听回复使用高优先级
                callback=on_reply_complete,
                max_retries=2
            )
            if not success:
                print(f"❌ 监听规则 {rule_id} 加入发送队列失败")
                if self.db is not None:
                    self.db.log_execution('listen_rule', rule_id, rule['target_user'], rule['reply_message'], 'failed', '加入发送队列失败')
        else:
            # 回退到直接发送（兼容旧版本）
            print(f"⚠️ 未配置发送队列，回退到直接发送: {rule_id}")
            try:
                chat.SendMsg(rule['reply_message'])
                on_reply_complete(True, "", rule_id)
            except Exception as e:
                on_reply_complete(False, str(e), rule_id)
    
    def _send_command_reply(self, chat, message: str, is_urgent: bool = False):
        """发送管理员命令回复消息"""
        chat_who = getattr(chat, 'who', 'unknown')
        
        if self.send_queue:
            priority = MessagePriority.HIGH if is_urgent else MessagePriority.NORMAL
            success = self.send_queue.send_text(
                task_id=f"cmd_reply_{int(time.time())}",
                target_user=chat_who,
                message=message,
                exact_match=True,
                priority=priority,
                max_retries=2
            )
            if not success:
                print(f"❌ 命令回复加入发送队列失败: {message[:50]}...")
                # 回退到直接发送
                try:
                    chat.SendMsg(message)
                except Exception as e:
                    print(f"❌ 命令回复直接发送也失败: {e}")
        else:
            # 回退到直接发送
            try:
                chat.SendMsg(message)
            except Exception as e:
                print(f"❌ 命令回复发送失败: {e}")
    
    def start_listening(self):
        """开始监听所有已添加规则中涉及的用户"""
        if self.is_listening:
            print("⚠️ 监听服务已经在运行中")
            return False
        
        with self.lock:
            # 若既没有规则也没有管理员，提示并返回
            if not self.listen_rules and not self.admin_users:
                print("⚠️ 没有监听规则，且未配置管理员，无法启动监听")
                return False
            
            # 获取所有需要监听的用户：规则目标用户 ∪ 管理员（可为群聊名）∪ 服务用户 ∪ 服务群聊
            target_users = (
                set(rule['target_user'] for rule in self.listen_rules.values())
                | set(self.admin_users)
                | set(self.service_users)
                | set(self.service_groups)
            )
            
            print(f"🎧 开始监听 {len(target_users)} 个会话的消息: {', '.join(target_users)}")
            # 先校验配置的服务用户/群聊是否存在，避免因名称错误或未加好友导致死循环
            valid_targets = []
            for user in target_users:
                label = (
                    '服务群聊' if user in self.service_groups else
                    ('服务用户' if user in self.service_users else
                     ('管理员' if user in self.admin_users else '规则目标'))
                )
                # 首次启动时采用"ChatWith失败即判不存在"的粗暴策略
                fail_fast = not self._first_listen_attempt_done
                if self._validate_target_available(user, label, fail_fast=fail_fast):
                    valid_targets.append(user)
            
            if not valid_targets:
                print("⚠️ 无有效会话可监听：请检查配置的管理员、服务用户与服务群聊是否存在且名称精确匹配（包括大小写与空格）。")
                return False
            
            # 标记已完成首次监听尝试
            self._first_listen_attempt_done = True

            # 为每个用户添加监听
            for user in valid_targets:
                try:
                    result = self.wx.AddListenChat(nickname=user, callback=self._message_callback)
                    if hasattr(result, 'success') and not result.success:
                        print(f"❌ 添加监听失败 ({user}): {result.message}")
                    else:
                        print(f"✅ 已添加监听: {user}")
                except Exception as e:
                    print(f"❌ 添加监听异常 ({user}): {e}")
            
            self.is_listening = True
            print(f"🚀 监听服务已启动，当前有 {len([r for r in self.listen_rules.values() if r['enabled']])} 条启用规则；管理员会话监听 {len(self.admin_users)} 个")
            
            # 启动监听状态监控线程
            self._start_monitor_thread()
            
            return True
    
    def stop_listening(self):
        """停止监听"""
        if self.is_listening:
            self.wx.StopListening()
            self.is_listening = False
            print("⏹️ 监听服务已停止")
        
        # 停止监控线程
        if self.monitor_running:
            self.monitor_running = False
            if self.monitor_thread and self.monitor_thread.is_alive():
                self.monitor_thread.join(timeout=2.0)
            print("⏹️ 监听状态监控已停止")
    
    def _start_monitor_thread(self):
        """启动监听状态监控线程"""
        if not self.monitor_running:
            self.monitor_running = True
            self.monitor_thread = threading.Thread(target=self._monitor_listening_status, daemon=True)
            self.monitor_thread.start()
            print("🔍 监听状态监控已启动")
    
    def _monitor_listening_status(self):
        """监听状态监控循环 - 检测并自动恢复失效的监听"""
        check_interval = 10  # 每10秒检查一次
        
        while self.monitor_running:
            try:
                time.sleep(check_interval)
                
                if not self.monitor_running:
                    break
                    
                # 检查是否应该有监听但实际没有监听
                if self.is_listening:
                    # 获取需要监听的用户列表
                    with self.lock:
                        target_users = (
                            set(
                                rule['target_user']
                                for rule in self.listen_rules.values()
                                if rule['enabled']
                            )
                            | set(self.admin_users)
                            | set(self.service_users)
                            | set(self.service_groups)
                        )
                    
                    if target_users:
                        # 检查是否有用户监听失效，如果发现问题则尝试恢复
                        try:
                            # 简单的监听状态检查：尝试重新添加监听
                            # 注意：wxauto如果已经在监听会自动忽略重复添加
                            recovery_needed = False
                            for user in target_users:
                                # 跳过永久无效与近期无效的目标
                                if user in self._permanent_invalid_targets or self._is_recently_invalid(user):
                                    continue
                                # 跳过近期判定为无效的目标，避免不断重试
                                try:
                                    result = self.wx.AddListenChat(nickname=user, callback=self._message_callback)
                                    # 如果AddListenChat返回失败，说明可能需要恢复
                                    if hasattr(result, 'success') and not result.success:
                                        recovery_needed = True
                                        print(f"🔧 检测到监听失效，尝试恢复: {user}")
                                        # 非首次的探测失败计数：尝试判断其是否仍然可用
                                        label = (
                                            '服务群聊' if user in self.service_groups else
                                            ('服务用户' if user in self.service_users else
                                             ('管理员' if user in self.admin_users else '规则目标'))
                                        )
                                        if not self._validate_target_available(user, label, fail_fast=False):
                                            count = self._failed_detection_counts.get(user, 0) + 1
                                            self._failed_detection_counts[user] = count
                                            if count >= self._permanent_fail_threshold:
                                                self._permanent_invalid_targets.add(user)
                                                # 通知管理员
                                                self._notify_admins_permanent_unavailable(user, label)
                                                print(f"⛔ {label} '{user}' 连续{count}次探测失败，已判定本次运行永久无效")
                                except Exception as e:
                                    recovery_needed = True
                                    print(f"🔧 监听状态检查异常，尝试恢复: {user} - {e}")
                                    label = (
                                        '服务群聊' if user in self.service_groups else
                                        ('服务用户' if user in self.service_users else
                                         ('管理员' if user in self.admin_users else '规则目标'))
                                    )
                                    if not self._validate_target_available(user, label, fail_fast=False):
                                        count = self._failed_detection_counts.get(user, 0) + 1
                                        self._failed_detection_counts[user] = count
                                        if count >= self._permanent_fail_threshold:
                                            self._permanent_invalid_targets.add(user)
                                            self._notify_admins_permanent_unavailable(user, label)
                                            print(f"⛔ {label} '{user}' 连续{count}次探测失败，已判定本次运行永久无效")
                            
                            # 如果检测到问题但不严重，只打印调试信息
                            if not recovery_needed:
                                # 每分钟输出一次正常状态信息
                                if int(time.time()) % 60 == 0:
                                    print(f"✅ 监听状态正常 - 监听 {len(target_users)} 个会话")
                                    
                        except Exception as e:
                            print(f"⚠️ 监听状态检查出错: {e}")
                            
            except Exception as e:
                print(f"⚠️ 监听状态监控出错: {e}")
                time.sleep(5)  # 出错后短暂等待

    def _is_recently_invalid(self, name: str) -> bool:
        """是否在无效缓存有效期内。"""
        try:
            ts = self._invalid_targets_cache.get(name)
            return ts is not None and (time.time() - ts) < self._invalid_cache_ttl_seconds
        except Exception:
            return False

    def _validate_target_available(self, name: str, label: str, fail_fast: bool = False) -> bool:
        """判断目标会话是否存在（基于 AddListenChat + 子窗口探测）。
        - fail_fast=True（用于首次启动）：单次探测失败则标记为本次运行永久无效。
        - fail_fast=False：失败则计入短期无效缓存；在监控中达到阈值会升级为永久无效。
        """
        # 若近期已判断为无效，直接跳过
        if name in self._permanent_invalid_targets or self._is_recently_invalid(name):
            return False
        
        # 可选：刷新会话列表（有助于提升 AddListenChat 搜索成功率）
        try:
            if hasattr(self.wx, 'GetSessionList'):
                try:
                    self.wx.GetSessionList()
                except Exception:
                    pass
        except Exception:
            pass

        ok = self.check_wechat_user_exists(name, wait_seconds=0.8)
        if ok:
            # 探测成功则清零失败计数
            if name in self._failed_detection_counts:
                self._failed_detection_counts[name] = 0
            return True

        if fail_fast:
            # 首次启动：粗暴策略，直接标为本次运行永久无效
            self._permanent_invalid_targets.add(name)
            print(f"⚠️ {label} '{name}' 首次启动时未能通过 AddListenChat+子窗口探测，判定为不存在，已在本次运行中永久跳过。")
            return False

        # 非首次：短期无效缓存，监控线程会进行累计与升级
        self._invalid_targets_cache[name] = time.time()
        ttl_min = max(1, int(self._invalid_cache_ttl_seconds / 60))
        print(f"⚠️ {label} '{name}' 未找到，已跳过监听（将在约{ttl_min}分钟后自动重试）。请确认：已加为好友/已加入群聊，且名称精确匹配。")
        return False

    def _is_chat_window_active_for(self, target_name: str) -> bool:
        """通过 GetSubWindow / GetAllSubWindow 探测当前激活的聊天窗口中是否包含目标名称。"""
        # 优先使用 GetSubWindow 定位
        try:
            if hasattr(self.wx, 'GetSubWindow'):
                try:
                    sub = self.wx.GetSubWindow(target_name)
                except TypeError:
                    try:
                        sub = self.wx.GetSubWindow(Name=target_name)
                    except Exception:
                        sub = None
                if sub:
                    return True
        except Exception:
            pass
        
        # 回退到遍历所有子窗口
        try:
            if hasattr(self.wx, 'GetAllSubWindow'):
                subs = self.wx.GetAllSubWindow()
                for w in (subs or []):
                    # 尝试多种属性以获取控件可见文本
                    try:
                        texts = []
                        for attr in ['Name', 'name', 'Text', 'text', 'WindowText', 'window_text']:
                            val = getattr(w, attr, None)
                            if isinstance(val, str) and val:
                                texts.append(val)
                        # 有些控件可能提供 texts()/window_text() 方法
                        for meth in ['texts', 'Texts', 'window_text', 'WindowText']:
                            m = getattr(w, meth, None)
                            if callable(m):
                                try:
                                    res = m()
                                    if isinstance(res, (list, tuple)):
                                        texts.extend([str(x) for x in res if isinstance(x, (str, int, float))])
                                    elif isinstance(res, str):
                                        texts.append(res)
                                except Exception:
                                    pass
                        # 最后兜底使用字符串化
                        texts.append(str(w))
                        joined = '\n'.join(t for t in texts if t)
                        if isinstance(joined, str) and target_name and (target_name in joined):
                            return True
                    except Exception:
                        continue
        except Exception:
            pass
        return False

    def _capture_subwindow_snapshot(self) -> Tuple[int, Set[str]]:
        """抓取当前所有子窗口的快照（数量 + 文本特征集合）。"""
        texts: Set[str] = set()
        count = 0
        try:
            if hasattr(self.wx, 'GetAllSubWindow'):
                subs = self.wx.GetAllSubWindow() or []
                count = len(subs)
                for w in subs:
                    try:
                        parts = []
                        for attr in ['Name', 'name', 'Text', 'text', 'WindowText', 'window_text']:
                            val = getattr(w, attr, None)
                            if isinstance(val, str) and val:
                                parts.append(val)
                        for meth in ['texts', 'Texts', 'window_text', 'WindowText']:
                            m = getattr(w, meth, None)
                            if callable(m):
                                try:
                                    res = m()
                                    if isinstance(res, (list, tuple)):
                                        parts.extend([str(x) for x in res if isinstance(x, (str, int, float))])
                                    elif isinstance(res, str):
                                        parts.append(res)
                                except Exception:
                                    pass
                        parts.append(str(w))
                        joined = '\n'.join(t for t in parts if t)
                        if joined:
                            texts.add(joined)
                    except Exception:
                        continue
        except Exception:
            pass
        return count, texts

    def _get_subwindow_by_name(self, name: str) -> bool:
        """尝试通过 GetSubWindow 直接定位名称匹配的子窗口。"""
        try:
            if hasattr(self.wx, 'GetSubWindow'):
                try:
                    sub = self.wx.GetSubWindow(name)
                except TypeError:
                    sub = self.wx.GetSubWindow(Name=name)
                if sub:
                    return True
        except Exception:
            pass
        return False

    def check_wechat_user_exists(self, nickname: str, exact: bool = True, wait_seconds: float = 1.0) -> bool:
        """暴力判定：使用 AddListenChat 打开监听窗口，然后通过子窗口实例是否出现或总数是否增加判断是否存在。
        exact 参数目前仅为兼容占位，不影响 AddListenChat 的行为。
        """
        # 记录前快照
        before_count, before_texts = self._capture_subwindow_snapshot()
        # 尝试添加监听
        try:
            result = self.wx.AddListenChat(nickname=nickname, callback=self._message_callback)
            if hasattr(result, 'success') and not result.success:
                # 直接失败时仍继续借助子窗口比对（以兼容某些返回不准场景）
                pass
        except Exception:
            # 调用异常，仍尝试用子窗口变化进行探测
            pass

        # 等待 UI 变化
        try:
            time.sleep(max(0.2, float(wait_seconds)))
        except Exception:
            time.sleep(0.8)

        # 直接查找目标子窗口
        if self._get_subwindow_by_name(nickname):
            return True

        # 对比窗口数量或文本集合变化
        after_count, after_texts = self._capture_subwindow_snapshot()
        if after_count > before_count:
            return True
        # 即使数量未变，内容集合如有新增也认为成功（例如复用已有窗口）
        if len(after_texts - before_texts) > 0:
            return True
        return False

    def _notify_admins_permanent_unavailable(self, user: str, label: str) -> None:
        """向管理员立即发送永久不可用的告警通知（只通知一次）。"""
        try:
            if hasattr(self, 'send_queue') and self.send_queue is not None:
                if user in self._notified_permanent_targets:
                    return
                self._notified_permanent_targets.add(user)
                message = f"[告警] {label} '{user}' 无法打开会话窗口，已连续多次失败，判定为本次运行永久无效。请检查是否为好友/群聊以及名称是否准确。"
                for admin in list(self.admin_users):
                    self.send_queue.send_text(
                        task_id=f"alert_perm_unavailable_{user}_{int(time.time())}",
                        target_user=admin,
                        message=message,
                        exact_match=True,
                        priority=MessagePriority.HIGH,
                        max_retries=1
                    )
        except Exception as e:
            print(f"⚠️ 发送管理员告警失败: {e}")


    def _handle_admin_task_command(self, content: str, chat, is_service: bool = False) -> bool:
        """处理管理员的任务管理命令
        命令格式（仅供参考，空格分隔，字段中无空格）：
        - 新增每日固定时间：{prefix} add daily <task_id> <user> <HH:MM> <message>
        - 新增每日随机范围：{prefix} add daily <task_id> <user> <HH:MM±R> <message>   例如 19:30±30
        - 新增每日时间段：{prefix} add range daily <task_id> <user> <HH:MM-HH:MM> <message>
        - 新增每周固定/随机：{prefix} add weekly <task_id> <user> <weekday> <HH:MM[±R]> <message>
        - 新增每周时间段：{prefix} add range weekly <task_id> <user> <weekday> <HH:MM-HH:MM> <message>
        - 删除：{prefix} del <task_id>
        - 批量删除(服务用户): {prefix} del all
        - 批量删除(管理员): {prefix} del all [-g <服务用户id|all>]
        - 启用：{prefix} enable <task_id>
        - 禁用：{prefix} disable <task_id>
        - 列表：{prefix} list
        - 更新消息内容：{prefix} update <task_id> message <new_message>
        - 更新时间（每日固定）：{prefix} update <task_id> time <HH:MM>
        - 更新随机范围：{prefix} update <task_id> random <R>
        说明：<message> 若包含空格，请尽量避免；如确需支持，可后续扩展引号解析。
        """
        if self.scheduler is None:
            self._send_command_reply(chat, "[命令失败] 未注入调度器，无法管理任务。请在初始化时将 scheduler 传入 MessageListener。", is_urgent=True)
            return True

        try:
            parts = content.split()
            # 基础校验
            if len(parts) < 2 or not parts[0].startswith(self.command_prefix):
                return False

            sub = parts[1].lower()

            # 内部工具：前缀化与解析内部ID
            def _with_creator_prefix(raw_task_id: str, creator_name: str) -> str:
                if not creator_name:
                    return raw_task_id
                prefix = f"{creator_name}__"
                return raw_task_id if raw_task_id.startswith(prefix) else prefix + raw_task_id

            def _resolve_internal_id(visible_id: str, creator_name: str) -> str:
                if creator_name is not None:
                    candidate = _with_creator_prefix(visible_id, creator_name)
                else:
                    candidate = visible_id
                try:
                    if self.scheduler is not None:
                        with self.scheduler.lock:
                            if candidate in self.scheduler.tasks:
                                return candidate
                            if visible_id in self.scheduler.tasks:
                                return visible_id
                except Exception:
                    pass
                return candidate

            if sub == 'status':
                # 显示系统状态
                chat_who = getattr(chat, 'who', None)
                sender_guess = chat_who
                is_admin_ctx = (not is_service) and (sender_guess in self.admin_users)
                
                if not is_admin_ctx:
                    self._send_command_reply(chat, "[权限不足] 仅管理员可查看系统状态", is_urgent=True)
                    return True
                
                try:
                    status_lines = ["📊 系统状态报告"]
                    
                    # 发送队列状态
                    if self.send_queue:
                        queue_status = self.send_queue.get_queue_status()
                        status_lines.extend([
                            "",
                            "🚀 发送队列状态:",
                            f"  - 队列大小: {queue_status['queue_size']}/{queue_status['max_queue_size']}",
                            f"  - 峰值队列大小: {queue_status['queue_size_peak']}",
                            f"  - 运行状态: {'✅运行中' if queue_status['is_running'] else '❌已停止'}",
                            f"  - 工作线程: {'✅活跃' if queue_status['worker_alive'] else '❌失活'}",
                            f"  - 最近激活用户: {queue_status.get('last_active_user', 'None')}",
                            "",
                            "📈 发送统计:",
                            f"  - 总发送: {queue_status['total_sent']} 条",
                            f"  - 总失败: {queue_status['total_failed']} 条",
                            f"  - 总重试: {queue_status['total_retries']} 次",
                            f"  - 成功率: {queue_status['success_rate']}%",
                            f"  - 平均发送时间: {queue_status['avg_send_time']}s",
                            f"  - P95发送时间: {queue_status['p95_send_time']}s",
                            f"  - P99发送时间: {queue_status['p99_send_time']}s",
                            f"  - 运行时长: {queue_status['runtime_minutes']} 分钟"
                        ])
                    else:
                        status_lines.append("\n⚠️ 发送队列未启用")
                    
                    # 调度器状态
                    with self.scheduler.lock:
                        total_tasks = len(self.scheduler.tasks)
                        enabled_tasks = sum(1 for t in self.scheduler.tasks.values() if t.get('enabled', True))
                    
                    status_lines.extend([
                        "",
                        "⏰ 定时任务状态:",
                        f"  - 总任务数: {total_tasks}",
                        f"  - 启用任务: {enabled_tasks}",
                        f"  - 调度器状态: {'✅运行中' if self.scheduler.running else '❌已停止'}"
                    ])
                    
                    # 监听器状态
                    with self.lock:
                        total_rules = len(self.listen_rules)
                        enabled_rules = sum(1 for r in self.listen_rules.values() if r.get('enabled', True))
                    
                    status_lines.extend([
                        "",
                        "👂 监听规则状态:",
                        f"  - 总规则数: {total_rules}",
                        f"  - 启用规则: {enabled_rules}",
                        f"  - 监听状态: {'✅运行中' if self.is_listening else '❌已停止'}"
                    ])
                    
                    # 数据库状态
                    if self.db:
                        try:
                            db_stats = self.db.get_database_stats()
                            status_lines.extend([
                                "",
                                "💾 数据库状态:",
                                f"  - 任务记录: {db_stats.get('total_tasks', 0)} (启用: {db_stats.get('enabled_tasks', 0)})",
                                f"  - 规则记录: {db_stats.get('total_rules', 0)} (启用: {db_stats.get('enabled_rules', 0)})",
                                f"  - 执行日志: {db_stats.get('total_logs', 0)} 条"
                            ])
                        except Exception as e:
                            status_lines.append(f"\n⚠️ 数据库状态获取失败: {e}")
                    
                    status_text = "\n".join(status_lines)
                    self._send_command_reply(chat, status_text)
                    return True
                except Exception as e:
                    self._send_command_reply(chat, f"[错误] 获取系统状态失败: {e}", is_urgent=True)
                    return True

            if sub in ('help', '?'):
                chat_who = getattr(chat, 'who', None)
                sender_guess = chat_who
                is_admin_ctx = (not is_service) and (sender_guess in self.admin_users)
                is_service_ctx = is_service or (sender_guess in self.service_users)

                if is_service_ctx and not is_admin_ctx:
                    sp = self.service_command_prefix
                    help_lines = [
                        "[服务用户任务管理帮助]",
                        f"前缀: {sp}",
                        "",
                        f"- 列表: {sp} list",
                        f"- 新增(每日 固定/随机): {sp} add daily <task_id> <HH:MM［±R］> <message> ［-exp <天数|permanent>］",
                        f"- 新增(每周 固定/随机): {sp} add weekly <task_id> <weekday> <HH:MM［±R］> <message> ［-exp <天数|permanent>］",
                        f"- 新增(每日 时间段): {sp} add range daily <task_id> <HH:MM-HH:MM> <message> ［-exp <天数|permanent>］",
                        f"- 新增(每周 时间段): {sp} add range weekly <task_id> <weekday> <HH:MM-HH:MM> <message> ［-exp <天数|permanent>］",
                        f"- 删除: {sp} del <task_id>",
                        f"- 批量删除: {sp} del all",
                        f"- 启用/禁用: {sp} enable <task_id> | {sp} disable <task_id>",
                        f"- 更新内容: {sp} update <task_id> message <new_message>",
                        f"- 更新时间: {sp} update <task_id> time <HH:MM>",
                        f"- 更新随机范围: {sp} update <task_id> random <R>",
                        "",
                        "说明:",
                        '- 服务用户仅能管理"发给自己"的任务，且可在新增时省略人称',
                        "- weekday: 0=周一, 6=周日；随机写法支持 HH:MM±R 或 HH:MM+-R",
                        "- <message> 建议不含空格(当前实现未做引号解析)",
                        "- -exp 省略时: 管理员默认为永久，服务用户默认为30天"
                    ]
                    self._send_command_reply(chat, "\n".join(help_lines))
                    return True
                else:
                    help_lines = [
                        "[任务管理帮助]",
                        f"前缀: {self.command_prefix}",
                        "",
                        "- 列表: {prefix} list",
                        "- 状态: {prefix} status (仅管理员)",
                        "- 新增(每日 固定/随机): {prefix} add daily <task_id> <user> <HH:MM［±R］> <message> [-exp <天数|permanent>]",
                        "- 新增(每周 固定/随机): {prefix} add weekly <task_id> <user> <weekday> <HH:MM［±R］> <message> [-exp <天数|permanent>]",
                        "- 新增(每日 时间段): {prefix} add range daily <task_id> <user> <HH:MM-HH:MM> <message> [-exp <天数|permanent>]",
                        "- 新增(每周 时间段): {prefix} add range weekly <task_id> <user> <weekday> <HH:MM-HH:MM> <message> [-exp <天数|permanent>]",
                        "- 删除: {prefix} del <task_id>",
                        "- 批量删除(服务用户): {prefix} del all",
                        "- 批量删除(管理员): {prefix} del all [-g <服务用户id|all>]",
                        "- 启用/禁用: {prefix} enable <task_id> | {prefix} disable <task_id>",
                        "- 更新消息内容: {prefix} update <task_id> message <new_message>",
                        "- 更新时间(固定): {prefix} update <task_id> time <HH:MM>",
                        "- 更新随机范围: {prefix} update <task_id> random <R>",
                        "",
                        "说明:",
                        "- weekday: 0=周一, 6=周日",
                        "- 随机写法支持: HH:MM±R 或 HH:MM+-R",
                        "- <message> 建议不含空格(当前实现未做引号解析)",
                        "- 管理员可为个人或群聊名称, 仅管理员上下文的消息才会触发命令",
                        "- 服务用户: 使用服务前缀执行 del all 可删除自己设置的所有任务",
                        "- status命令显示发送队列、任务调度、监听等系统状态信息",
                        "- -exp 省略时: 管理员默认为永久，服务用户默认为30天"
                    ]
                    msg_text = "\n".join(help_lines).replace("{prefix}", self.command_prefix)
                    self._send_command_reply(chat, msg_text)
                    return True

            if sub == 'list':
                try:
                    # 身份识别（尽可能从消息与会话两个来源）
                    chat_who = getattr(chat, 'who', None)
                    sender_guess = chat_who  # 简化：优先使用chat.who
                    is_admin_ctx = (not is_service) and (sender_guess in self.admin_users)
                    is_service_ctx = is_service or (sender_guess in self.service_users)

                    if is_admin_ctx:
                        overview = self.scheduler.get_tasks_overview_text()
                    elif is_service_ctx:
                        if sender_guess is not None:
                            overview = self.scheduler.get_tasks_overview_text_for_user(sender_guess)
                        else:
                            self._send_command_reply(chat, "[错误] 无法确定用户身份", is_urgent=True)
                            return True
                    else:
                        # 非授权用户，无权限查看
                        self._send_command_reply(chat, "[权限不足] 仅管理员或服务用户可查看任务列表", is_urgent=True)
                        return True
                    # 微信单条消息有长度限制，做简单分页
                    max_len = 1800
                    if len(overview) <= max_len:
                        self._send_command_reply(chat, overview)
                    else:
                        parts = []
                        buf = []
                        total = 0
                        for line in overview.split('\n'):
                            if total + len(line) + 1 > max_len:
                                parts.append('\n'.join(buf))
                                buf = [line]
                                total = len(line)
                            else:
                                buf.append(line)
                                total += len(line) + 1
                        if buf:
                            parts.append('\n'.join(buf))
                        for i, part in enumerate(parts, 1):
                            self._send_command_reply(chat, f"(第{i}/{len(parts)}段)\n" + part)
                    return True
                except Exception as e:
                    self._send_command_reply(chat, f"[FAIL] 发送任务列表失败: {e}", is_urgent=True)
                    return True

            if sub == 'del' and len(parts) >= 3:
                chat_who = getattr(chat, 'who', None)
                sender_guess = chat_who
                is_admin_ctx = (not is_service) and (sender_guess in self.admin_users)
                is_service_ctx = is_service or (sender_guess in self.service_users)
                target_token = parts[2]
                if not (is_admin_ctx or is_service_ctx):
                    self._send_command_reply(chat, "[权限不足] 仅管理员或服务用户可删除任务", is_urgent=True)
                    return True

                # 批量删除：del all
                if target_token.lower() == 'all':
                    if is_service_ctx and not is_admin_ctx:
                        # 服务用户删除自己创建的所有任务
                        deleted, _ = self.scheduler.remove_tasks_by_filter(
                            created_role='service', created_by=sender_guess
                        )
                        self._send_command_reply(chat, f"[OK] 已删除 {deleted} 个由你创建的任务")
                        return True
                    else:
                        # 管理员：支持 -g <服务用户id|all>
                        target_users_param = None
                        if '-g' in parts:
                            try:
                                g_idx = parts.index('-g')
                                g_value = parts[g_idx + 1]
                                if g_value.lower() == 'all':
                                    target_users_param = list(self.service_users)
                                else:
                                    target_users_param = [g_value]
                            except Exception:
                                self._send_command_reply(chat, "[错误] 用法: del all -g <服务用户id|all>", is_urgent=True)
                                return True
                        if target_users_param is not None:
                            deleted, _ = self.scheduler.remove_tasks_by_filter(
                                target_users=target_users_param
                            )
                            self._send_command_reply(chat, f"[OK] 已删除 {deleted} 个指向目标用户的任务")
                            return True
                        else:
                            # 无 -g：删除所有由管理员创建的任务
                            deleted, _ = self.scheduler.remove_tasks_by_filter(
                                created_role='admin'
                            )
                            self._send_command_reply(chat, f"[OK] 已删除 {deleted} 个由管理员创建的任务")
                            return True

                # 单个删除：del <task_id>
                if sender_guess is not None:
                    internal_id = _resolve_internal_id(target_token, sender_guess)
                else:
                    internal_id = target_token
                if is_service_ctx and not is_admin_ctx:
                    with self.scheduler.lock:
                        t = self.scheduler.tasks.get(internal_id)
                        if not t or t.get('target_user') != sender_guess:
                            chat.SendMsg("[权限不足] 服务用户只能管理发给自己的任务")
                            return True
                ok = self.scheduler.remove_task(internal_id)
                chat.SendMsg(f"[{ 'OK' if ok else 'FAIL' }] 删除任务 {target_token}")
                return True

            if sub in ('enable', 'disable') and len(parts) >= 3:
                chat_who = getattr(chat, 'who', None)
                sender_guess = chat_who
                is_admin_ctx = (not is_service) and (sender_guess in self.admin_users)
                is_service_ctx = is_service or (sender_guess in self.service_users)
                visible_id = parts[2]
                if sender_guess is not None:
                    internal_id = _resolve_internal_id(visible_id, sender_guess)
                else:
                    internal_id = visible_id
                if not (is_admin_ctx or is_service_ctx):
                    chat.SendMsg("[权限不足] 仅管理员或服务用户可启用/禁用任务")
                    return True
                if is_service_ctx and not is_admin_ctx:
                    with self.scheduler.lock:
                        t = self.scheduler.tasks.get(internal_id)
                        if not t or t.get('target_user') != sender_guess:
                            chat.SendMsg("[权限不足] 服务用户只能管理发给自己的任务")
                            return True
                if sub == 'enable':
                    by_role = 'service' if (is_service_ctx and not is_admin_ctx) else ('admin' if is_admin_ctx else None)
                    ok = self.scheduler.enable_task(internal_id, by_role=by_role)
                else:
                    ok = self.scheduler.disable_task(internal_id)
                chat.SendMsg(f"[{'OK' if ok else 'FAIL'}] {sub} {visible_id}")
                return True

            if sub == 'add':
                # 格式1：{prefix} add daily <task_id> <user> <HH:MM[±R]> <message>
                # 格式2：{prefix} add weekly <task_id> <user> <weekday> <HH:MM[±R]> <message>
                # 格式3：{prefix} add range daily <task_id> <user> <HH:MM-HH:MM> <message>
                # 格式4：{prefix} add range weekly <task_id> <user> <weekday> <HH:MM-HH:MM> <message>
                if len(parts) < 6:
                    chat.SendMsg(f"[用法] {self.command_prefix} add daily <id> <user> <HH:MM［±R］> <message> | weekly <id> <user> <weekday> <HH:MM［±R］> <message> | range daily/weekly ...")
                    return True

                idx = 2
                is_range = False
                if parts[idx].lower() == 'range':
                    is_range = True
                    idx += 1

                kind = parts[idx].lower(); idx += 1  # daily | weekly
                if kind not in ('daily', 'weekly'):
                    chat.SendMsg("[错误] 任务类型应为 daily 或 weekly")
                    return True

                visible_task_id = parts[idx]; idx += 1
                # 角色识别
                chat_who = getattr(chat, 'who', None)
                sender_guess = chat_who
                is_admin_ctx = (not is_service) and (sender_guess in self.admin_users)
                is_service_ctx = is_service or (sender_guess in self.service_users)

                # 服务用户可省略 <user>，默认等于本人；若提供则必须等于本人
                def _looks_time_token(s: str) -> bool:
                    return ':' in s
                def _looks_timerange_token(s: str) -> bool:
                    if '-' not in s:
                        return False
                    a, b = s.split('-', 1)
                    return ':' in a and ':' in b
                def _is_weekday_token(s: str) -> bool:
                    return s.isdigit() and 0 <= int(s) <= 6

                user = None
                if is_service_ctx and not is_admin_ctx:
                    if idx >= len(parts):
                        chat.SendMsg("[错误] 缺少时间参数")
                        return True
                    probe = parts[idx]
                    if is_range:
                        if kind == 'weekly':
                            if _is_weekday_token(probe):
                                user = sender_guess  # 省略 user
                            else:
                                user = parts[idx]; idx += 1
                                if user != sender_guess:
                                    chat.SendMsg("[权限不足] 服务用户只能新增向自己发送的任务")
                                    return True
                        else:  # daily + range
                            if _looks_timerange_token(probe):
                                user = sender_guess  # 省略 user
                            else:
                                user = parts[idx]; idx += 1
                                if user != sender_guess:
                                    chat.SendMsg("[权限不足] 服务用户只能新增向自己发送的任务")
                                    return True
                    else:
                        if kind == 'weekly':
                            if _is_weekday_token(probe):
                                user = sender_guess
                            else:
                                user = parts[idx]; idx += 1
                                if user != sender_guess:
                                    chat.SendMsg("[权限不足] 服务用户只能新增向自己发送的任务")
                                    return True
                        else:  # daily + fixed/random
                            if _looks_time_token(probe):
                                user = sender_guess
                            else:
                                user = parts[idx]; idx += 1
                                if user != sender_guess:
                                    chat.SendMsg("[权限不足] 服务用户只能新增向自己发送的任务")
                                    return True
                else:
                    # 管理员或普通（普通稍后会因无权限被拦截），要求显式 user
                    user = parts[idx]; idx += 1
                chat_who = getattr(chat, 'who', None)
                sender_guess = chat_who
                is_admin_ctx = sender_guess in self.admin_users
                is_service_ctx = sender_guess in self.service_users
                if is_service_ctx and not is_admin_ctx:
                    if user != sender_guess:
                        chat.SendMsg("[权限不足] 服务用户只能新增向自己发送的任务")
                        return True

                weekday = None
                if kind == 'weekly' and is_range:
                    # range weekly 需要 weekday
                    weekday = int(parts[idx]); idx += 1
                    time_token = parts[idx]; idx += 1  # HH:MM-HH:MM
                elif kind == 'weekly' and not is_range:
                    weekday = int(parts[idx]); idx += 1
                    time_token = parts[idx]; idx += 1  # HH:MM 或 HH:MM±R
                else:
                    # daily
                    time_token = parts[idx]; idx += 1

                # 解析可选 -exp <days|permanent>
                expire_days = None
                if idx < len(parts) and '-exp' in parts[idx:]:
                    try:
                        e_idx = parts.index('-exp', idx)
                        if e_idx + 1 < len(parts):
                            val = parts[e_idx + 1]
                            if val.lower() in ('permanent', 'perm', 'infinite', 'forever'):
                                expire_days = None
                            else:
                                expire_days = int(val)
                                if expire_days <= 0:
                                    expire_days = None
                            parts.pop(e_idx + 1)
                            parts.pop(e_idx)
                    except Exception:
                        pass

                # message 剩余部分直接拼接（为简单起见，仍建议不含空格）
                msg_text = ' '.join(parts[idx:]) if idx < len(parts) else ''
                if not msg_text:
                    chat.SendMsg("[错误] 缺少 message 内容")
                    return True

                # 解析时间 token
                def parse_hm(s: str):
                    h, m = s.split(':'); return int(h), int(m)

                if sender_guess is not None:
                    internal_task_id = _with_creator_prefix(visible_task_id, sender_guess)
                else:
                    internal_task_id = visible_task_id
                if is_range:
                    if '-' not in time_token:
                        chat.SendMsg("[错误] 时间段需形如 HH:MM-HH:MM")
                        return True
                    start_str, end_str = time_token.split('-')
                    sh, sm = parse_hm(start_str)
                    eh, em = parse_hm(end_str)
                    creator_role = 'admin' if is_admin_ctx else ('service' if is_service_ctx else 'admin')
                    creator_by = sender_guess
                    if kind == 'daily':
                        if user is not None:
                            ok = self.scheduler.add_random_range_task(internal_task_id, user, sh, sm, eh, em, msg_text, task_type='daily', created_by=creator_by, created_role=creator_role, expire_days=expire_days)
                        else:
                            chat.SendMsg("[错误] 缺少目标用户参数")
                            return True
                    else:
                        if user is not None and weekday is not None:
                            ok = self.scheduler.add_random_range_task(internal_task_id, user, sh, sm, eh, em, msg_text, task_type='weekly', weekday=weekday, created_by=creator_by, created_role=creator_role, expire_days=expire_days)
                        else:
                            chat.SendMsg("[错误] 缺少目标用户或星期参数")
                            return True
                    chat.SendMsg(f"[{'OK' if ok else 'FAIL'}] 新增{kind}范围任务 {visible_task_id}")
                    return True
                else:
                    # 固定时间或±随机
                    random_range = None
                    if '±' in time_token or '+-' in time_token:
                        # 支持两种写法：19:30±30 或 19:30+-30
                        if '±' in time_token:
                            base, rng = time_token.split('±')
                        else:
                            base, rng = time_token.split('+-')
                        hour, minute = parse_hm(base)
                        random_range = int(rng)
                    else:
                        hour, minute = parse_hm(time_token)

                    creator_role = 'admin' if is_admin_ctx else ('service' if is_service_ctx else 'admin')
                    creator_by = sender_guess
                    if kind == 'daily':
                        if user is not None:
                            self.scheduler.add_daily_task(internal_task_id, user, hour, minute, msg_text, exact=True, random_range_minutes=random_range, created_by=creator_by, created_role=creator_role, expire_days=expire_days)
                        else:
                            chat.SendMsg("[错误] 缺少目标用户参数")
                            return True
                    else:
                        if user is not None and weekday is not None:
                            self.scheduler.add_weekly_task(internal_task_id, user, weekday, hour, minute, msg_text, exact=True, random_range_minutes=random_range, created_by=creator_by, created_role=creator_role, expire_days=expire_days)
                        else:
                            chat.SendMsg("[错误] 缺少目标用户或星期参数")
                            return True
                    chat.SendMsg(f"[OK] 新增{kind}任务 {visible_task_id}")
                    return True

            if sub == 'update' and len(parts) >= 5:
                chat_who = getattr(chat, 'who', None)
                sender_guess = chat_who
                is_admin_ctx = (not is_service) and (sender_guess in self.admin_users)
                is_service_ctx = is_service or (sender_guess in self.service_users)
                visible_id = parts[2]
                if sender_guess is not None:
                    internal_id = _resolve_internal_id(visible_id, sender_guess)
                else:
                    internal_id = visible_id
                field = parts[3].lower()
                value = ' '.join(parts[4:])

                if self.scheduler is not None:
                    with self.scheduler.lock:
                        if internal_id not in self.scheduler.tasks:
                            chat.SendMsg(f"[错误] 未找到任务 {visible_id}")
                            return True
                        task = self.scheduler.tasks[internal_id]
                        if is_service_ctx and not is_admin_ctx:
                            if task.get('target_user') != sender_guess:
                                chat.SendMsg("[权限不足] 服务用户只能管理发给自己的任务")
                                return True

                        if field == 'message':
                            task['message'] = value
                        elif field == 'time' and not task.get('is_range_task'):
                            h, m = map(int, value.split(':'))
                            task['hour'], task['minute'] = h, m
                        elif field == 'random':
                            task['random_range_minutes'] = int(value)
                        else:
                            chat.SendMsg("[错误] 不支持的字段或与任务类型不匹配")
                            return True

                        # 持久化
                        if self.db is not None:
                            data = task.copy(); data['task_id'] = internal_id
                            self.db.save_scheduled_task(data)
                else:
                    chat.SendMsg("[错误] 调度器未初始化")
                    return True

                chat.SendMsg(f"[OK] 已更新任务 {visible_id} 的 {field}")
                return True

            # 未识别
            chat.SendMsg(f"[用法] {self.command_prefix} list | {self.command_prefix} add ... | {self.command_prefix} del <id> | {self.command_prefix} enable/disable <id> | {self.command_prefix} update <id> <field> <value>")
            return True

        except Exception as e:
            chat.SendMsg(f"[命令异常] {e}")
            return True

        return False

    def _is_admin_context(self, msg, chat) -> bool:
        """判断消息是否来自管理员上下文：
        - 个人聊天：msg.sender 在管理员列表中
        - 群聊：chat.who（群名）在管理员列表中
        """
        try:
            sender = getattr(msg, 'sender', None)
            chat_who = getattr(chat, 'who', None)
            return (sender in self.admin_users) or (chat_who in self.admin_users)
        except Exception:
            return False

