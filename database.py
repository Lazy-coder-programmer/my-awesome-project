import sqlite3
import json
import threading
from datetime import datetime, date, timedelta
from typing import Dict, List, Optional, Any, Tuple
import os
import random
import string
import secrets


class DatabaseManager:
    """数据库管理器 - 负责所有数据库操作"""
    
    def __init__(self, db_path: str = "wx_auto.db"):
        """
        初始化数据库管理器
        
        Args:
            db_path (str): 数据库文件路径
        """
        self.db_path = db_path
        self.lock = threading.Lock()
        self._init_database()
    
    def _init_database(self):
        """初始化数据库表结构"""
        with self.lock:
            conn = sqlite3.connect(self.db_path)
            cursor = conn.cursor()
            
            # 启用WAL模式和性能优化
            try:
                cursor.execute('PRAGMA journal_mode=WAL')
                cursor.execute('PRAGMA synchronous=NORMAL') 
                cursor.execute('PRAGMA busy_timeout=5000')
                cursor.execute('PRAGMA cache_size=-64000')  # 64MB缓存
                print("✅ 数据库性能优化已启用 (WAL模式)")
            except Exception as e:
                print(f"⚠️ 数据库优化配置失败(可忽略): {e}")
            
            # 创建定时任务表
            cursor.execute('''
                CREATE TABLE IF NOT EXISTS scheduled_tasks (
                    task_id TEXT PRIMARY KEY,
                    task_type TEXT NOT NULL,  -- 'daily', 'weekly', 或 'specific_date'
                    target_user TEXT NOT NULL,
                    hour INTEGER,
                    minute INTEGER,
                    weekday INTEGER,  -- 0-6 (周一到周日)
                    message TEXT NOT NULL,
                    exact_match BOOLEAN DEFAULT 1,
                    random_range_minutes INTEGER,  -- 随机时间范围（分钟）
                    is_range_task BOOLEAN DEFAULT 0,  -- 是否为时间段任务
                    start_hour INTEGER,
                    start_minute INTEGER,
                    end_hour INTEGER,
                    end_minute INTEGER,
                    enabled BOOLEAN DEFAULT 1,
                    expire_at TEXT,  -- 到期日期(YYYY-MM-DD)，为空表示永久
                    specific_date TEXT,  -- 指定日期(YYYY-MM-DD)，用于specific_date类型任务
                    is_yearly_repeat BOOLEAN DEFAULT 0,  -- 是否每年重复（仅对specific_date有效）
                    last_sent_date TEXT,  -- YYYY-MM-DD 格式
                    random_send_time TEXT,  -- JSON格式存储 [hour, minute]
                    random_target_date TEXT,  -- YYYY-MM-DD 格式
                    created_by TEXT,  -- 任务创建者（用户或群名）
                    created_role TEXT,  -- 'admin' 或 'service'
                    created_at TEXT DEFAULT CURRENT_TIMESTAMP,
                    updated_at TEXT DEFAULT CURRENT_TIMESTAMP
                )
            ''')
            # 迁移：为历史数据库添加缺失的列
            try:
                cursor.execute('PRAGMA table_info(scheduled_tasks)')
                cols = [row[1] for row in cursor.fetchall()]
                if 'created_by' not in cols:
                    cursor.execute('ALTER TABLE scheduled_tasks ADD COLUMN created_by TEXT')
                if 'created_role' not in cols:
                    cursor.execute("ALTER TABLE scheduled_tasks ADD COLUMN created_role TEXT")
                if 'expire_at' not in cols:
                    cursor.execute('ALTER TABLE scheduled_tasks ADD COLUMN expire_at TEXT')
                if 'specific_date' not in cols:
                    cursor.execute('ALTER TABLE scheduled_tasks ADD COLUMN specific_date TEXT')
                if 'is_yearly_repeat' not in cols:
                    cursor.execute('ALTER TABLE scheduled_tasks ADD COLUMN is_yearly_repeat INTEGER DEFAULT 0')
            except Exception as e:
                # 忽略迁移失败以避免影响主流程，但打印提示
                print(f"⚠️ 数据库迁移检查失败(可忽略): {e}")
            
            # 创建监听规则表
            cursor.execute('''
                CREATE TABLE IF NOT EXISTS listen_rules (
                    rule_id TEXT PRIMARY KEY,
                    target_user TEXT NOT NULL,
                    trigger_content TEXT NOT NULL,
                    reply_message TEXT NOT NULL,
                    match_type TEXT DEFAULT 'exact',  -- 'exact', 'fuzzy', 'startswith', 'endswith'
                    case_sensitive BOOLEAN DEFAULT 0,
                    enabled BOOLEAN DEFAULT 1,
                    trigger_count INTEGER DEFAULT 0,
                    created_at TEXT DEFAULT CURRENT_TIMESTAMP,
                    updated_at TEXT DEFAULT CURRENT_TIMESTAMP
                )
            ''')
            
            # 创建执行日志表（用于记录任务执行历史）
            cursor.execute('''
                CREATE TABLE IF NOT EXISTS execution_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    task_type TEXT NOT NULL,  -- 'scheduled_task' 或 'listen_rule'
                    task_id TEXT NOT NULL,
                    target_user TEXT NOT NULL,
                    content TEXT NOT NULL,
                    execution_time TEXT DEFAULT CURRENT_TIMESTAMP,
                    status TEXT DEFAULT 'success',  -- 'success' 或 'failed'
                    error_message TEXT,
                    created_by TEXT,
                    created_role TEXT
                )
            ''')
            # 索引：按时间排序与按类型+时间查询
            try:
                cursor.execute('CREATE INDEX IF NOT EXISTS idx_exec_time ON execution_logs(execution_time)')
                cursor.execute('CREATE INDEX IF NOT EXISTS idx_exec_type_time ON execution_logs(task_type, execution_time)')
            except Exception:
                pass
            
            # 迁移：为 execution_logs 添加缺失列
            try:
                cursor.execute('PRAGMA table_info(execution_logs)')
                el_cols = [row[1] for row in cursor.fetchall()]
                if 'created_by' not in el_cols:
                    cursor.execute('ALTER TABLE execution_logs ADD COLUMN created_by TEXT')
                if 'created_role' not in el_cols:
                    cursor.execute('ALTER TABLE execution_logs ADD COLUMN created_role TEXT')
            except Exception as e:
                print(f"⚠️ execution_logs 列迁移失败(可忽略): {e}")

            # ============== API Key 与调用日志 ==============
            cursor.execute('''
                CREATE TABLE IF NOT EXISTS api_keys (
                    api_key TEXT PRIMARY KEY,
                    name TEXT,
                    active INTEGER DEFAULT 1,
                    created_at TEXT DEFAULT CURRENT_TIMESTAMP,
                    last_used_at TEXT,
                    total_calls INTEGER DEFAULT 0,
                    success_calls INTEGER DEFAULT 0,
                    failed_calls INTEGER DEFAULT 0,
                    note TEXT,
                    owner_wechat_id TEXT,
                    approved_by TEXT,
                    approved_at TEXT,
                    request_reason TEXT
                )
            ''')
            cursor.execute('''
                CREATE TABLE IF NOT EXISTS api_call_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    api_key TEXT,
                    endpoint TEXT,
                    request_ip TEXT,
                    payload_summary TEXT,
                    success INTEGER,
                    error_message TEXT,
                    created_at TEXT DEFAULT CURRENT_TIMESTAMP
                )
            ''')
            try:
                cursor.execute('CREATE INDEX IF NOT EXISTS idx_api_logs_time ON api_call_logs(created_at)')
                cursor.execute('CREATE INDEX IF NOT EXISTS idx_api_logs_key_time ON api_call_logs(api_key, created_at)')
            except Exception:
                pass
            
            # 迁移：为 api_keys 添加缺失列
            try:
                cursor.execute('PRAGMA table_info(api_keys)')
                ak_cols = [row[1] for row in cursor.fetchall()]
                if 'owner_wechat_id' not in ak_cols:
                    cursor.execute('ALTER TABLE api_keys ADD COLUMN owner_wechat_id TEXT')
                if 'approved_by' not in ak_cols:
                    cursor.execute('ALTER TABLE api_keys ADD COLUMN approved_by TEXT')
                if 'approved_at' not in ak_cols:
                    cursor.execute('ALTER TABLE api_keys ADD COLUMN approved_at TEXT')
                if 'request_reason' not in ak_cols:
                    cursor.execute('ALTER TABLE api_keys ADD COLUMN request_reason TEXT')
            except Exception as e:
                print(f"⚠️ api_keys 列迁移失败(可忽略): {e}")

            # 创建服务用户表
            cursor.execute('''
                CREATE TABLE IF NOT EXISTS service_users (
                    wechat_id TEXT PRIMARY KEY,
                    nickname TEXT,
                    passkey TEXT UNIQUE,
                    is_active BOOLEAN DEFAULT 1,
                    source TEXT DEFAULT 'register',  -- 'register' 或 'config'
                    created_at TEXT DEFAULT CURRENT_TIMESTAMP,
                    updated_at TEXT DEFAULT CURRENT_TIMESTAMP
                )
            ''')
            # 迁移：为 service_users 添加缺失列
            try:
                cursor.execute('PRAGMA table_info(service_users)')
                su_cols = [row[1] for row in cursor.fetchall()]
                if 'registered_code' not in su_cols:
                    cursor.execute('ALTER TABLE service_users ADD COLUMN registered_code TEXT')
                if 'is_privileged_inviter' not in su_cols:
                    cursor.execute('ALTER TABLE service_users ADD COLUMN is_privileged_inviter INTEGER DEFAULT 0')
            except Exception as e:
                print(f"⚠️ service_users 列迁移失败(可忽略): {e}")

            # 创建服务码表
            cursor.execute('''
                CREATE TABLE IF NOT EXISTS service_codes (
                    code TEXT PRIMARY KEY,
                    is_permanent INTEGER DEFAULT 0,
                    source TEXT DEFAULT 'admin',  -- 'admin' 或 'config'
                    active INTEGER DEFAULT 1,
                    created_at TEXT DEFAULT CURRENT_TIMESTAMP,
                    expires_at TEXT,
                    max_uses INTEGER,
                    used_count INTEGER DEFAULT 0,
                    note TEXT
                )
            ''')
            # 迁移：为 service_codes 添加缺失列
            try:
                cursor.execute('PRAGMA table_info(service_codes)')
                sc_cols = [row[1] for row in cursor.fetchall()]
                if 'code_type' not in sc_cols:
                    cursor.execute("ALTER TABLE service_codes ADD COLUMN code_type TEXT DEFAULT 'normal'")
                if 'owner_wechat_id' not in sc_cols:
                    cursor.execute('ALTER TABLE service_codes ADD COLUMN owner_wechat_id TEXT')
                if 'used_by_wechat_id' not in sc_cols:
                    cursor.execute('ALTER TABLE service_codes ADD COLUMN used_by_wechat_id TEXT')
            except Exception as e:
                print(f"⚠️ service_codes 列迁移失败(可忽略): {e}")
            
            conn.commit()
            conn.close()
            print("✅ 数据库初始化完成")
    
    def _serialize_data(self, data: Any) -> str:
        """将数据序列化为JSON字符串"""
        if isinstance(data, (date, datetime)):
            return data.isoformat()
        elif isinstance(data, (list, tuple)):
            return json.dumps(data)
        return str(data) if data is not None else None
    
    def _deserialize_data(self, data: str, data_type: type = None) -> Any:
        """将JSON字符串反序列化为数据"""
        if data is None:
            return None
        if data_type == list:
            try:
                return json.loads(data)
            except:
                return None
        return data
    
    # ================ 定时任务相关操作 ================
    
    def save_scheduled_task(self, task_data: Dict) -> bool:
        """
        保存或更新定时任务
        
        Args:
            task_data (Dict): 任务数据字典
            
        Returns:
            bool: 操作是否成功
        """
        try:
            with self.lock:
                conn = sqlite3.connect(self.db_path)
                cursor = conn.cursor()
                
                # 准备数据
                data = {
                    'task_id': task_data['task_id'],
                    'task_type': task_data['type'],
                    'target_user': task_data['target_user'],
                    'hour': task_data.get('hour'),
                    'minute': task_data.get('minute'),
                    'weekday': task_data.get('weekday'),
                    'message': task_data['message'],
                    'exact_match': task_data.get('exact', True),
                    'random_range_minutes': task_data.get('random_range_minutes'),
                    'is_range_task': task_data.get('is_range_task', False),
                    'start_hour': task_data.get('start_hour'),
                    'start_minute': task_data.get('start_minute'),
                    'end_hour': task_data.get('end_hour'),
                    'end_minute': task_data.get('end_minute'),
                    'enabled': task_data.get('enabled', True),
                    'expire_at': self._serialize_data(task_data.get('expire_at')),
                    'specific_date': self._serialize_data(task_data.get('specific_date')),
                    'is_yearly_repeat': task_data.get('is_yearly_repeat', False),
                    'last_sent_date': self._serialize_data(task_data.get('last_sent_date')),
                    'random_send_time': self._serialize_data(task_data.get('random_send_time')),
                    'random_target_date': self._serialize_data(task_data.get('random_target_date')),
                    'created_by': task_data.get('created_by'),
                    'created_role': task_data.get('created_role'),
                    'updated_at': datetime.now().isoformat()
                }
                
                # 使用 INSERT OR REPLACE
                cursor.execute('''
                    INSERT OR REPLACE INTO scheduled_tasks (
                        task_id, task_type, target_user, hour, minute, weekday, message,
                        exact_match, random_range_minutes, is_range_task,
                        start_hour, start_minute, end_hour, end_minute,
                        enabled, expire_at, specific_date, is_yearly_repeat, last_sent_date, random_send_time, random_target_date,
                        created_by, created_role, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ''', tuple(data.values()))
                
                conn.commit()
                conn.close()
                return True
        except Exception as e:
            print(f"❌ 保存定时任务失败: {e}")
            return False
    
    def load_scheduled_tasks(self) -> Dict[str, Dict]:
        """
        加载所有定时任务
        
        Returns:
            Dict[str, Dict]: 任务ID为键的任务字典
        """
        try:
            with self.lock:
                conn = sqlite3.connect(self.db_path)
                cursor = conn.cursor()
                
                cursor.execute('SELECT * FROM scheduled_tasks')
                rows = cursor.fetchall()
                columns = [description[0] for description in cursor.description]
                
                tasks = {}
                for row in rows:
                    task_dict = dict(zip(columns, row))
                    
                    # 转换数据类型
                    task_data = {
                        'type': task_dict['task_type'],
                        'target_user': task_dict['target_user'],
                        'message': task_dict['message'],
                        'exact': bool(task_dict['exact_match']),
                        'enabled': bool(task_dict['enabled'])
                    }

                    # 创建者信息（若缺失，默认视为管理员创建）
                    if 'created_by' in columns:
                        task_data['created_by'] = task_dict.get('created_by')
                    else:
                        task_data['created_by'] = None
                    if 'created_role' in columns and task_dict.get('created_role'):
                        task_data['created_role'] = task_dict.get('created_role')
                    else:
                        task_data['created_role'] = 'admin'
                    
                    # 处理时间相关字段
                    if task_dict['hour'] is not None:
                        task_data['hour'] = task_dict['hour']
                    if task_dict['minute'] is not None:
                        task_data['minute'] = task_dict['minute']
                    if task_dict['weekday'] is not None:
                        task_data['weekday'] = task_dict['weekday']
                    
                    # 处理随机时间相关字段
                    if task_dict['random_range_minutes']:
                        task_data['random_range_minutes'] = task_dict['random_range_minutes']
                    
                    # 处理时间段任务字段
                    if task_dict['is_range_task']:
                        task_data['is_range_task'] = True
                        task_data['start_hour'] = task_dict['start_hour']
                        task_data['start_minute'] = task_dict['start_minute']
                        task_data['end_hour'] = task_dict['end_hour']
                        task_data['end_minute'] = task_dict['end_minute']
                    
                    # 处理日期和随机时间
                    if task_dict['last_sent_date']:
                        try:
                            task_data['last_sent_date'] = datetime.fromisoformat(task_dict['last_sent_date']).date()
                        except:
                            task_data['last_sent_date'] = None
                    else:
                        task_data['last_sent_date'] = None

                    # 处理过期日期
                    if 'expire_at' in columns and task_dict.get('expire_at'):
                        try:
                            task_data['expire_at'] = datetime.fromisoformat(task_dict['expire_at']).date()
                        except:
                            task_data['expire_at'] = None
                    else:
                        task_data['expire_at'] = None
                    
                    # 处理指定日期字段
                    if 'specific_date' in columns and task_dict.get('specific_date'):
                        try:
                            task_data['specific_date'] = datetime.fromisoformat(task_dict['specific_date']).date()
                        except:
                            task_data['specific_date'] = None
                    else:
                        task_data['specific_date'] = None
                    
                    # 处理每年重复字段
                    if 'is_yearly_repeat' in columns:
                        task_data['is_yearly_repeat'] = bool(task_dict.get('is_yearly_repeat', False))
                    else:
                        task_data['is_yearly_repeat'] = False
                    
                    if task_dict['random_send_time']:
                        task_data['random_send_time'] = self._deserialize_data(task_dict['random_send_time'], list)
                    else:
                        task_data['random_send_time'] = None
                    
                    if task_dict['random_target_date']:
                        try:
                            task_data['random_target_date'] = datetime.fromisoformat(task_dict['random_target_date']).date()
                        except:
                            task_data['random_target_date'] = None
                    else:
                        task_data['random_target_date'] = None
                    
                    tasks[task_dict['task_id']] = task_data
                
                conn.close()
                print(f"✅ 已加载 {len(tasks)} 个定时任务")
                return tasks
        except Exception as e:
            print(f"❌ 加载定时任务失败: {e}")
            return {}
    
    def delete_scheduled_task(self, task_id: str) -> bool:
        """删除定时任务"""
        try:
            with self.lock:
                conn = sqlite3.connect(self.db_path)
                cursor = conn.cursor()
                
                cursor.execute('DELETE FROM scheduled_tasks WHERE task_id = ?', (task_id,))
                conn.commit()
                conn.close()
                return True
        except Exception as e:
            print(f"❌ 删除定时任务失败: {e}")
            return False
    
    # ================ 监听规则相关操作 ================
    
    def save_listen_rule(self, rule_data: Dict) -> bool:
        """保存或更新监听规则"""
        try:
            with self.lock:
                conn = sqlite3.connect(self.db_path)
                cursor = conn.cursor()
                
                data = {
                    'rule_id': rule_data['rule_id'],
                    'target_user': rule_data['target_user'],
                    'trigger_content': rule_data['trigger_content'],
                    'reply_message': rule_data['reply_message'],
                    'match_type': rule_data.get('match_type', 'exact'),
                    'case_sensitive': rule_data.get('case_sensitive', False),
                    'enabled': rule_data.get('enabled', True),
                    'trigger_count': rule_data.get('trigger_count', 0),
                    'updated_at': datetime.now().isoformat()
                }
                
                cursor.execute('''
                    INSERT OR REPLACE INTO listen_rules (
                        rule_id, target_user, trigger_content, reply_message,
                        match_type, case_sensitive, enabled, trigger_count, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ''', tuple(data.values()))
                
                conn.commit()
                conn.close()
                return True
        except Exception as e:
            print(f"❌ 保存监听规则失败: {e}")
            return False
    
    def load_listen_rules(self) -> Dict[str, Dict]:
        """加载所有监听规则"""
        try:
            with self.lock:
                conn = sqlite3.connect(self.db_path)
                cursor = conn.cursor()
                
                cursor.execute('SELECT * FROM listen_rules')
                rows = cursor.fetchall()
                columns = [description[0] for description in cursor.description]
                
                rules = {}
                for row in rows:
                    rule_dict = dict(zip(columns, row))
                    
                    rule_data = {
                        'target_user': rule_dict['target_user'],
                        'trigger_content': rule_dict['trigger_content'],
                        'reply_message': rule_dict['reply_message'],
                        'match_type': rule_dict['match_type'],
                        'case_sensitive': bool(rule_dict['case_sensitive']),
                        'enabled': bool(rule_dict['enabled']),
                        'trigger_count': rule_dict.get('trigger_count', 0)
                    }
                    
                    rules[rule_dict['rule_id']] = rule_data
                
                conn.close()
                print(f"✅ 已加载 {len(rules)} 个监听规则")
                return rules
        except Exception as e:
            print(f"❌ 加载监听规则失败: {e}")
            return {}
    
    def delete_listen_rule(self, rule_id: str) -> bool:
        """删除监听规则"""
        try:
            with self.lock:
                conn = sqlite3.connect(self.db_path)
                cursor = conn.cursor()
                
                cursor.execute('DELETE FROM listen_rules WHERE rule_id = ?', (rule_id,))
                conn.commit()
                conn.close()
                return True
        except Exception as e:
            print(f"❌ 删除监听规则失败: {e}")
            return False
    
    def update_rule_trigger_count(self, rule_id: str) -> bool:
        """更新规则触发次数"""
        try:
            with self.lock:
                conn = sqlite3.connect(self.db_path)
                cursor = conn.cursor()
                
                cursor.execute('''
                    UPDATE listen_rules 
                    SET trigger_count = trigger_count + 1, updated_at = ?
                    WHERE rule_id = ?
                ''', (datetime.now().isoformat(), rule_id))
                
                conn.commit()
                conn.close()
                return True
        except Exception as e:
            print(f"❌ 更新触发次数失败: {e}")
            return False
    
    # ================ 执行日志相关操作 ================
    
    def log_execution(self, task_type: str, task_id: str, target_user: str, 
                     content: str, status: str = 'success', error_message: str = None) -> bool:
        """记录执行日志"""
        try:
            with self.lock:
                conn = sqlite3.connect(self.db_path)
                cursor = conn.cursor()
                
                cursor.execute('''
                    INSERT INTO execution_logs (
                        task_type, task_id, target_user, content, status, error_message
                    ) VALUES (?, ?, ?, ?, ?, ?)
                ''', (task_type, task_id, target_user, content, status, error_message))
                
                conn.commit()
                conn.close()
                return True
        except Exception as e:
            print(f"❌ 记录执行日志失败: {e}")
            return False
    
    def get_execution_logs(self, limit: int = 100, task_type: str = None, offset: int = 0) -> List[Dict]:
        """获取执行日志"""
        try:
            with self.lock:
                conn = sqlite3.connect(self.db_path)
                cursor = conn.cursor()
                
                if task_type:
                    cursor.execute('''
                        SELECT * FROM execution_logs 
                        WHERE task_type = ? 
                        ORDER BY execution_time DESC 
                        LIMIT ? OFFSET ?
                    ''', (task_type, limit, offset))
                else:
                    cursor.execute('''
                        SELECT * FROM execution_logs 
                        ORDER BY execution_time DESC 
                        LIMIT ? OFFSET ?
                    ''', (limit, offset))
                
                rows = cursor.fetchall()
                columns = [description[0] for description in cursor.description]
                
                logs = []
                for row in rows:
                    log_dict = dict(zip(columns, row))
                    logs.append(log_dict)
                
                conn.close()
                return logs
        except Exception as e:
            print(f"❌ 获取执行日志失败: {e}")
            return []

    def get_execution_logs_count(self, task_type: str = None) -> int:
        """获取执行日志总数"""
        try:
            with self.lock:
                conn = sqlite3.connect(self.db_path)
                cursor = conn.cursor()
                
                if task_type:
                    cursor.execute('SELECT COUNT(*) FROM execution_logs WHERE task_type = ?', (task_type,))
                else:
                    cursor.execute('SELECT COUNT(*) FROM execution_logs')
                
                count = cursor.fetchone()[0]
                conn.close()
                return count
        except Exception as e:
            print(f"❌ 获取执行日志总数失败: {e}")
            return 0
    
    def cleanup_old_logs(self, days: int = 30) -> bool:
        """清理旧日志（保留最近N天）"""
        try:
            with self.lock:
                conn = sqlite3.connect(self.db_path)
                cursor = conn.cursor()
                
                cutoff_date = datetime.now() - timedelta(days=days)
                # SQLite 的 CURRENT_TIMESTAMP 默认格式为 'YYYY-MM-DD HH:MM:SS'
                cutoff_str = cutoff_date.strftime('%Y-%m-%d %H:%M:%S')
                cursor.execute('''
                    DELETE FROM execution_logs 
                    WHERE execution_time < ?
                ''', (cutoff_str,))
                
                deleted_count = cursor.rowcount
                conn.commit()
                conn.close()
                
                print(f"✅ 已清理 {deleted_count} 条旧日志记录")
                return True
        except Exception as e:
            print(f"❌ 清理旧日志失败: {e}")
            return False
    
    def get_database_stats(self) -> Dict[str, int]:
        """获取数据库统计信息"""
        try:
            with self.lock:
                conn = sqlite3.connect(self.db_path)
                cursor = conn.cursor()
                
                stats = {}
                
                # 统计任务数量
                cursor.execute('SELECT COUNT(*) FROM scheduled_tasks')
                stats['total_tasks'] = cursor.fetchone()[0]
                
                cursor.execute('SELECT COUNT(*) FROM scheduled_tasks WHERE enabled = 1')
                stats['enabled_tasks'] = cursor.fetchone()[0]
                
                # 统计规则数量
                cursor.execute('SELECT COUNT(*) FROM listen_rules')
                stats['total_rules'] = cursor.fetchone()[0]
                
                cursor.execute('SELECT COUNT(*) FROM listen_rules WHERE enabled = 1')
                stats['enabled_rules'] = cursor.fetchone()[0]
                
                # 统计日志数量
                cursor.execute('SELECT COUNT(*) FROM execution_logs')
                stats['total_logs'] = cursor.fetchone()[0]

                # 统计服务用户数量
                try:
                    cursor.execute('SELECT COUNT(*) FROM service_users')
                    stats['total_service_users'] = cursor.fetchone()[0]
                except Exception:
                    stats['total_service_users'] = 0

                # 统计服务码数量
                try:
                    cursor.execute('SELECT COUNT(*) FROM service_codes WHERE active = 1')
                    stats['active_service_codes'] = cursor.fetchone()[0]
                except Exception:
                    stats['active_service_codes'] = 0
                
                conn.close()
                return stats
        except Exception as e:
            print(f"❌ 获取数据库统计失败: {e}")
            return {}

    # ================ API Key 与调用日志 ================

    def _generate_api_key(self) -> str:
        """生成强随机 API Key。"""
        # 43~64字符的URL安全随机串
        return secrets.token_urlsafe(32)

    def create_api_key(self, name: str, note: Optional[str] = None) -> Optional[str]:
        """创建新的 API Key 并返回明文 key。"""
        try:
            api_key = self._generate_api_key()
            with self.lock:
                conn = sqlite3.connect(self.db_path)
                cur = conn.cursor()
                cur.execute('''
                    INSERT INTO api_keys (api_key, name, active, note)
                    VALUES (?, ?, 1, ?)
                ''', (api_key, name, note))
                conn.commit(); conn.close()
            return api_key
        except Exception as e:
            print(f"❌ 创建 API Key 失败: {e}")
            return None

    def list_api_keys(self, include_inactive: bool = True) -> List[Dict]:
        try:
            with self.lock:
                conn = sqlite3.connect(self.db_path)
                cur = conn.cursor()
                if include_inactive:
                    cur.execute('SELECT api_key, name, active, created_at, last_used_at, total_calls, success_calls, failed_calls, note FROM api_keys ORDER BY created_at DESC')
                else:
                    cur.execute('SELECT api_key, name, active, created_at, last_used_at, total_calls, success_calls, failed_calls, note FROM api_keys WHERE active = 1 ORDER BY created_at DESC')
                rows = cur.fetchall(); cols = [d[0] for d in cur.description]
                conn.close()
                return [dict(zip(cols, r)) for r in rows]
        except Exception as e:
            print(f"❌ 列出 API Key 失败: {e}")
            return []

    def delete_api_key(self, api_key: str) -> bool:
        try:
            with self.lock:
                conn = sqlite3.connect(self.db_path)
                cur = conn.cursor()
                cur.execute('DELETE FROM api_keys WHERE api_key = ?', (api_key,))
                conn.commit(); conn.close()
                return cur.rowcount > 0
        except Exception as e:
            print(f"❌ 删除 API Key 失败: {e}")
            return False

    def set_api_key_active(self, api_key: str, active: bool) -> bool:
        try:
            with self.lock:
                conn = sqlite3.connect(self.db_path)
                cur = conn.cursor()
                cur.execute('UPDATE api_keys SET active = ? WHERE api_key = ?', (1 if active else 0, api_key))
                conn.commit(); conn.close()
                return cur.rowcount > 0
        except Exception as e:
            print(f"❌ 更新 API Key 状态失败: {e}")
            return False

    def get_api_key(self, api_key: str) -> Optional[Dict]:
        try:
            with self.lock:
                conn = sqlite3.connect(self.db_path)
                cur = conn.cursor()
                cur.execute('SELECT api_key, name, active, created_at, last_used_at, total_calls, success_calls, failed_calls, note FROM api_keys WHERE api_key = ?', (api_key,))
                row = cur.fetchone(); cols = [d[0] for d in cur.description] if cur.description else []
                conn.close()
                return dict(zip(cols, row)) if row else None
        except Exception as e:
            print(f"❌ 获取 API Key 失败: {e}")
            return None

    def is_api_key_valid(self, api_key: str) -> bool:
        key = self.get_api_key(api_key)
        return bool(key and key.get('active'))

    def create_api_call_log(self, api_key: str, endpoint: str, request_ip: Optional[str] = None, payload_summary: str = '') -> Optional[int]:
        """创建 API 调用日志，返回 log id。"""
        try:
            with self.lock:
                conn = sqlite3.connect(self.db_path)
                cur = conn.cursor()
                cur.execute('''
                    INSERT INTO api_call_logs (api_key, endpoint, request_ip, payload_summary)
                    VALUES (?, ?, ?, ?)
                ''', (api_key, endpoint, request_ip, payload_summary[:500]))
                log_id = cur.lastrowid
                conn.commit(); conn.close()
                return log_id
        except Exception as e:
            print(f"❌ 创建 API 调用日志失败: {e}")
            return None

    def request_api_key(self, owner_wechat_id: str, name: str, request_reason: str) -> Optional[str]:
        """服务用户申请API Key，返回申请ID。"""
        try:
            request_id = f"req_{int(datetime.now().timestamp())}_{secrets.token_hex(4)}"
            with self.lock:
                conn = sqlite3.connect(self.db_path)
                cur = conn.cursor()
                cur.execute('''
                    INSERT INTO api_keys (api_key, name, active, owner_wechat_id, request_reason)
                    VALUES (?, ?, 0, ?, ?)
                ''', (request_id, name, owner_wechat_id, request_reason))
                conn.commit(); conn.close()
            return request_id
        except Exception as e:
            print(f"❌ 申请 API Key 失败: {e}")
            return None

    def approve_api_key(self, request_id: str, approved_by: str) -> Optional[str]:
        """管理员批准API Key申请，返回生成的API Key。"""
        try:
            api_key = self._generate_api_key()
            with self.lock:
                conn = sqlite3.connect(self.db_path)
                cur = conn.cursor()
                cur.execute('''
                    UPDATE api_keys 
                    SET api_key = ?, active = 1, approved_by = ?, approved_at = CURRENT_TIMESTAMP
                    WHERE api_key = ? AND active = 0
                ''', (api_key, approved_by, request_id))
                conn.commit(); conn.close()
            return api_key if cur.rowcount > 0 else None
        except Exception as e:
            print(f"❌ 批准 API Key 失败: {e}")
            return None

    def reject_api_key(self, request_id: str) -> bool:
        """管理员拒绝API Key申请。"""
        try:
            with self.lock:
                conn = sqlite3.connect(self.db_path)
                cur = conn.cursor()
                cur.execute('DELETE FROM api_keys WHERE api_key = ? AND active = 0', (request_id,))
                conn.commit(); conn.close()
                return cur.rowcount > 0
        except Exception as e:
            print(f"❌ 拒绝 API Key 失败: {e}")
            return False

    def get_pending_api_key_requests(self) -> List[Dict]:
        """获取待处理的API Key申请列表。"""
        try:
            with self.lock:
                conn = sqlite3.connect(self.db_path)
                cur = conn.cursor()
                cur.execute('''
                    SELECT api_key, name, owner_wechat_id, request_reason, created_at
                    FROM api_keys 
                    WHERE active = 0 AND request_reason IS NOT NULL
                    ORDER BY created_at DESC
                ''')
                rows = cur.fetchall(); cols = [d[0] for d in cur.description]
                conn.close()
                return [dict(zip(cols, r)) for r in rows]
        except Exception as e:
            print(f"❌ 获取待处理API Key申请失败: {e}")
            return []

    def get_user_api_keys(self, owner_wechat_id: str) -> List[Dict]:
        """获取指定用户的API Keys。"""
        try:
            with self.lock:
                conn = sqlite3.connect(self.db_path)
                cur = conn.cursor()
                cur.execute('''
                    SELECT api_key, name, active, created_at, last_used_at, total_calls, success_calls, failed_calls, note, approved_at
                    FROM api_keys 
                    WHERE owner_wechat_id = ?
                    ORDER BY created_at DESC
                ''', (owner_wechat_id,))
                rows = cur.fetchall(); cols = [d[0] for d in cur.description]
                conn.close()
                return [dict(zip(cols, r)) for r in rows]
        except Exception as e:
            print(f"❌ 获取用户API Keys失败: {e}")
            return []

    def create_api_call_log(self, api_key: str, endpoint: str, request_ip: Optional[str] = None, payload_summary: str = '') -> Optional[int]:
        """创建 API 调用日志，返回 log id。"""
        try:
            with self.lock:
                conn = sqlite3.connect(self.db_path)
                cur = conn.cursor()
                cur.execute('''
                    INSERT INTO api_call_logs (api_key, endpoint, request_ip, payload_summary)
                    VALUES (?, ?, ?, ?)
                ''', (api_key, endpoint, request_ip, payload_summary[:500]))
                log_id = cur.lastrowid
                # 立即累计 total_calls 与 last_used_at
                cur.execute('UPDATE api_keys SET total_calls = total_calls + 1, last_used_at = CURRENT_TIMESTAMP WHERE api_key = ?', (api_key,))
                conn.commit(); conn.close()
                return log_id
        except Exception as e:
            print(f"❌ 创建 API 调用日志失败: {e}")
            return None

    def update_api_call_log(self, log_id: int, success: bool, error_message: Optional[str] = None, api_key: Optional[str] = None) -> bool:
        """更新 API 调用日志成功/失败，并累计 key 的成功/失败次数。"""
        try:
            with self.lock:
                conn = sqlite3.connect(self.db_path)
                cur = conn.cursor()
                cur.execute('UPDATE api_call_logs SET success = ?, error_message = ? WHERE id = ?', (1 if success else 0, (error_message or '')[:500], log_id))
                if api_key:
                    if success:
                        cur.execute('UPDATE api_keys SET success_calls = success_calls + 1 WHERE api_key = ?', (api_key,))
                    else:
                        cur.execute('UPDATE api_keys SET failed_calls = failed_calls + 1 WHERE api_key = ?', (api_key,))
                conn.commit(); conn.close()
                return True
        except Exception as e:
            print(f"❌ 更新 API 调用日志失败: {e}")
            return False

    def get_api_call_logs(self, limit: int = 100, api_key: Optional[str] = None, offset: int = 0) -> List[Dict]:
        try:
            with self.lock:
                conn = sqlite3.connect(self.db_path)
                cur = conn.cursor()
                if api_key:
                    cur.execute('SELECT id, api_key, endpoint, request_ip, payload_summary, success, error_message, created_at FROM api_call_logs WHERE api_key = ? ORDER BY created_at DESC LIMIT ? OFFSET ?', (api_key, limit, offset))
                else:
                    cur.execute('SELECT id, api_key, endpoint, request_ip, payload_summary, success, error_message, created_at FROM api_call_logs ORDER BY created_at DESC LIMIT ? OFFSET ?', (limit, offset))
                rows = cur.fetchall(); cols = [d[0] for d in cur.description]
                conn.close()
                return [dict(zip(cols, r)) for r in rows]
        except Exception as e:
            print(f"❌ 获取 API 调用日志失败: {e}")
            return []

    def get_api_call_logs_count(self, api_key: Optional[str] = None) -> int:
        """获取API调用日志总数"""
        try:
            with self.lock:
                conn = sqlite3.connect(self.db_path)
                cur = conn.cursor()
                if api_key:
                    cur.execute('SELECT COUNT(*) FROM api_call_logs WHERE api_key = ?', (api_key,))
                else:
                    cur.execute('SELECT COUNT(*) FROM api_call_logs')
                count = cur.fetchone()[0]
                conn.close()
                return count
        except Exception as e:
            print(f"❌ 获取 API 调用日志总数失败: {e}")
            return 0

    # ================ 服务用户相关操作 ================

    def upsert_service_user(self, wechat_id: str, nickname: Optional[str], passkey: str, source: str = 'register', is_active: bool = True) -> bool:
        """新增或更新服务用户。
        wechat_id 为主键；passkey 需唯一。
        """
        try:
            with self.lock:
                conn = sqlite3.connect(self.db_path)
                cursor = conn.cursor()
                cursor.execute('''
                    INSERT INTO service_users (wechat_id, nickname, passkey, is_active, source, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)
                    ON CONFLICT(wechat_id) DO UPDATE SET
                        nickname=excluded.nickname,
                        passkey=excluded.passkey,
                        is_active=excluded.is_active,
                        source=excluded.source,
                        updated_at=CURRENT_TIMESTAMP
                ''', (wechat_id, nickname, passkey, 1 if is_active else 0, source))
                conn.commit()
                conn.close()
                return True
        except Exception as e:
            print(f"❌ 保存服务用户失败: {e}")
            return False

    def get_service_user_by_passkey(self, passkey: str) -> Optional[Dict[str, Any]]:
        """通过通行密钥查找服务用户。"""
        try:
            with self.lock:
                conn = sqlite3.connect(self.db_path)
                cursor = conn.cursor()
                cursor.execute('SELECT wechat_id, nickname, passkey, is_active, source, created_at, updated_at FROM service_users WHERE passkey = ?', (passkey,))
                row = cursor.fetchone()
                conn.close()
                if not row:
                    return None
                return {
                    'wechat_id': row[0],
                    'nickname': row[1],
                    'passkey': row[2],
                    'is_active': bool(row[3]),
                    'source': row[4],
                    'created_at': row[5],
                    'updated_at': row[6]
                }
        except Exception as e:
            print(f"❌ 查询服务用户失败: {e}")
            return None

    def ensure_service_users_from_config(self, users: List[str]) -> int:
        """根据配置文件中的服务用户列表，确保它们存在于服务用户表。
        passkey 默认设置为用户名本身。
        返回插入/更新的数量。
        """
        if not users:
            return 0
        count = 0
        for u in users:
            ok = self.upsert_service_user(wechat_id=u, nickname=u, passkey=u, source='config', is_active=True)
            if ok:
                count += 1
        return count

    def get_service_user_by_wechat_id(self, wechat_id: str) -> Optional[Dict[str, Any]]:
        """通过微信ID查找服务用户。"""
        try:
            with self.lock:
                conn = sqlite3.connect(self.db_path)
                cursor = conn.cursor()
                cursor.execute('SELECT wechat_id, nickname, passkey, is_active, source, created_at, updated_at, is_privileged_inviter FROM service_users WHERE wechat_id = ?', (wechat_id,))
                row = cursor.fetchone()
                conn.close()
                if not row:
                    return None
                return {
                    'wechat_id': row[0],
                    'nickname': row[1],
                    'passkey': row[2],
                    'is_active': bool(row[3]),
                    'source': row[4],
                    'created_at': row[5],
                    'updated_at': row[6],
                    'is_privileged_inviter': bool(row[7]) if len(row) > 7 else False
                }
        except Exception as e:
            print(f"❌ 查询服务用户失败: {e}")
            return None

    def get_tasks_by_creator(self, created_by: str, created_role: str) -> List[Dict]:
        """获取指定创建者的任务列表。"""
        try:
            with self.lock:
                conn = sqlite3.connect(self.db_path)
                cursor = conn.cursor()
                cursor.execute('''
                    SELECT task_id, task_type, target_user, hour, minute, weekday, message, exact_match, 
                           random_range_minutes, is_range_task, start_hour, start_minute, end_hour, end_minute,
                           enabled, expire_at, last_sent_date, created_at
                    FROM scheduled_tasks 
                    WHERE created_by = ? AND created_role = ?
                    ORDER BY created_at DESC
                ''', (created_by, created_role))
                rows = cursor.fetchall()
                cols = [d[0] for d in cursor.description]
                conn.close()
                return [dict(zip(cols, r)) for r in rows]
        except Exception as e:
            print(f"❌ 获取用户任务失败: {e}")
            return []

    def get_logs_by_creator(self, created_by: str, created_role: str, limit: int = 100) -> List[Dict]:
        """获取指定创建者的执行日志。"""
        try:
            with self.lock:
                conn = sqlite3.connect(self.db_path)
                cursor = conn.cursor()
                cursor.execute('''
                    SELECT id, task_id, target_user, content as message, 
                           CASE WHEN status = 'success' THEN 1 ELSE 0 END as success, 
                           error_message, execution_time as created_at
                    FROM execution_logs 
                    WHERE created_by = ? AND created_role = ?
                    ORDER BY execution_time DESC
                    LIMIT ?
                ''', (created_by, created_role, limit))
                rows = cursor.fetchall()
                cols = [d[0] for d in cursor.description]
                conn.close()
                return [dict(zip(cols, r)) for r in rows]
        except Exception as e:
            print(f"❌ 获取用户日志失败: {e}")
            return []

    def get_task(self, task_id: str) -> Optional[Dict]:
        """获取指定任务详情。"""
        try:
            with self.lock:
                conn = sqlite3.connect(self.db_path)
                cursor = conn.cursor()
                cursor.execute('''
                    SELECT task_id, task_type, target_user, hour, minute, weekday, message, exact_match, 
                           random_range_minutes, is_range_task, start_hour, start_minute, end_hour, end_minute,
                           enabled, expire_at, last_sent_date, created_by, created_role, created_at
                    FROM scheduled_tasks 
                    WHERE task_id = ?
                ''', (task_id,))
                row = cursor.fetchone()
                cols = [d[0] for d in cursor.description] if cursor.description else []
                conn.close()
                return dict(zip(cols, row)) if row else None
        except Exception as e:
            print(f"❌ 获取任务失败: {e}")
            return None

    def delete_task(self, task_id: str) -> bool:
        """删除指定任务。"""
        try:
            with self.lock:
                conn = sqlite3.connect(self.db_path)
                cursor = conn.cursor()
                cursor.execute('DELETE FROM scheduled_tasks WHERE task_id = ?', (task_id,))
                conn.commit()
                conn.close()
                return cursor.rowcount > 0
        except Exception as e:
            print(f"❌ 删除任务失败: {e}")
            return False

    # ================ 服务码相关操作 ================

    def upsert_permanent_service_codes_from_config(self, codes: List[str]) -> int:
        """确保配置中的永久服务码存在，active=1，is_permanent=1。"""
        if not codes:
            return 0
        try:
            with self.lock:
                conn = sqlite3.connect(self.db_path)
                cursor = conn.cursor()
                inserted = 0
                for code in codes:
                    cursor.execute('''
                        INSERT INTO service_codes (code, is_permanent, source, active, created_at, expires_at, max_uses, used_count, note)
                        VALUES (?, 1, 'config', 1, CURRENT_TIMESTAMP, NULL, NULL, 0, 'from config')
                        ON CONFLICT(code) DO UPDATE SET is_permanent=1, active=1, source='config'
                    ''', (code,))
                    inserted += 1
                conn.commit()
                conn.close()
                return inserted
        except Exception as e:
            print(f"❌ 同步永久服务码失败: {e}")
            return 0

    def generate_temp_service_codes(self, count: int, length: int = 12, valid_days: int = 30, max_uses: int = 1) -> List[str]:
        """批量生成临时服务码。"""
        codes = []
        alphabet = string.ascii_uppercase + string.digits
        expires_at = (datetime.now() + timedelta(days=valid_days)).isoformat()
        try:
            with self.lock:
                conn = sqlite3.connect(self.db_path)
                cursor = conn.cursor()
                for _ in range(max(1, count)):
                    # 保证唯一，最多重试5次
                    for _retry in range(5):
                        code = ''.join(random.choice(alphabet) for _ in range(max(6, length)))
                        try:
                            cursor.execute('''
                                INSERT INTO service_codes (code, is_permanent, source, active, created_at, expires_at, max_uses, used_count, note, code_type)
                                VALUES (?, 0, 'admin', 1, CURRENT_TIMESTAMP, ?, ?, 0, 'generated', 'normal')
                            ''', (code, expires_at, max_uses))
                            codes.append(code)
                            break
                        except Exception:
                            continue
                conn.commit()
                conn.close()
        except Exception as e:
            print(f"❌ 生成临时服务码失败: {e}")
        return codes

    def consume_service_code(self, code: str) -> Tuple[bool, str]:
        """消费一次服务码。检查 active、过期、次数；若可用则 used_count+1，并在达到限制后置为失效。
        特权码(privileged)：max_uses=1；邀请码(invite)：max_uses=1；普通码(normal)默认1次；永久码(permanent)不限次。
        """
        try:
            with self.lock:
                conn = sqlite3.connect(self.db_path)
                cursor = conn.cursor()
                cursor.execute('SELECT code, active, expires_at, max_uses, used_count FROM service_codes WHERE code = ?', (code,))
                row = cursor.fetchone()
                if not row:
                    conn.close()
                    return False, '服务码不存在'
                _code, active, expires_at, max_uses, used_count = row
                if not active:
                    conn.close()
                    return False, '服务码已失效'
                if expires_at:
                    try:
                        if datetime.fromisoformat(expires_at) < datetime.now():
                            # 到期失效
                            cursor.execute('UPDATE service_codes SET active = 0 WHERE code = ?', (code,))
                            conn.commit()
                            conn.close()
                            return False, '服务码已过期'
                    except Exception:
                        pass
                if max_uses is not None and isinstance(max_uses, int) and max_uses > 0 and used_count >= max_uses:
                    cursor.execute('UPDATE service_codes SET active = 0 WHERE code = ?', (code,))
                    conn.commit()
                    conn.close()
                    return False, '服务码已用尽'
                # 增加一次使用次数
                cursor.execute('UPDATE service_codes SET used_count = used_count + 1 WHERE code = ?', (code,))
                # 若达到上限则失效
                if max_uses is not None and isinstance(max_uses, int) and max_uses > 0 and (used_count + 1) >= max_uses:
                    cursor.execute('UPDATE service_codes SET active = 0 WHERE code = ?', (code,))
                conn.commit()
                conn.close()
                return True, ''
        except Exception as e:
            print(f"❌ 消费服务码失败: {e}")
            return False, '内部错误'

    def create_service_code(self, is_permanent: bool = False, source: str = 'admin', note: str = '', 
                           max_uses: Optional[int] = None, owner_wechat_id: Optional[str] = None) -> Optional[str]:
        """创建服务码。"""
        try:
            code = ''.join(random.choice(string.ascii_uppercase + string.digits) for _ in range(12))
            expires_at = None if is_permanent else (datetime.now() + timedelta(days=30)).isoformat()
            
            with self.lock:
                conn = sqlite3.connect(self.db_path)
                cursor = conn.cursor()
                cursor.execute('''
                    INSERT INTO service_codes (code, is_permanent, source, active, created_at, expires_at, max_uses, used_count, note, owner_wechat_id)
                    VALUES (?, ?, ?, 1, CURRENT_TIMESTAMP, ?, ?, 0, ?, ?)
                ''', (code, 1 if is_permanent else 0, source, expires_at, max_uses, note, owner_wechat_id))
                conn.commit()
                conn.close()
                return code
        except Exception as e:
            print(f"❌ 创建服务码失败: {e}")
            return None

    def get_service_codes_by_owner(self, owner_wechat_id: str) -> List[Dict[str, Any]]:
        """获取指定用户创建的服务码。"""
        try:
            with self.lock:
                conn = sqlite3.connect(self.db_path)
                cursor = conn.cursor()
                cursor.execute('''
                    SELECT code, is_permanent, source, active, created_at, expires_at, max_uses, used_count, note, code_type
                    FROM service_codes 
                    WHERE owner_wechat_id = ?
                    ORDER BY created_at DESC
                ''', (owner_wechat_id,))
                rows = cursor.fetchall()
                cols = [d[0] for d in cursor.description]
                conn.close()
                return [dict(zip(cols, r)) for r in rows]
        except Exception as e:
            print(f"❌ 获取用户服务码失败: {e}")
            return []

    def list_service_codes(self, include_inactive: bool = True) -> List[Dict[str, Any]]:
        """列出服务码。"""
        try:
            with self.lock:
                conn = sqlite3.connect(self.db_path)
                cursor = conn.cursor()
                if include_inactive:
                    cursor.execute('SELECT code, is_permanent, source, active, created_at, expires_at, max_uses, used_count, note, code_type, owner_wechat_id, used_by_wechat_id FROM service_codes ORDER BY created_at DESC')
                else:
                    cursor.execute('SELECT code, is_permanent, source, active, created_at, expires_at, max_uses, used_count, note, code_type, owner_wechat_id, used_by_wechat_id FROM service_codes WHERE active = 1 ORDER BY created_at DESC')
                rows = cursor.fetchall()
                conn.close()
                codes = []
                for r in rows:
                    codes.append({
                        'code': r[0],
                        'is_permanent': bool(r[1]),
                        'source': r[2],
                        'active': bool(r[3]),
                        'created_at': r[4],
                        'expires_at': r[5],
                        'max_uses': r[6],
                        'used_count': r[7],
                        'note': r[8],
                        'code_type': r[9],
                        'owner_wechat_id': r[10],
                        'used_by_wechat_id': r[11]
                    })
                return codes
        except Exception as e:
            print(f"❌ 列出服务码失败: {e}")
            return []

    def delete_service_code(self, code: str) -> bool:
        try:
            with self.lock:
                conn = sqlite3.connect(self.db_path)
                cursor = conn.cursor()
                cursor.execute('DELETE FROM service_codes WHERE code = ?', (code,))
                conn.commit()
                conn.close()
                return True
        except Exception as e:
            print(f"❌ 删除服务码失败: {e}")
            return False