import queue
import threading
import time
import logging
import traceback
from dataclasses import dataclass, field
from typing import Optional, Callable, Dict, Any, List, Tuple
from enum import Enum
from datetime import datetime, timedelta
from wxauto import WeChat


class MessagePriority(Enum):
    """消息优先级枚举"""
    HIGH = 1      # 高优先级（管理员命令回复等）
    NORMAL = 2    # 普通优先级（定时任务等）
    LOW = 3       # 低优先级（批量任务等）


class MessageType(Enum):
    """消息类型枚举"""
    TEXT = "text"
    FILE = "file"
    IMAGE = "image"
    CHAT_ACTIVATE = "chat_activate"  # 纯激活聊天窗口


@dataclass
class SendTask:
    """发送任务数据结构"""
    task_id: str
    message_type: MessageType
    target_user: str
    content: str = ""
    file_path: str = ""
    exact_match: bool = True
    priority: MessagePriority = MessagePriority.NORMAL
    max_retries: int = 3
    timeout_seconds: int = 10
    callback: Optional[Callable[[bool, str, str], None]] = None  # (success, error_msg, task_id)
    metadata: Dict[str, Any] = field(default_factory=dict)
    
    # 内部状态字段
    created_at: datetime = field(default_factory=datetime.now)
    attempt_count: int = 0
    last_error: str = ""
    
    def __lt__(self, other):
        """支持优先级队列比较"""
        if not isinstance(other, SendTask):
            return NotImplemented
        return self.priority.value < other.priority.value


class SendQueueStats:
    """发送队列统计信息"""
    def __init__(self):
        self.lock = threading.Lock()
        self.reset_stats()
    
    def reset_stats(self):
        """重置统计信息"""
        with self.lock:
            self.total_sent = 0
            self.total_failed = 0
            self.total_retries = 0
            self.queue_size_peak = 0
            self.avg_send_time = 0.0
            self.send_times: List[float] = []
            self.last_reset_time = datetime.now()
    
    def record_send(self, duration: float, success: bool, retries: int = 0):
        """记录发送结果"""
        with self.lock:
            if success:
                self.total_sent += 1
            else:
                self.total_failed += 1
            
            self.total_retries += retries
            self.send_times.append(duration)
            
            # 保持最近1000次的发送时间用于计算平均值
            if len(self.send_times) > 1000:
                self.send_times = self.send_times[-1000:]
            
            if self.send_times:
                self.avg_send_time = sum(self.send_times) / len(self.send_times)
    
    def update_queue_size(self, size: int):
        """更新队列大小峰值"""
        with self.lock:
            if size > self.queue_size_peak:
                self.queue_size_peak = size
    
    def get_stats_dict(self) -> Dict[str, Any]:
        """获取统计信息字典"""
        with self.lock:
            total_processed = self.total_sent + self.total_failed
            success_rate = (self.total_sent / total_processed * 100) if total_processed > 0 else 0
            
            # 计算百分位数
            p95_time = 0.0
            p99_time = 0.0
            if self.send_times:
                sorted_times = sorted(self.send_times)
                p95_idx = int(len(sorted_times) * 0.95)
                p99_idx = int(len(sorted_times) * 0.99)
                p95_time = sorted_times[p95_idx] if p95_idx < len(sorted_times) else sorted_times[-1]
                p99_time = sorted_times[p99_idx] if p99_idx < len(sorted_times) else sorted_times[-1]
            
            runtime = datetime.now() - self.last_reset_time
            
            return {
                'total_sent': self.total_sent,
                'total_failed': self.total_failed,
                'total_retries': self.total_retries,
                'success_rate': round(success_rate, 2),
                'avg_send_time': round(self.avg_send_time, 3),
                'p95_send_time': round(p95_time, 3),
                'p99_send_time': round(p99_time, 3),
                'queue_size_peak': self.queue_size_peak,
                'runtime_minutes': round(runtime.total_seconds() / 60, 2)
            }


class SendQueueService:
    """发送队列服务 - 统一管理所有微信发送操作"""
    
    def __init__(self, wechat_instance: WeChat, max_queue_size: int = 1000, 
                 worker_thread_name: str = "SendQueueWorker"):
        """
        初始化发送队列服务
        
        Args:
            wechat_instance: WeChat实例
            max_queue_size: 最大队列大小
            worker_thread_name: 工作线程名称
        """
        self.wx = wechat_instance
        self.max_queue_size = max_queue_size
        self.thread_name = worker_thread_name
        
        # 使用优先级队列
        self.send_queue = queue.PriorityQueue(maxsize=max_queue_size)
        self.running = False
        self.worker_thread: Optional[threading.Thread] = None
        
        # 统计信息
        self.stats = SendQueueStats()
        
        # 日志配置
        self.logger = logging.getLogger(f"SendQueue.{worker_thread_name}")
        if not self.logger.handlers:
            handler = logging.StreamHandler()
            formatter = logging.Formatter(
                '[%(asctime)s] [%(name)s] [%(levelname)s] %(message)s',
                datefmt='%H:%M:%S'
            )
            handler.setFormatter(formatter)
            self.logger.addHandler(handler)
            self.logger.setLevel(logging.INFO)
        
        # 活跃窗口缓存（优化连续发送到同一用户的性能）
        self.last_active_user: Optional[str] = None
        self.last_activate_time: Optional[datetime] = None
        self.activate_cache_timeout = 30  # 秒
    
    def start(self) -> bool:
        """启动发送队列服务"""
        if self.running:
            self.logger.warning("发送队列服务已在运行中")
            return False
        
        self.running = True
        self.worker_thread = threading.Thread(
            target=self._worker_loop, 
            name=self.thread_name,
            daemon=True
        )
        self.worker_thread.start()
        self.logger.info(f"发送队列服务已启动 - 最大队列大小: {self.max_queue_size}")
        return True
    
    def stop(self, timeout: float = 5.0) -> bool:
        """停止发送队列服务"""
        if not self.running:
            return True
        
        self.logger.info("正在停止发送队列服务...")
        self.running = False
        
        # 发送停止信号
        try:
            stop_task = SendTask(
                task_id="__STOP__",
                message_type=MessageType.TEXT,
                target_user="",
                priority=MessagePriority.HIGH
            )
            self.send_queue.put_nowait(stop_task)
        except queue.Full:
            pass
        
        # 等待工作线程结束
        if self.worker_thread and self.worker_thread.is_alive():
            self.worker_thread.join(timeout=timeout)
            
        stopped_cleanly = not (self.worker_thread and self.worker_thread.is_alive())
        if stopped_cleanly:
            self.logger.info("发送队列服务已停止")
        else:
            self.logger.warning(f"发送队列服务未能在{timeout}秒内正常停止")
        
        return stopped_cleanly
    
    def send_text(self, task_id: str, target_user: str, message: str, 
                  exact_match: bool = True, priority: MessagePriority = MessagePriority.NORMAL,
                  callback: Optional[Callable[[bool, str, str], None]] = None,
                  timeout_seconds: int = 10, max_retries: int = 3,
                  metadata: Optional[Dict[str, Any]] = None) -> bool:
        """
        发送文本消息（异步）
        
        Args:
            task_id: 任务ID（用于日志和回调识别）
            target_user: 目标用户
            message: 消息内容
            exact_match: 是否精确匹配用户名
            priority: 消息优先级
            callback: 完成回调函数(success, error_msg, task_id)
            timeout_seconds: 单次发送超时时间
            max_retries: 最大重试次数
            metadata: 附加元数据
            
        Returns:
            bool: 是否成功加入队列
        """
        task = SendTask(
            task_id=task_id,
            message_type=MessageType.TEXT,
            target_user=target_user,
            content=message,
            exact_match=exact_match,
            priority=priority,
            max_retries=max_retries,
            timeout_seconds=timeout_seconds,
            callback=callback,
            metadata=metadata or {}
        )
        
        return self._enqueue_task(task)

    def send_file(self, task_id: str, target_user: str, file_path: str,
                  exact_match: bool = True, priority: MessagePriority = MessagePriority.NORMAL,
                  callback: Optional[Callable[[bool, str, str], None]] = None,
                  timeout_seconds: int = 15, max_retries: int = 2,
                  metadata: Optional[Dict[str, Any]] = None) -> bool:
        """发送文件（异步）。file_path 必须是服务器本地可访问的绝对路径或相对路径。"""
        task = SendTask(
            task_id=task_id,
            message_type=MessageType.FILE,
            target_user=target_user,
            file_path=file_path,
            exact_match=exact_match,
            priority=priority,
            max_retries=max_retries,
            timeout_seconds=timeout_seconds,
            callback=callback,
            metadata=metadata or {}
        )
        return self._enqueue_task(task)
    
    def activate_chat(self, task_id: str, target_user: str, 
                     priority: MessagePriority = MessagePriority.HIGH,
                     callback: Optional[Callable[[bool, str, str], None]] = None) -> bool:
        """
        激活聊天窗口（异步）
        
        Args:
            task_id: 任务ID
            target_user: 目标用户
            priority: 优先级
            callback: 完成回调函数
            
        Returns:
            bool: 是否成功加入队列
        """
        task = SendTask(
            task_id=task_id,
            message_type=MessageType.CHAT_ACTIVATE,
            target_user=target_user,
            priority=priority,
            max_retries=2,
            timeout_seconds=5,
            callback=callback
        )
        
        return self._enqueue_task(task)
    
    def _enqueue_task(self, task: SendTask) -> bool:
        """将任务加入队列"""
        try:
            self.send_queue.put_nowait(task)
            current_size = self.send_queue.qsize()
            self.stats.update_queue_size(current_size)
            
            if current_size > self.max_queue_size * 0.8:
                self.logger.warning(f"发送队列接近满载: {current_size}/{self.max_queue_size}")
            
            return True
        except queue.Full:
            self.logger.error(f"发送队列已满，丢弃任务: {task.task_id}")
            if task.callback:
                try:
                    task.callback(False, "队列已满", task.task_id)
                except Exception as e:
                    self.logger.error(f"执行回调函数失败: {e}")
            return False
    
    def _worker_loop(self):
        """工作线程主循环"""
        self.logger.info("发送队列工作线程已启动")
        
        while self.running:
            try:
                # 获取任务（阻塞，超时1秒）
                try:
                    task = self.send_queue.get(timeout=1.0)
                except queue.Empty:
                    continue
                
                # 检查停止信号
                if task.task_id == "__STOP__":
                    break
                
                # 执行任务
                self._execute_task(task)
                
            except Exception as e:
                self.logger.error(f"工作线程异常: {e}\n{traceback.format_exc()}")
                time.sleep(0.1)  # 短暂等待避免快速循环
        
        self.logger.info("发送队列工作线程已退出")
    
    def _execute_task(self, task: SendTask):
        """执行单个发送任务"""
        start_time = time.time()
        success = False
        final_error = ""
        
        for attempt in range(task.max_retries + 1):
            task.attempt_count = attempt + 1
            
            try:
                if task.message_type == MessageType.TEXT:
                    success, error = self._send_text_impl(task)
                elif task.message_type == MessageType.CHAT_ACTIVATE:
                    success, error = self._activate_chat_impl(task)
                elif task.message_type == MessageType.FILE:
                    success, error = self._send_file_impl(task)
                else:
                    success, error = False, f"不支持的消息类型: {task.message_type}"
                
                if success:
                    break
                else:
                    task.last_error = error
                    final_error = error
                    
                    if attempt < task.max_retries:
                        # 指数退避重试
                        wait_time = min(2 ** attempt * 0.5, 5.0)
                        self.logger.debug(f"任务 {task.task_id} 第{attempt+1}次失败，{wait_time:.1f}秒后重试: {error}")
                        time.sleep(wait_time)
                    else:
                        self.logger.error(f"任务 {task.task_id} 重试{task.max_retries}次后仍失败: {error}")
                        
            except Exception as e:
                error = f"执行异常: {e}"
                task.last_error = error
                final_error = error
                self.logger.error(f"任务 {task.task_id} 执行异常: {e}\n{traceback.format_exc()}")
                
                if attempt < task.max_retries:
                    time.sleep(1.0)
        
        # 记录统计信息
        duration = time.time() - start_time
        self.stats.record_send(duration, success, task.attempt_count - 1)
        
        # 执行回调
        if task.callback:
            try:
                task.callback(success, final_error if not success else "", task.task_id)
            except Exception as e:
                self.logger.error(f"执行回调函数失败: {e}")
        
        # 日志记录
        if success:
            self.logger.info(f"✅ 任务 {task.task_id} 发送成功 ({duration:.2f}s, {task.attempt_count}次尝试)")
        else:
            self.logger.error(f"❌ 任务 {task.task_id} 发送失败: {final_error}")
    
    def _send_text_impl(self, task: SendTask) -> Tuple[bool, str]:
        """实现文本发送逻辑"""
        try:
            # 激活聊天窗口
            activated = self._activate_chat_safely(task.target_user)
            if not activated:
                return False, "无法激活聊天窗口"
            
            # 发送消息
            try:
                resp = self.wx.SendMsg(task.content, who=task.target_user, exact=task.exact_match)
                ok = getattr(resp, 'success', True)
                error_msg = getattr(resp, 'message', '') if not ok else ''
                
                if ok:
                    return True, ""
                elif task.exact_match:
                    # 回退到非精确匹配
                    self.logger.debug(f"精确匹配失败，尝试非精确匹配: {task.target_user}")
                    resp2 = self.wx.SendMsg(task.content, who=task.target_user, exact=False)
                    ok2 = getattr(resp2, 'success', True)
                    if ok2:
                        return True, ""
                    error_msg = getattr(resp2, 'message', '') or error_msg
                
                return False, error_msg or "发送失败"
                
            except Exception as e:
                # 最后尝试：在当前激活窗口直接发送
                try:
                    self.wx.SendMsg(task.content)
                    return True, ""
                except Exception as e2:
                    return False, f"发送异常: {e}, 回退发送异常: {e2}"
        
        except Exception as e:
            return False, f"发送流程异常: {e}"
    
    def _activate_chat_impl(self, task: SendTask) -> Tuple[bool, str]:
        """实现聊天激活逻辑"""
        try:
            success = self._activate_chat_safely(task.target_user)
            return success, "" if success else "激活失败"
        except Exception as e:
            return False, f"激活异常: {e}"

    def _send_file_impl(self, task: SendTask) -> Tuple[bool, str]:
        """实现文件发送逻辑。优先使用 wxauto 的 SendFiles 接口。"""
        try:
            # 激活聊天窗口
            activated = self._activate_chat_safely(task.target_user)
            if not activated:
                return False, "无法激活聊天窗口"

            # 兼容单个或多个文件的发送
            paths: List[str] = []
            if task.file_path:
                if isinstance(task.file_path, str):
                    paths = [task.file_path]
                elif isinstance(task.file_path, list):
                    paths = task.file_path
            if not paths:
                return False, "文件路径为空"

            # 优先使用 WeChat.SendFiles
            try:
                if hasattr(self.wx, 'SendFiles'):
                    resp = self.wx.SendFiles(paths, who=task.target_user, exact=task.exact_match)
                    ok = getattr(resp, 'success', True)
                    if ok:
                        return True, ""
                    return False, getattr(resp, 'message', '') or "发送文件失败"
            except Exception as e:
                last_err = str(e)
            
            # 兼容可能存在的 SendFile 单发接口
            try:
                if hasattr(self.wx, 'SendFile'):
                    for p in paths:
                        resp = self.wx.SendFile(p, who=task.target_user, exact=task.exact_match)
                        ok = getattr(resp, 'success', True)
                        if not ok:
                            return False, getattr(resp, 'message', '') or f"发送文件失败: {p}"
                    return True, ""
            except Exception as e:
                last_err = str(e)

            return False, last_err if 'last_err' in locals() else "未找到可用的发送文件接口"
        except Exception as e:
            return False, f"发送文件流程异常: {e}"
    
    def _activate_chat_safely(self, target_user: str) -> bool:
        """安全地激活聊天窗口（带缓存优化）"""
        try:
            # 检查缓存
            now = datetime.now()
            if (self.last_active_user == target_user and 
                self.last_activate_time and 
                (now - self.last_activate_time).total_seconds() < self.activate_cache_timeout):
                return True
            
            # 激活聊天窗口
            self.wx.ChatWith(target_user)
            time.sleep(0.4)
            
            # 更新缓存
            self.last_active_user = target_user
            self.last_activate_time = now
            return True
            
        except Exception:
            # 回退方案：先获取会话列表再尝试
            try:
                if hasattr(self.wx, 'GetSessionList'):
                    self.wx.GetSessionList()
                self.wx.ChatWith(target_user)
                time.sleep(0.5)
                
                self.last_active_user = target_user
                self.last_activate_time = datetime.now()
                return True
            except Exception:
                return False
    
    def get_queue_status(self) -> Dict[str, Any]:
        """获取队列状态信息"""
        stats = self.stats.get_stats_dict()
        stats.update({
            'queue_size': self.send_queue.qsize(),
            'max_queue_size': self.max_queue_size,
            'is_running': self.running,
            'worker_alive': self.worker_thread.is_alive() if self.worker_thread else False,
            'last_active_user': self.last_active_user
        })
        return stats
    
    def clear_queue(self) -> int:
        """清空队列，返回清空的任务数"""
        count = 0
        try:
            while True:
                self.send_queue.get_nowait()
                count += 1
        except queue.Empty:
            pass
        
        if count > 0:
            self.logger.warning(f"已清空队列中的 {count} 个任务")
        
        return count