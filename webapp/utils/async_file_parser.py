"""
异步文件解析管理器
支持后台线程解析文件，避免用户长时间等待
"""

import os
import json
import threading
import time
import uuid
from typing import Dict, Any, Optional, Callable
from datetime import datetime, timedelta
from pathlib import Path
import logging

from webapp.utils.glm_api import GLMClient

class AsyncFileParser:
    """异步文件解析器"""
    
    def __init__(self):
        self.parser = GLMClient()
        self.logger = logging.getLogger("AsyncFileParser")
        
        # 解析任务存储
        self._parsing_tasks: Dict[str, Dict[str, Any]] = {}
        self._task_lock = threading.Lock()
        
        # 启动清理线程
        self._cleanup_thread = threading.Thread(target=self._cleanup_expired_tasks, daemon=True)
        self._cleanup_thread.start()
    
    def start_parsing(self, file_path: str, filename: str, session_id: str, 
                     additional_text: str = None) -> str:
        """
        开始异步解析文件
        
        Args:
            file_path: 文件路径
            filename: 文件名
            session_id: 会话ID
            additional_text: 附加文本描述
            
        Returns:
            任务ID
        """
        task_id = str(uuid.uuid4())
        
        # 创建解析任务
        task_info = {
            'task_id': task_id,
            'file_path': file_path,
            'filename': filename,
            'session_id': session_id,
            'additional_text': additional_text,
            'status': 'parsing',  # parsing, completed, failed
            'progress': 0,
            'start_time': datetime.now().isoformat(),
            'end_time': None,
            'result': None,
            'error': None,
            'parsed_content': None,
            'tasks': [],
            'target_user': None
        }
        
        with self._task_lock:
            self._parsing_tasks[task_id] = task_info
        
        # 启动解析线程
        parse_thread = threading.Thread(
            target=self._parse_file_worker,
            args=(task_id,),
            daemon=True
        )
        parse_thread.start()
        
        self.logger.info(f"开始异步解析文件: {filename}, 任务ID: {task_id}")
        return task_id
    
    def get_task_status(self, task_id: str) -> Optional[Dict[str, Any]]:
        """获取任务状态"""
        with self._task_lock:
            return self._parsing_tasks.get(task_id)
    
    def get_session_tasks(self, session_id: str) -> list:
        """获取会话的所有任务"""
        with self._task_lock:
            return [
                task for task in self._parsing_tasks.values()
                if task['session_id'] == session_id
            ]
    
    def complete_task_with_description(self, task_id: str, description: str) -> Dict[str, Any]:
        """
        为已完成解析的任务添加用户描述并生成最终任务
        
        Args:
            task_id: 任务ID
            description: 用户描述
            
        Returns:
            处理结果
        """
        with self._task_lock:
            task = self._parsing_tasks.get(task_id)
            if not task:
                return {'success': False, 'error': '任务不存在'}
            
            if task['status'] != 'completed':
                return {'success': False, 'error': '任务尚未完成解析'}
        
        try:
            # 结合解析内容和用户描述
            parsed_content = task['parsed_content']
            combined_content = f"文件内容：\n{parsed_content}\n\n用户说明：\n{description}"
            
            # 使用GLM解析生成任务
            response = self.parser.parse_schedule_text(combined_content)
            
            if response.get('success'):
                # 更新任务结果
                with self._task_lock:
                    task['result'] = response
                    task['tasks'] = response.get('tasks', [])
                    task['target_user'] = response.get('target_user')
                
                return {
                    'success': True,
                    'message': response.get('message', '任务生成成功'),
                    'tasks': response.get('tasks', []),
                    'target_user': response.get('target_user')
                }
            else:
                return {
                    'success': False,
                    'error': response.get('error', '任务生成失败')
                }
                
        except Exception as e:
            self.logger.error(f"完成任务时出错: {e}")
            return {'success': False, 'error': str(e)}
    
    def _parse_file_worker(self, task_id: str):
        """文件解析工作线程"""
        try:
            with self._task_lock:
                task = self._parsing_tasks.get(task_id)
                if not task:
                    return
            
            file_path = task['file_path']
            filename = task['filename']
            additional_text = task.get('additional_text')
            
            # 更新进度
            self._update_task_progress(task_id, 10, '开始解析文件...')
            
            # 根据文件类型选择解析方式
            file_ext = Path(filename).suffix.lower()
            
            if file_ext in ['.txt', '.md']:
                # 文本文件
                self._update_task_progress(task_id, 30, '读取文本内容...')
                with open(file_path, 'r', encoding='utf-8', errors='ignore') as f:
                    content = f.read()
                
                self._update_task_progress(task_id, 50, '解析文本内容...')
                parsed_content = content
                
            elif file_ext in ['.docx', '.doc']:
                # Word文档：仅进行文件内容提取，不在此阶段创建任务
                self._update_task_progress(task_id, 30, '解析Word文档...')
                try:
                    parse_result = self.parser.parse_file_with_zhipu_api(file_path)
                    if parse_result.get('success'):
                        parsed_content = parse_result.get('content', '')
                    else:
                        raise Exception(parse_result.get('error', '文档解析失败'))
                except Exception as e:
                    self.logger.error(f"Word文档解析失败: {e}")
                    raise
            
            elif file_ext in ['.pdf']:
                # PDF文档：仅进行文件内容提取
                self._update_task_progress(task_id, 30, '解析PDF文档...')
                try:
                    parse_result = self.parser.parse_file_with_zhipu_api(file_path)
                    if parse_result.get('success'):
                        parsed_content = parse_result.get('content', '')
                    else:
                        raise Exception(parse_result.get('error', 'PDF解析失败'))
                except Exception as e:
                    self.logger.error(f"PDF文档解析失败: {e}")
                    raise
            
            else:
                raise Exception(f"不支持的文件类型: {file_ext}")
            
            # 更新任务状态
            self._update_task_progress(task_id, 80, '解析完成，等待用户输入...')
            
            with self._task_lock:
                task = self._parsing_tasks.get(task_id)
                if task:
                    task['status'] = 'completed'
                    task['progress'] = 100
                    task['end_time'] = datetime.now().isoformat()
                    task['parsed_content'] = parsed_content
                    task['message'] = f'✅ 文件 "{filename}" 解析完成！\n\n💡 请在下方输入框中添加任务说明，然后点击"发送"按钮生成任务。'
            
            self.logger.info(f"文件解析完成: {filename}, 任务ID: {task_id}")
            
        except Exception as e:
            self.logger.error(f"文件解析失败: {e}")
            self._mark_task_failed(task_id, str(e))
    
    def _update_task_progress(self, task_id: str, progress: int, message: str = None):
        """更新任务进度"""
        with self._task_lock:
            task = self._parsing_tasks.get(task_id)
            if task:
                task['progress'] = progress
                if message:
                    task['message'] = message
    
    def _mark_task_failed(self, task_id: str, error: str):
        """标记任务失败"""
        with self._task_lock:
            task = self._parsing_tasks.get(task_id)
            if task:
                task['status'] = 'failed'
                task['end_time'] = datetime.now().isoformat()
                task['error'] = error
                task['message'] = f'❌ 文件解析失败: {error}'
    
    def complete_task_with_description(self, task_id: str, description: str):
        """使用用户描述完成解析任务"""
        try:
            with self._task_lock:
                task = self._parsing_tasks.get(task_id)
                if not task:
                    return {
                        'success': False,
                        'error': '任务不存在'
                    }
                
                if task['status'] != 'completed':
                    return {
                        'success': False,
                        'error': '任务尚未完成'
                    }
                
                parsed_content = task.get('parsed_content', '')
                filename = task.get('filename', '未知文件')
            
            # 使用解析内容和用户描述生成任务
            from webapp.utils.glm_api import GLMClient
            glm_client = GLMClient()
            
            # 结合解析内容和用户描述
            combined_content = f"文件内容：\n{parsed_content}\n\n用户说明：\n{description}"
            response = glm_client.parse_schedule_text(combined_content)
            
            if response.get('success'):
                # 任务生成成功
                target_user = response.get('target_user', '当前用户')
                
                # 从工具调用中提取任务
                formatted_tasks = []
                tool_calls = response.get('tool_calls', [])
                checklist = None
                
                for tool_call in tool_calls:
                    function_name = tool_call.get('function_name')
                    args = tool_call.get('arguments', {})
                    
                    if function_name == 'create_single_task':
                        # 单个任务
                        task = {
                            'type': args.get('type', 'daily'),
                            'message': args.get('message', ''),
                            'time': args.get('time', '09:00'),
                            'hour': int(args.get('time', '09:00').split(':')[0]) if ':' in args.get('time', '09:00') else 9,
                            'minute': int(args.get('time', '09:00').split(':')[1]) if ':' in args.get('time', '09:00') else 0
                        }
                        
                        if args.get('type') == 'weekly':
                            task['weekday'] = args.get('weekday', 0)
                        elif args.get('type') == 'specific_date':
                            task['specific_date'] = args.get('specific_date')
                            task['is_yearly_repeat'] = args.get('is_yearly_repeat', False)
                        
                        formatted_tasks.append(task)
                        
                    elif function_name == 'create_batch_tasks':
                        # 批量任务
                        batch_tasks = args.get('tasks', [])
                        for task_data in batch_tasks:
                            task = {
                                'type': task_data.get('type', 'daily'),
                                'message': task_data.get('message', ''),
                                'time': task_data.get('time', '09:00'),
                                'hour': int(task_data.get('time', '09:00').split(':')[0]) if ':' in task_data.get('time', '09:00') else 9,
                                'minute': int(task_data.get('time', '09:00').split(':')[1]) if ':' in task_data.get('time', '09:00') else 0
                            }
                            
                            if task_data.get('type') == 'weekly':
                                task['weekday'] = task_data.get('weekday', 0)
                            elif task_data.get('type') == 'specific_date':
                                task['specific_date'] = task_data.get('specific_date')
                                task['is_yearly_repeat'] = task_data.get('is_yearly_repeat', False)
                            
                            formatted_tasks.append(task)

                    elif function_name == 'create_task_checklist':
                        # 清单任务（优先），提取其中的 tasks
                        checklist = {
                            'title': args.get('title'),
                            'summary': args.get('summary'),
                            'notes': args.get('notes', []),
                            'target_user': args.get('target_user', target_user),
                            'tasks': args.get('tasks', [])
                        }
                        for task_data in checklist.get('tasks', []):
                            task = {
                                'type': task_data.get('type', 'daily'),
                                'message': task_data.get('message', ''),
                                'time': task_data.get('time', '09:00'),
                                'hour': int(task_data.get('time', '09:00').split(':')[0]) if ':' in task_data.get('time', '09:00') else 9,
                                'minute': int(task_data.get('time', '09:00').split(':')[1]) if ':' in task_data.get('time', '09:00') else 0
                            }
                            if task_data.get('type') == 'weekly':
                                task['weekday'] = task_data.get('weekday', 0)
                            elif task_data.get('type') == 'specific_date':
                                task['specific_date'] = task_data.get('specific_date')
                                task['is_yearly_repeat'] = task_data.get('is_yearly_repeat', False)
                            formatted_tasks.append(task)
                
                # 更新任务状态
                with self._task_lock:
                    task['result'] = {
                        'tasks': formatted_tasks,
                        'target_user': target_user,
                        'message': response.get('message', f'已分析文件 {filename} 并结合您的说明，提取了以下任务：'),
                        'checklist': checklist
                    }
                
                self.logger.info(f"任务生成成功: {filename}, 任务ID: {task_id}")
                
                return {
                    'success': True,
                    'message': response.get('message', f'已分析文件 {filename} 并结合您的说明，提取了以下任务：'),
                    'tasks': formatted_tasks,
                    'target_user': target_user,
                    'checklist': checklist
                }
            else:
                # 任务生成失败
                error_msg = response.get('error', '任务生成失败')
                self.logger.warning(f"任务生成失败: {filename}, 任务ID: {task_id}, 错误: {error_msg}")
                
                return {
                    'success': False,
                    'error': f'任务生成失败: {error_msg}'
                }
                
        except Exception as e:
            self.logger.error(f"完成任务时出错: {e}")
            return {
                'success': False,
                'error': f'处理失败: {str(e)}'
            }
    
    def _cleanup_expired_tasks(self):
        """清理过期任务"""
        while True:
            try:
                time.sleep(300)  # 每5分钟清理一次
                
                with self._task_lock:
                    now = datetime.now()
                    expired_tasks = []
                    
                    for task_id, task in self._parsing_tasks.items():
                        # 清理超过1小时的任务
                        start_time = datetime.fromisoformat(task['start_time'])
                        if now - start_time > timedelta(hours=1):
                            expired_tasks.append(task_id)
                    
                    for task_id in expired_tasks:
                        del self._parsing_tasks[task_id]
                        self.logger.info(f"清理过期任务: {task_id}")
                
            except Exception as e:
                self.logger.error(f"清理任务时出错: {e}")

# 全局解析器实例
_async_parser = None

def get_async_parser() -> AsyncFileParser:
    """获取异步解析器实例"""
    global _async_parser
    if _async_parser is None:
        _async_parser = AsyncFileParser()
    return _async_parser