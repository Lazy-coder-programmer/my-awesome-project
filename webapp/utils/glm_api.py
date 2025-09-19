"""
质谱AI GLM API对接模块
支持Function Calling和图片识别功能
"""

import os
import json
import base64
import logging
import requests
import time
from typing import List, Dict, Any, Optional, Union
from datetime import datetime, timedelta
from dataclasses import dataclass
from pathlib import Path
import configparser
import sqlite3
import random

# 配置读取
config = configparser.ConfigParser()
config.read('config.ini', encoding='utf-8')

@dataclass
class TaskData:
    """任务数据结构"""
    type: str  # daily, weekly, specific_date
    target_user: str
    message: str
    time: str
    enabled: bool = True
    expire_days: int = 30
    random_range: int = 30

class GLMClient:
    """质谱AI GLM客户端"""
    
    def __init__(self):
        self.api_key = config.get('AI', 'zhipu_api_key', fallback='')
        self.text_model = config.get('AI', 'default_text_model', fallback='glm-4.5-air')
        self.vision_model = config.get('AI', 'default_vision_model', fallback='glm-4.5v')
        self.max_retries = config.getint('AI', 'max_retries', fallback=3)
        self.timeout = config.getint('AI', 'timeout', fallback=30)
        self.document_parse_timeout = config.getint('AI', 'document_parse_timeout', fallback=300)
        self.document_create_timeout = config.getint('AI', 'document_create_timeout', fallback=120)
        self.document_result_timeout = config.getint('AI', 'document_result_timeout', fallback=60)
        
        self.base_url = "https://open.bigmodel.cn/api/paas/v4"
        self.logger = logging.getLogger("GLMClient")
        
        # 数据库路径
        self.db_path = config.get('DATABASE', 'path', fallback='wx_auto.db')
        
        if not self.api_key:
            self.logger.error("质谱AI API Key未配置")
            raise ValueError("质谱AI API Key未配置")
    
    def _get_headers(self) -> Dict[str, str]:
        """获取请求头"""
        return {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json"
        }
    
    def _encode_image(self, image_path: str) -> str:
        """编码图片为base64"""
        try:
            with open(image_path, "rb") as image_file:
                return base64.b64encode(image_file.read()).decode('utf-8')
        except Exception as e:
            self.logger.error(f"图片编码失败: {e}")
            raise
    
    def _define_task_creation_tools(self) -> List[Dict]:
        """定义任务创建相关的函数工具"""
        return [
            {
                "type": "function",
                "function": {
                    "name": "create_single_task",
                    "description": "创建单个定时任务",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "type": {
                                "type": "string",
                                "enum": ["daily", "weekly", "specific_date"],
                                "description": "任务类型：daily=每日任务，weekly=每周任务，specific_date=指定日期任务"
                            },
                            "target_user": {
                                "type": "string",
                                "description": "目标用户，固定为'当前用户'，不要询问用户指定联系人"
                            },
                            "message": {
                                "type": "string",
                                "description": "要发送的消息内容"
                            },
                            "time": {
                                "type": "string",
                                "description": "执行时间，格式：HH:MM，如09:30"
                            },
                            "enabled": {
                                "type": "boolean",
                                "description": "是否启用任务，默认true"
                            },
                            "expire_days": {
                                "type": "integer",
                                "description": "任务过期天数，0表示永不过期"
                            },
                            "random_range": {
                                "type": "integer",
                                "description": "随机时间范围（分钟），0表示不随机"
                            },
                            "weekday": {
                                "type": "integer",
                                "description": "星期几（0-6，0=周一，6=周日），仅weekly类型任务需要"
                            },
                            "specific_date": {
                                "type": "string",
                                "description": "指定日期（YYYY-MM-DD格式），仅specific_date类型任务需要"
                            },
                            "is_yearly_repeat": {
                                "type": "boolean",
                                "description": "是否每年重复，仅specific_date类型任务有效"
                            }
                        },
                        "required": ["type", "target_user", "message", "time"]
                    }
                }
            },
            {
                "type": "function",
                "function": {
                    "name": "create_task_checklist",
                    "description": "生成待执行任务清单（仅返回清单用于用户确认，不直接落库）",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "title": {"type": "string", "description": "清单标题"},
                            "summary": {"type": "string", "description": "清单摘要/说明"},
                            "target_user": {"type": "string", "description": "目标用户，固定为'当前用户'"},
                            "notes": {"type": "array", "items": {"type": "string"}, "description": "补充说明"},
                            "tasks": {
                                "type": "array",
                                "items": {
                                    "type": "object",
                                    "properties": {
                                        "type": {"type": "string", "enum": ["daily", "weekly", "specific_date"]},
                                        "message": {"type": "string"},
                                        "time": {"type": "string", "description": "HH:MM"},
                                        "enabled": {"type": "boolean"},
                                        "expire_days": {"type": "integer"},
                                        "random_range_minutes": {"type": "integer"},
                                        "exact": {"type": "boolean"},
                                        "weekday": {"type": "integer", "description": "0=周一 ... 6=周日，仅weekly"},
                                        "specific_date": {"type": "string", "description": "YYYY-MM-DD，仅specific_date"},
                                        "is_yearly_repeat": {"type": "boolean"}
                                    },
                                    "required": ["type", "message", "time"]
                                }
                            }
                        },
                        "required": ["title", "target_user", "tasks"]
                    }
                }
            },
            {
                "type": "function",
                "function": {
                    "name": "create_batch_tasks",
                    "description": "批量创建多个定时任务",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "tasks": {
                                "type": "array",
                                "items": {
                                    "type": "object",
                                    "properties": {
                                        "type": {"type": "string", "enum": ["daily", "weekly", "specific_date"]},
                                        "target_user": {"type": "string", "description": "目标用户，固定为'当前用户'"},
                                        "message": {"type": "string"},
                                        "time": {"type": "string"},
                                        "enabled": {"type": "boolean"},
                                        "expire_days": {"type": "integer"},
                                        "random_range": {"type": "integer"},
                                        "weekday": {"type": "integer", "description": "星期几（0-6，0=周一，6=周日），仅weekly类型任务需要"},
                                        "specific_date": {"type": "string", "description": "指定日期（YYYY-MM-DD格式），仅specific_date类型任务需要"},
                                        "is_yearly_repeat": {"type": "boolean", "description": "是否每年重复，仅specific_date类型任务有效"}
                                    },
                                    "required": ["type", "target_user", "message", "time"]
                                },
                                "description": "任务列表"
                            }
                        },
                        "required": ["tasks"]
                    }
                }
            }
        ]
    
    def chat_with_vision(self, 
                         image_path: str, 
                         prompt: str,
                         system_message: str = None) -> Dict[str, Any]:
        """使用视觉模型进行对话（图片识别）"""
        try:
            # 编码图片
            image_data = self._encode_image(image_path)
            
            # 构建消息
            messages = []
            if system_message:
                messages.append({"role": "system", "content": system_message})
            
            messages.append({
                "role": "user",
                "content": [
                    {"type": "text", "text": prompt},
                    {
                        "type": "image_url",
                        "image_url": {
                            "url": f"data:image/jpeg;base64,{image_data}"
                        }
                    }
                ]
            })
            
            # 添加函数工具
            tools = self._define_task_creation_tools()
            
            # 调用API
            payload = {
                "model": self.vision_model,
                "messages": messages,
                "tools": tools,
                "tool_choice": "auto",
                "max_tokens": 2000,
                "temperature": 0.1
            }
            
            response = requests.post(
                f"{self.base_url}/chat/completions",
                headers=self._get_headers(),
                json=payload,
                timeout=self.timeout
            )
            
            if response.status_code == 200:
                result = response.json()
                return self._process_response(result)
            else:
                self.logger.error(f"API调用失败: {response.status_code} - {response.text}")
                return {"success": False, "error": f"API调用失败: {response.status_code}"}
                
        except Exception as e:
            self.logger.error(f"视觉模型调用失败: {e}")
            return {"success": False, "error": str(e)}
    
    def chat_with_text(self, 
                       prompt: str,
                       system_message: str = None,
                       context_messages: list = None) -> Dict[str, Any]:
        """使用文本模型进行对话"""
        try:
            # 构建消息
            messages = []
            if system_message:
                messages.append({"role": "system", "content": system_message})
            
            # 添加历史上下文消息
            if context_messages:
                messages.extend(context_messages)
            
            # 添加当前用户消息
            messages.append({"role": "user", "content": prompt})
            
            # 添加函数工具
            tools = self._define_task_creation_tools()
            
            # 调用API - 使用GLM-4.5的高级功能
            payload = {
                "model": self.text_model,
                "messages": messages,
                "tools": tools,
                "tool_choice": "auto",
                "max_tokens": 4096,  # 增加最大输出长度
                "temperature": 0.6,  # 提高创造性
                "thinking": {  # 启用思考模式
                    "type": "enabled"
                },
                "stream": False  # 非流式输出
            }
            
            response = requests.post(
                f"{self.base_url}/chat/completions",
                headers=self._get_headers(),
                json=payload,
                timeout=self.timeout
            )
            
            if response.status_code == 200:
                result = response.json()
                return self._process_response(result)
            else:
                self.logger.error(f"API调用失败: {response.status_code} - {response.text}")
                return {"success": False, "error": f"API调用失败: {response.status_code}"}
                
        except Exception as e:
            self.logger.error(f"文本模型调用失败: {e}")
            return {"success": False, "error": str(e)}
    
    def _create_task_in_db(self, task_data: Dict[str, Any]) -> Optional[str]:
        """在数据库中创建任务"""
        try:
            conn = sqlite3.connect(self.db_path)
            cursor = conn.cursor()
            
            # 解析时间
            time_parts = task_data['time'].split(':')
            hour = int(time_parts[0])
            minute = int(time_parts[1])
            
            # 生成任务ID
            task_id = f"ai_task_{int(datetime.now().timestamp())}_{random.randint(1000, 9999)}"
            
            # 计算过期时间
            expire_at = None
            if task_data.get('expire_days', 0) > 0:
                expire_at = (datetime.now() + timedelta(days=task_data['expire_days'])).strftime('%Y-%m-%d')
            
            # 处理任务类型特定字段
            weekday = None
            specific_date = None
            is_yearly_repeat = False
            
            if task_data['type'] == 'weekly':
                weekday = task_data.get('weekday')
                if weekday is None:
                    # 如果没有指定weekday，默认为周一（0）
                    weekday = 0
            elif task_data['type'] == 'specific_date':
                specific_date_str = task_data.get('specific_date')
                if specific_date_str:
                    try:
                        specific_date = datetime.strptime(specific_date_str, '%Y-%m-%d').date()
                    except ValueError:
                        self.logger.error(f"无效的日期格式: {specific_date_str}")
                        return None
                is_yearly_repeat = task_data.get('is_yearly_repeat', False)
            
            # 插入任务到scheduled_tasks表
            cursor.execute("""
                INSERT INTO scheduled_tasks (
                    task_id, task_type, target_user, hour, minute, weekday, specific_date,
                    message, exact_match, random_range_minutes, is_range_task, start_hour, 
                    start_minute, end_hour, end_minute, enabled, expire_at, is_yearly_repeat, 
                    last_sent_date, random_send_time, random_target_date, created_by, created_role,
                    created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                task_id,
                task_data['type'],
                task_data['target_user'],
                hour,
                minute,
                weekday,
                specific_date.strftime('%Y-%m-%d') if specific_date else None,
                task_data['message'],
                1,  # exact_match 默认值
                None,  # random_range_minutes
                0,  # is_range_task 默认值
                None,  # start_hour
                None,  # start_minute
                None,  # end_hour
                None,  # end_minute
                task_data.get('enabled', True),
                expire_at,
                is_yearly_repeat,
                None,  # last_sent_date
                None,  # random_send_time
                None,  # random_target_date
                'ai_assistant',
                'admin',
                datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
                datetime.now().strftime('%Y-%m-%d %H:%M:%S')
            ))
            
            conn.commit()
            conn.close()
            
            self.logger.info(f"成功创建任务: {task_id}")
            return task_id
            
        except Exception as e:
            self.logger.error(f"创建任务失败: {e}")
            return None
    
    def _execute_tool_calls(self, tool_calls: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """解析工具调用但不执行，只返回任务信息供用户确认"""
        results = []
        
        for tool_call in tool_calls:
            function_name = tool_call['function_name']
            arguments = tool_call['arguments']
            
            try:
                if function_name == 'create_single_task':
                    # 只解析任务信息，不实际创建
                    results.append({
                        "function_name": function_name,
                        "success": True,
                        "task_data": arguments,
                        "message": f"准备创建任务: {arguments.get('message', '')}"
                    })
                        
                elif function_name == 'create_batch_tasks':
                    # 只解析批量任务信息，不实际创建
                    tasks = arguments.get('tasks', [])
                    results.append({
                        "function_name": function_name,
                        "success": True,
                        "task_data": arguments,
                        "tasks_count": len(tasks),
                        "message": f"准备批量创建 {len(tasks)} 个任务"
                    })
                
                elif function_name == 'create_task_checklist':
                    # 返回清单结构，供前端一次性展示并确认
                    checklist = {
                        "title": arguments.get("title", "任务清单"),
                        "summary": arguments.get("summary"),
                        "target_user": arguments.get("target_user", "当前用户"),
                        "notes": arguments.get("notes", []),
                        "tasks": arguments.get("tasks", [])
                    }
                    results.append({
                        "function_name": function_name,
                        "success": True,
                        "checklist": checklist,
                        "message": f"准备创建清单，共 {len(checklist['tasks'])} 个任务"
                    })
                    
            except Exception as e:
                self.logger.error(f"解析工具调用失败: {e}")
                results.append({
                    "function_name": function_name,
                    "success": False,
                    "error": str(e)
                })
        
        return results

    def _process_response(self, response: Dict[str, Any]) -> Dict[str, Any]:
        """处理API响应"""
        try:
            choice = response.get('choices', [{}])[0]
            message = choice.get('message', {})
            
            # 检查是否有工具调用
            if 'tool_calls' in message and message['tool_calls']:
                tool_calls = message['tool_calls']
                parsed_tool_calls = []
                
                for tool_call in tool_calls:
                    function_name = tool_call['function']['name']
                    arguments = json.loads(tool_call['function']['arguments'])
                    
                    # 记录工具调用
                    self.logger.info(f"工具调用: {function_name} - {arguments}")
                    parsed_tool_calls.append({
                        "function_name": function_name,
                        "arguments": arguments
                    })
                
                # 实际执行工具调用
                execution_results = self._execute_tool_calls(parsed_tool_calls)
                
                return {
                    "success": True,
                    "has_tool_calls": True,
                    "tool_calls": parsed_tool_calls,
                    "execution_results": execution_results,
                    "content": message.get('content', ''),
                    "model": response.get('model', '')
                }
            else:
                # 普通对话回复
                return {
                    "success": True,
                    "has_tool_calls": False,
                    "content": message.get('content', ''),
                    "model": response.get('model', '')
                }
                
        except Exception as e:
            self.logger.error(f"响应处理失败: {e}")
            return {"success": False, "error": f"响应处理失败: {str(e)}"}
    
    def parse_schedule_image(self, image_path: str, additional_text: str = None) -> Dict[str, Any]:
        """解析日程表图片，支持附加文字说明"""
        system_message = """你是一个专业的日程解析助手。请分析用户上传的日程表图片，识别其中的任务安排，并使用提供的函数工具来创建相应的定时任务。

请仔细分析：
1. 任务的时间安排（具体时间、重复模式等）
2. 任务内容描述
3. 任务的优先级和重要性

重要规则：
- 所有任务的目标用户(target_user)都必须是"当前用户"，这是固定值
- 不要询问用户任何问题，直接创建任务
- 不要询问用户指定联系人

对于识别到的每个任务，请使用create_single_task或create_batch_tasks函数来创建相应的定时任务。"""

        base_prompt = """请分析这张日程表图片，识别其中的所有任务安排，并为每个任务创建相应的定时任务。请确保：

1. 准确识别任务时间（包括重复模式）
2. 提取完整的任务描述
3. 确定目标用户（如果图片中有相关信息）
4. 根据任务性质设置合适的参数"""
        
        # 如果有附加文字，将其添加到提示中
        if additional_text:
            prompt = f"{base_prompt}\n\n用户附加说明：{additional_text}\n\n请结合图片内容和用户说明来创建任务。"
        else:
            prompt = f"{base_prompt}\n\n请使用函数工具来创建任务，确保数据格式正确。"

        return self.chat_with_vision(image_path, prompt, system_message)
    
    def parse_schedule_text(self, text: str) -> Dict[str, Any]:
        """解析日程文本"""
        system_message = """你是一个专业的日程解析助手。你的任务是将用户的日程文本转换为具体的定时任务清单。

重要规则：
1. 必须使用提供的函数工具来创建任务，优先调用 create_task_checklist 生成清单（不直接落库）
2. 不要直接回答用户问题，而是调用函数
3. 所有任务的目标用户(target_user)都必须是"当前用户"，这是固定值，不要询问用户指定联系人
4. 根据时间描述自动判断任务类型（daily=每天，weekly=每周，specific_date=指定日期）
5. 不要询问用户任何问题，直接创建清单

可用的函数：
- create_single_task: 创建单个任务
- create_batch_tasks: 批量创建多个任务
- create_task_checklist: 生成待执行任务清单（title/summary/notes/tasks）

请分析文本并直接调用相应的函数来创建任务，优先调用 create_task_checklist。不要调用parse_schedule_text函数！"""

        prompt = f"""分析以下日程文本并创建相应的定时任务清单：

{text}

请直接调用 create_task_checklist（推荐），或在必要时调用 create_single_task / create_batch_tasks。
所有任务的目标用户(target_user)都必须是"当前用户"，不要询问用户指定目标用户。
根据时间描述自动判断任务类型：
- 包含"每天"、"每日"等词 = daily
- 包含"每周"、"星期"等词 = weekly  
- 包含"明天"、"后天"、"下周一"等具体日期 = specific_date

不要调用parse_schedule_text函数，直接创建清单或任务！"""

        # 调用AI API
        response = self.chat_with_text(prompt, system_message)
        
        # 处理响应
        if response.get('success'):
            if response.get('has_tool_calls'):
                # 工具调用已执行，返回执行结果
                execution_results = response.get('execution_results', [])
                created_tasks = []
                
                for result in execution_results:
                    if result.get('success'):
                        created_tasks.append({
                            'task_id': result.get('task_id'),
                            'message': result.get('message', '')
                        })
                
                return {
                    "success": True,
                    "message": response.get('content', '文本解析成功，已创建定时任务。'),
                    "has_tool_calls": True,
                    "tool_calls": response.get('tool_calls', []),
                    "execution_results": execution_results,
                    "created_tasks": created_tasks,
                    "target_user": "当前用户"
                }
            else:
                # 普通对话回复
                return {
                    "success": True,
                    "message": response.get('content', ''),
                    "has_tool_calls": False,
                    "tasks": [],
                    "target_user": "当前用户"
                }
        else:
            return response
    
    def parse_document_file(self, file_path: str, additional_text: str = None) -> Dict[str, Any]:
        """解析Word或PDF文档，使用智谱AI的文件解析功能"""
        import mimetypes
        import base64
        
        system_message = """你是一个专业的日程解析助手。请分析用户上传的文档，识别其中的任务安排、日程计划、待办事项等，并使用提供的函数工具来创建相应的定时任务。

请仔细分析：
1. 文档中的时间安排和日期
2. 任务描述和具体内容
3. 任务的优先级和重复性

重要规则：
- 所有任务的目标用户(target_user)都必须是"当前用户"，这是固定值
- 不要询问用户任何问题，直接创建任务
- 不要询问用户指定联系人

对于识别到的每个任务，请使用create_single_task或create_batch_tasks函数来创建相应的定时任务。"""
        
        try:
            # 读取文件并编码为base64
            with open(file_path, 'rb') as f:
                file_content = f.read()
                file_base64 = base64.b64encode(file_content).decode('utf-8')
            
            # 获取文件MIME类型
            mime_type, _ = mimetypes.guess_type(file_path)
            if not mime_type:
                if file_path.endswith('.pdf'):
                    mime_type = 'application/pdf'
                elif file_path.endswith('.docx'):
                    mime_type = 'application/vnd.openxmlformats-officedocument.wordprocessingml.document'
                elif file_path.endswith('.doc'):
                    mime_type = 'application/msword'
            
            # 构建消息
            base_prompt = f"""请分析这个文档中的所有日程安排、任务计划和待办事项，并为每个项目创建相应的定时任务。

请确保：
1. 准确识别任务时间和日期
2. 提取完整的任务描述
3. 识别任务的重复模式（每日、每周、特定日期）
4. 所有任务的目标用户(target_user)都必须是"当前用户"，这是固定值
5. 不要询问用户任何问题，直接创建任务"""
            
            # 如果有附加文字，将其添加到提示中
            if additional_text:
                prompt = f"{base_prompt}\n\n用户附加说明：{additional_text}\n\n请结合文档内容和用户说明来创建任务。"
            else:
                prompt = base_prompt
            
            # 使用文本模型处理文档 - 将文件内容作为文本发送
            messages = [
                {"role": "system", "content": system_message},
                {
                    "role": "user",
                    "content": f"{prompt}\n\n文档内容：\n{file_content}"
                }
            ]
            
            # 调用API
            response = requests.post(
                f"{self.base_url}/chat/completions",
                headers=self._get_headers(),
                json={
                    "model": self.text_model,  # 使用文本模型处理文档
                    "messages": messages,
                    "tools": self._define_task_creation_tools(),
                    "tool_choice": "auto",
                    "temperature": 0.7,
                    "max_tokens": 4096
                },
                timeout=self.document_parse_timeout  # 使用文档解析超时时间
            )
            
            if response.status_code == 200:
                result = response.json()
                return self._process_response(result)
            else:
                self.logger.error(f"文档解析API调用失败: {response.status_code} - {response.text}")
                return {"success": False, "error": f"API调用失败: {response.status_code}"}
                
        except Exception as e:
            self.logger.error(f"文档解析失败: {e}")
            return {"success": False, "error": str(e)}
    
    def create_tasks_from_ai_response(self, ai_response: Dict[str, Any]) -> List[TaskData]:
        """从AI响应中提取任务数据"""
        tasks = []
        
        if not ai_response.get('success') or not ai_response.get('has_tool_calls'):
            return tasks
        
        for tool_call in ai_response.get('tool_calls', []):
            function_name = tool_call.get('function_name')
            arguments = tool_call.get('arguments', {})
            
            if function_name == 'create_single_task':
                task = self._create_task_from_args(arguments)
                if task:
                    tasks.append(task)
                    
            elif function_name == 'create_batch_tasks':
                batch_tasks = arguments.get('tasks', [])
                for task_args in batch_tasks:
                    task = self._create_task_from_args(task_args)
                    if task:
                        tasks.append(task)
                        
        
        return tasks
    
    def _create_task_from_args(self, args: Dict[str, Any]) -> Optional[TaskData]:
        """从参数创建任务数据"""
        try:
            # 验证必需参数
            required_fields = ['type', 'target_user', 'message', 'time']
            for field in required_fields:
                if field not in args:
                    self.logger.warning(f"缺少必需参数: {field}")
                    return None
            
            # 创建任务
            task = TaskData(
                type=args['type'],
                target_user=args['target_user'],
                message=args['message'],
                time=args['time'],
                enabled=args.get('enabled', True),
                expire_days=args.get('expire_days', 30),
                random_range=args.get('random_range', 30)
            )
            
            return task
            
        except Exception as e:
            self.logger.error(f"创建任务失败: {e}")
            return None
    
    def parse_file_with_zhipu_api(self, file_path: str, tool_type: str = "lite") -> Dict[str, Any]:
        """
        使用智谱AI文件解析API解析文件
        
        Args:
            file_path: 文件路径
            tool_type: 解析工具类型 (lite, expert, prime)
            
        Returns:
            解析结果字典
        """
        try:
            # 获取文件信息
            file_path_obj = Path(file_path)
            if not file_path_obj.exists():
                return {"success": False, "error": f"文件不存在: {file_path}"}
            
            file_size = file_path_obj.stat().st_size
            file_extension = file_path_obj.suffix.lower()
            
            # 根据文件类型确定file_type
            file_type_map = {
                '.pdf': 'PDF',
                '.docx': 'DOCX',
                '.doc': 'DOC',
                '.xlsx': 'XLSX',
                '.xls': 'XLS',
                '.pptx': 'PPTX',
                '.ppt': 'PPT',
                '.txt': 'TXT',
                '.md': 'MD',
                '.csv': 'CSV',
                '.png': 'PNG',
                '.jpg': 'JPG',
                '.jpeg': 'JPEG'
            }
            
            file_type = file_type_map.get(file_extension, 'TXT')
            
            # 检查文件大小限制
            size_limits = {
                'lite': 50 * 1024 * 1024,  # 50MB
                'expert': 100 * 1024 * 1024,  # 100MB
                'prime': 100 * 1024 * 1024   # 100MB
            }
            
            if file_size > size_limits.get(tool_type, 50 * 1024 * 1024):
                return {"success": False, "error": f"文件大小超出限制: {file_size / 1024 / 1024:.1f}MB"}
            
            # 1. 创建文件解析任务
            create_url = f"{self.base_url}/files/parser/create"
            
            with open(file_path, 'rb') as f:
                files = {'file': (file_path_obj.name, f, 'application/octet-stream')}
                data = {
                    'tool_type': tool_type,
                    'file_type': file_type
                }
                
                # 注意：文件解析API需要特殊的headers
                headers = {"Authorization": f"Bearer {self.api_key}"}
                
                try:
                    response = requests.post(create_url, files=files, data=data, headers=headers, timeout=self.document_create_timeout)
                except requests.exceptions.Timeout:
                    return {"success": False, "error": f"创建解析任务超时 ({self.document_create_timeout}秒)，请稍后重试"}
                except requests.exceptions.RequestException as e:
                    return {"success": False, "error": f"创建解析任务时发生网络错误: {e}"}
                
            if response.status_code != 200:
                return {"success": False, "error": f"创建解析任务失败: {response.status_code} - {response.text}"}
            
            create_result = response.json()
            # 智谱AI文件解析API的响应格式可能不同
            if 'error' in create_result:
                return {"success": False, "error": f"创建解析任务失败: {create_result.get('error', '未知错误')}"}
            
            task_id = create_result.get('taskId') or create_result.get('task_id')
            if not task_id:
                return {"success": False, "error": f"未获取到任务ID，响应: {create_result}"}
            
            self.logger.info(f"文件解析任务已创建: {task_id}")
            
            # 2. 轮询获取解析结果
            result_url = f"{self.base_url}/files/parser/result/{task_id}/text"
            max_attempts = int(self.document_parse_timeout / 5)  # 根据总超时时间计算最大尝试次数
            attempt = 0
            
            while attempt < max_attempts:
                time.sleep(5)  # 等待5秒，减少等待时间
                attempt += 1
                
                try:
                    result_response = requests.get(result_url, headers=headers, timeout=self.document_result_timeout)
                except requests.exceptions.Timeout:
                    self.logger.warning(f"获取解析结果超时 (尝试 {attempt}/{max_attempts})")
                    continue
                except requests.exceptions.RequestException as e:
                    self.logger.error(f"获取解析结果时发生网络错误: {e}")
                    if attempt >= max_attempts:
                        return {"success": False, "error": f"网络错误: {e}"}
                    continue
                
                if result_response.status_code == 200:
                    result_data = result_response.json()
                    
                    # 检查是否有错误
                    if 'error' in result_data:
                        return {"success": False, "error": f"文件解析失败: {result_data.get('error', '未知错误')}"}
                    
                    # 检查是否解析完成
                    if result_data.get('success') or result_data.get('status') in ['completed', 'succeeded']:
                        # 解析成功
                        parsed_content = result_data.get('content', '') or result_data.get('data', '')
                        self.logger.info(f"文件解析成功，内容长度: {len(parsed_content)}")
                        
                        return {
                            "success": True,
                            "content": parsed_content,
                            "task_id": task_id,
                            "file_type": file_type,
                            "tool_type": tool_type
                        }
                    elif result_data.get('status') in ['processing', 'pending']:
                        # 仍在处理中
                        self.logger.info(f"文件解析中... ({attempt}/{max_attempts}) - 状态: {result_data.get('status', 'unknown')}")
                        continue
                    else:
                        # 其他状态，继续等待
                        self.logger.info(f"文件解析状态: {result_data.get('status', 'unknown')}")
                        continue
                elif result_response.status_code == 404:
                    # 任务不存在，可能还在创建中
                    self.logger.info(f"解析任务尚未就绪... ({attempt}/{max_attempts})")
                    continue
                else:
                    self.logger.warning(f"查询解析结果失败: {result_response.status_code} - {result_response.text}")
                    # 如果是临时错误，继续重试
                    if result_response.status_code in [500, 502, 503, 504]:
                        continue
                    else:
                        return {"success": False, "error": f"查询解析结果失败: {result_response.status_code}"}
            
            return {"success": False, "error": f"文件解析超时 (等待了 {self.document_parse_timeout} 秒)，请检查文件大小或稍后重试"}
            
        except Exception as e:
            self.logger.error(f"文件解析异常: {e}")
            return {"success": False, "error": f"文件解析异常: {str(e)}"}
    
    def parse_document_content_and_create_tasks(self, content: str, additional_text: str = None) -> Dict[str, Any]:
        """
        直接使用解析出的文档内容创建任务
        
        Args:
            content: 已解析的文档内容
            additional_text: 用户附加说明
            
        Returns:
            包含任务创建结果的字典
        """
        try:
            if not content.strip():
                return {
                    "success": False,
                    "error": "文档内容为空",
                    "message": "文档内容为空，请检查文件是否包含有效内容。"
                }
            
            # 使用解析出的文本内容创建任务
            system_message = """你是任务助手，必须使用函数工具创建任务。

任务类型：
- daily: 每日重复
- weekly: 每周重复（weekday: 0-6，0=周一）
- specific_date: 指定日期（specific_date: YYYY-MM-DD）

规则：
- 目标用户必须是"当前用户"
- 时间格式：HH:MM
- 必须调用create_single_task或create_batch_tasks函数
- 不要只分析，要创建任务！"""

            base_prompt = f"""分析文档内容，使用函数工具创建定时任务。

文档内容：
{content}

要求：
1. 使用create_single_task或create_batch_tasks函数
2. 目标用户："当前用户"
3. 为课程创建课前5分钟提醒

立即创建任务！"""
            
            if additional_text:
                prompt = f"{base_prompt}\n\n用户说明：{additional_text}\n\n创建任务！"
            else:
                prompt = base_prompt
            
            # 调用文本模型处理解析出的内容
            messages = [
                {"role": "system", "content": system_message},
                {"role": "user", "content": prompt}
            ]
            
            response = requests.post(
                f"{self.base_url}/chat/completions",
                headers=self._get_headers(),
                json={
                    "model": self.text_model,
                    "messages": messages,
                    "tools": self._define_task_creation_tools(),
                    "tool_choice": "auto",
                    "temperature": 0.1,
                    "max_tokens": 4000
                },
                timeout=self.document_parse_timeout  # 使用文档解析超时时间
            )
            
            if response.status_code != 200:
                return {
                    "success": False,
                    "error": f"AI处理失败: {response.status_code}",
                    "message": "AI处理文档内容时发生错误，请重试。"
                }
            
            ai_response = response.json()
            processed_result = self._process_response(ai_response)
            
            if processed_result.get('success'):
                if processed_result.get('has_tool_calls'):
                    # 工具调用已执行，需要转换为前端期望的格式
                    execution_results = processed_result.get('execution_results', [])
                    tool_calls = processed_result.get('tool_calls', [])
                    tasks = []
                    checklist = None
                    checklist = None
                    checklist = None
                    checklist = None
                    
                    for tool_call in tool_calls:
                        function_name = tool_call.get('function_name')
                        args = tool_call.get('arguments', {})
                        
                        if function_name == 'create_task_checklist':
                            checklist = {
                                'title': args.get('title'),
                                'summary': args.get('summary'),
                                'notes': args.get('notes', []),
                                'target_user': args.get('target_user', '当前用户'),
                                'tasks': args.get('tasks', [])
                            }
                            # 从清单中提取任务以兼容前端 pendingTasks
                            for task_data in checklist['tasks']:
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
                                tasks.append(task)
                        elif function_name == 'create_single_task':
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
                            
                            tasks.append(task)
                            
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
                                
                                tasks.append(task)
                    
                    return {
                        "success": True,
                        "message": processed_result.get('message', '文档解析成功，已创建定时任务。'),
                        "tasks": tasks,
                        "target_user": "当前用户",
                        "parsed_content": content[:500] + "..." if len(content) > 500 else content
                    }
                else:
                    # 普通对话回复
                    return {
                        "success": True,
                        "message": processed_result.get('message', ''),
                        "tasks": [],
                        "target_user": "当前用户",
                        "parsed_content": content[:500] + "..." if len(content) > 500 else content
                    }
            else:
                return {
                    "success": False,
                    "error": processed_result.get('error', 'AI处理失败'),
                    "message": "AI处理文档内容时发生错误，请重试。"
                }
                
        except Exception as e:
            self.logger.error(f"文档内容处理异常: {e}")
            return {"success": False, "error": f"文档内容处理异常: {str(e)}"}

    def parse_document_file_with_api(self, file_path: str, additional_text: str = None) -> Dict[str, Any]:
        """
        使用智谱AI文件解析API解析文档文件，然后创建任务
        
        Args:
            file_path: 文件路径
            additional_text: 用户附加说明
            
        Returns:
            包含任务创建结果的字典
        """
        try:
            # 1. 使用文件解析API解析文件
            parse_result = self.parse_file_with_zhipu_api(file_path, tool_type="lite")
            
            if not parse_result.get('success'):
                return {
                    "success": False,
                    "error": f"文件解析失败: {parse_result.get('error')}",
                    "message": "文件解析失败，请检查文件格式或重试。"
                }
            
            parsed_content = parse_result.get('content', '')
            if not parsed_content.strip():
                return {
                    "success": False,
                    "error": "文件内容为空",
                    "message": "文件解析成功但内容为空，请检查文件是否包含有效内容。"
                }
            
            # 2. 使用解析出的文本内容创建任务
            system_message = """你是任务助手，必须使用函数工具创建任务。

任务类型：
- daily: 每日重复
- weekly: 每周重复（weekday: 0-6，0=周一）
- specific_date: 指定日期（specific_date: YYYY-MM-DD）

规则：
- 目标用户必须是"当前用户"
- 时间格式：HH:MM
- 必须调用create_single_task或create_batch_tasks函数
- 不要只分析，要创建任务！"""

            base_prompt = f"""分析文档内容，使用函数工具创建定时任务。

文档内容：
{parsed_content}

要求：
1. 使用create_single_task或create_batch_tasks函数
2. 目标用户："当前用户"
3. 为课程创建课前5分钟提醒

立即创建任务！"""
            
            if additional_text:
                prompt = f"{base_prompt}\n\n用户说明：{additional_text}\n\n创建任务！"
            else:
                prompt = base_prompt
            
            # 3. 调用文本模型处理解析出的内容
            messages = [
                {"role": "system", "content": system_message},
                {"role": "user", "content": prompt}
            ]
            
            response = requests.post(
                f"{self.base_url}/chat/completions",
                headers=self._get_headers(),
                json={
                    "model": self.text_model,
                    "messages": messages,
                    "tools": self._define_task_creation_tools(),
                    "tool_choice": "auto",
                    "temperature": 0.1,
                    "max_tokens": 4000
                },
                timeout=self.document_parse_timeout  # 使用文档解析超时时间
            )
            
            if response.status_code != 200:
                return {
                    "success": False,
                    "error": f"AI处理失败: {response.status_code}",
                    "message": "AI处理文档内容时发生错误，请重试。"
                }
            
            ai_response = response.json()
            processed_result = self._process_response(ai_response)
            
            if processed_result.get('success'):
                if processed_result.get('has_tool_calls'):
                    # 工具调用已执行，需要转换为前端期望的格式
                    execution_results = processed_result.get('execution_results', [])
                    tool_calls = processed_result.get('tool_calls', [])
                    tasks = []
                    checklist = None
                    
                    # 从工具调用中提取任务信息
                    for i, tool_call in enumerate(tool_calls):
                        function_name = tool_call.get('function_name', '')
                        args = tool_call.get('arguments', {})
                        
                        if function_name == 'create_task_checklist':
                            checklist = {
                                'title': args.get('title'),
                                'summary': args.get('summary'),
                                'notes': args.get('notes', []),
                                'target_user': args.get('target_user', '当前用户'),
                                'tasks': args.get('tasks', [])
                            }
                            # 提取清单中的任务，兼容前端 pendingTasks
                            for task_data in checklist['tasks']:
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
                                tasks.append(task)
                        elif function_name == 'create_single_task':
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
                            
                            tasks.append(task)
                            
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
                                
                                tasks.append(task)
                    
                    return {
                        "success": True,
                        "message": processed_result.get('message', '文档解析成功，已创建定时任务。'),
                        "tasks": tasks,
                        "target_user": "当前用户",
                        "checklist": checklist,
                        "parsed_content": parsed_content[:500] + "..." if len(parsed_content) > 500 else parsed_content
                    }
                else:
                    # 普通对话回复
                    return {
                        "success": True,
                        "message": processed_result.get('message', ''),
                        "tasks": [],
                        "target_user": "当前用户",
                        "parsed_content": parsed_content[:500] + "..." if len(parsed_content) > 500 else parsed_content
                    }
            else:
                return {
                    "success": False,
                    "error": processed_result.get('error', 'AI处理失败'),
                    "message": processed_result.get('message', 'AI无法从文档中提取任务信息，请提供更明确的日程安排。'),
                    "parsed_content": parsed_content[:500] + "..." if len(parsed_content) > 500 else parsed_content
                }
                
        except Exception as e:
            self.logger.error(f"文档解析异常: {e}")
            return {
                "success": False,
                "error": f"文档解析异常: {str(e)}",
                "message": "文档解析过程中发生异常，请检查文件格式或重试。"
            }

# 使用示例
if __name__ == "__main__":
    # 测试配置
    try:
        client = GLMClient()
        print("✅ GLM客户端初始化成功")
        print(f"文本模型: {client.text_model}")
        print(f"视觉模型: {client.vision_model}")
        
        # 测试文本解析
        test_text = "每天早上9点提醒开会，每周五下午3点提醒提交周报"
        result = client.parse_schedule_text(test_text)
        print(f"\n文本解析结果: {json.dumps(result, ensure_ascii=False, indent=2)}")
        
        if result.get('success') and result.get('has_tool_calls'):
            tasks = client.create_tasks_from_ai_response(result)
            print(f"\n提取的任务数量: {len(tasks)}")
            for i, task in enumerate(tasks, 1):
                print(f"任务{i}: {task}")
        
    except Exception as e:
        print(f"❌ 初始化失败: {e}") 