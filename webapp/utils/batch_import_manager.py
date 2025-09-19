"""
批量导入管理器
集成GLM API和任务系统，支持多种导入方式
"""

import os
import json
import logging
import random
from typing import List, Dict, Any, Optional, Union
from pathlib import Path
from datetime import datetime, timedelta
import sqlite3

import sys
import os
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from utils.glm_api import GLMClient, TaskData

class BatchImportManager:
    """批量导入管理器"""
    
    def __init__(self, db_path: str = "wx_auto.db"):
        self.db_path = db_path
        self.glm_client = GLMClient()
        self.logger = logging.getLogger("BatchImportManager")
        
        # 支持的文件类型
        self.supported_image_types = {'.jpg', '.jpeg', '.png', '.bmp', '.gif', '.webp'}
        self.supported_text_types = {'.txt', '.md', '.json', '.csv'}
        self.supported_document_types = {'.pdf', '.doc', '.docx'}  # Word和PDF文档
        
    def import_from_file(self, file_path: str, target_user: str = None, additional_text: str = None) -> Dict[str, Any]:
        """从文件导入任务，支持附加文字描述"""
        try:
            file_path = Path(file_path)
            if not file_path.exists():
                return {"success": False, "error": "文件不存在"}
            
            # 根据文件类型选择导入方式
            if file_path.suffix.lower() in self.supported_image_types:
                return self._import_from_image(file_path, target_user, additional_text)
            elif file_path.suffix.lower() in self.supported_text_types:
                return self._import_from_text_file(file_path, target_user, additional_text)
            elif file_path.suffix.lower() in self.supported_document_types:
                return self._import_from_document(file_path, target_user, additional_text)
            else:
                return {"success": False, "error": f"不支持的文件类型: {file_path.suffix}"}
                
        except Exception as e:
            self.logger.error(f"文件导入失败: {e}")
            return {"success": False, "error": str(e)}
    
    def import_from_text(self, text: str, target_user: str = None) -> Dict[str, Any]:
        """从文本导入任务"""
        try:
            # 使用GLM API解析文本
            result = self.glm_client.parse_schedule_text(text)
            
            if not result.get('success'):
                return result
            
            # 提取任务数据
            tasks = self.glm_client.create_tasks_from_ai_response(result)
            
            if not tasks:
                return {"success": False, "error": "未能从文本中提取到有效任务"}
            
            # 设置默认目标用户
            if target_user:
                for task in tasks:
                    if task.target_user in ["默认用户", "当前用户"]:
                        task.target_user = target_user
            
            # 保存任务到数据库
            saved_tasks = self._save_tasks_to_db(tasks)
            
            return {
                "success": True,
                "message": f"成功导入 {len(saved_tasks)} 个任务",
                "tasks": saved_tasks,
                "total_count": len(tasks),
                "saved_count": len(saved_tasks)
            }
            
        except Exception as e:
            self.logger.error(f"文本导入失败: {e}")
            return {"success": False, "error": str(e)}
    
    def _import_from_image(self, image_path: Path, target_user: str = None, additional_text: str = None) -> Dict[str, Any]:
        """从图片导入任务，支持附加文字描述"""
        try:
            # 使用GLM视觉模型解析图片，传入附加文字
            result = self.glm_client.parse_schedule_image(str(image_path), additional_text)
            
            if not result.get('success'):
                return result
            
            # 提取任务数据
            tasks = self.glm_client.create_tasks_from_ai_response(result)
            
            if not tasks:
                return {"success": False, "error": "未能从图片中识别到有效任务"}
            
            # 设置默认目标用户
            if target_user:
                for task in tasks:
                    if task.target_user in ["默认用户", "当前用户"]:
                        task.target_user = target_user
            
            # 保存任务到数据库
            saved_tasks = self._save_tasks_to_db(tasks)
            
            return {
                "success": True,
                "message": f"成功从图片导入 {len(saved_tasks)} 个任务",
                "tasks": saved_tasks,
                "total_count": len(tasks),
                "saved_count": len(saved_tasks)
            }
            
        except Exception as e:
            self.logger.error(f"图片导入失败: {e}")
            return {"success": False, "error": str(e)}
    
    def _import_from_text_file(self, file_path: Path, target_user: str = None, additional_text: str = None) -> Dict[str, Any]:
        """从文本文件导入任务，支持附加文字描述"""
        try:
            # 读取文件内容
            with open(file_path, 'r', encoding='utf-8') as f:
                content = f.read()
            
            if not content.strip():
                return {"success": False, "error": "文件内容为空"}
            
            # 如果有附加文字，将其与文件内容组合
            if additional_text:
                content = f"{additional_text}\n\n文件内容：\n{content}"
            
            # 调用文本导入方法
            return self.import_from_text(content, target_user)
            
        except Exception as e:
            self.logger.error(f"文本文件读取失败: {e}")
            return {"success": False, "error": str(e)}
    
    def _import_from_document(self, file_path: Path, target_user: str = None, additional_text: str = None) -> Dict[str, Any]:
        """从Word或PDF文档导入任务，使用智谱AI的文件解析功能"""
        try:
            # 使用GLM文档解析功能
            result = self.glm_client.parse_document_file(str(file_path), additional_text)
            
            if not result.get('success'):
                return result
            
            # 提取任务数据
            tasks = self.glm_client.create_tasks_from_ai_response(result)
            
            if not tasks:
                return {"success": False, "error": "未能从文档中提取到有效任务"}
            
            # 设置默认目标用户
            if target_user:
                for task in tasks:
                    if task.target_user in ["默认用户", "当前用户"]:
                        task.target_user = target_user
            
            # 保存任务到数据库
            saved_tasks = self._save_tasks_to_db(tasks)
            
            return {
                "success": True,
                "message": f"成功从文档导入 {len(saved_tasks)} 个任务",
                "tasks": saved_tasks,
                "total_count": len(tasks),
                "saved_count": len(saved_tasks)
            }
            
        except Exception as e:
            self.logger.error(f"文档导入失败: {e}")
            return {"success": False, "error": str(e)}
    
    def _save_tasks_to_db(self, tasks: List[TaskData]) -> List[Dict[str, Any]]:
        """保存任务到数据库"""
        saved_tasks = []
        
        for task in tasks:
            try:
                # 构建任务数据
                task_data = {
                    'type': task.type,
                    'target_user': task.target_user,
                    'message': task.message,
                    'time': task.time,
                    'enabled': task.enabled,
                    'expire_days': task.expire_days,
                    'random_range': task.random_range,
                    'created_at': datetime.now().isoformat()
                }
                
                # 保存到数据库
                task_id = self._insert_task_to_db(task_data)
                
                if task_id:
                    task_data['id'] = task_id
                    saved_tasks.append(task_data)
                    self.logger.info(f"任务保存成功: {task_id} - {task.message}")
                else:
                    self.logger.warning(f"任务保存失败: {task.message}")
                    
            except Exception as e:
                self.logger.error(f"保存任务失败: {e}")
                continue
        
        return saved_tasks
    
    def _insert_task_to_db(self, task_data: Dict[str, Any]) -> Optional[str]:
        """插入任务到数据库"""
        try:
            conn = sqlite3.connect(self.db_path)
            cursor = conn.cursor()
            
            # 解析时间
            time_parts = task_data['time'].split(':')
            hour = int(time_parts[0])
            minute = int(time_parts[1])
            
            # 插入任务到scheduled_tasks表
            cursor.execute("""
                INSERT INTO scheduled_tasks (
                    task_id, task_type, target_user, hour, minute, 
                    message, enabled, expire_at, created_by, created_role,
                    created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                f"batch_{int(datetime.now().timestamp())}_{random.randint(1000, 9999)}",
                task_data['type'],
                task_data['target_user'],
                hour,
                minute,
                task_data['message'],
                task_data['enabled'],
                (datetime.now() + timedelta(days=task_data['expire_days'])).strftime('%Y-%m-%d') if task_data['expire_days'] > 0 else None,
                'batch_import',
                'admin',
                task_data['created_at'],
                task_data['created_at']
            ))
            
            task_id = str(cursor.lastrowid)
            conn.commit()
            conn.close()
            
            return task_id
            
        except Exception as e:
            self.logger.error(f"数据库插入失败: {e}")
            return None
    
    def get_import_history(self, limit: int = 50) -> List[Dict[str, Any]]:
        """获取导入历史"""
        try:
            conn = sqlite3.connect(self.db_path)
            cursor = conn.cursor()
            
            cursor.execute("""
                SELECT task_id, task_type, target_user, message, 
                       hour || ':' || printf('%02d', minute) as time, 
                       enabled, expire_at, created_at
                FROM scheduled_tasks 
                WHERE created_by = 'batch_import'
                ORDER BY created_at DESC 
                LIMIT ?
            """, (limit,))
            
            rows = cursor.fetchall()
            conn.close()
            
            history = []
            for row in rows:
                            history.append({
                'id': row[0],
                'type': row[1],
                'target_user': row[2],
                'message': row[3],
                'time': row[4],
                'enabled': row[5],
                'expire_at': row[6],
                'created_at': row[7]
            })
            
            return history
            
        except Exception as e:
            self.logger.error(f"获取导入历史失败: {e}")
            return []
    
    def validate_import_data(self, tasks: List[TaskData]) -> Dict[str, Any]:
        """验证导入数据的有效性"""
        validation_result = {
            "valid": True,
            "errors": [],
            "warnings": [],
            "valid_tasks": [],
            "invalid_tasks": []
        }
        
        for i, task in enumerate(tasks):
            task_errors = []
            task_warnings = []
            
            # 验证必需字段
            if not task.type or task.type not in ['daily', 'weekly', 'specific_date']:
                task_errors.append("无效的任务类型")
            
            if not task.target_user or task.target_user.strip() == "":
                task_errors.append("目标用户不能为空")
            
            if not task.message or task.message.strip() == "":
                task_errors.append("消息内容不能为空")
            
            if not task.time or not self._is_valid_time_format(task.time):
                task_errors.append("时间格式无效，应为HH:MM格式")
            
            # 验证可选字段
            if task.expire_days < 0:
                task_warnings.append("过期天数不能为负数")
            
            if task.random_range < 0:
                task_warnings.append("随机时间范围不能为负数")
            
            # 分类任务
            if task_errors:
                validation_result["valid"] = False
                validation_result["errors"].extend([f"任务{i+1}: {error}" for error in task_errors])
                validation_result["invalid_tasks"].append(task)
            else:
                validation_result["valid_tasks"].append(task)
            
            if task_warnings:
                validation_result["warnings"].extend([f"任务{i+1}: {warning}" for warning in task_warnings])
        
        return validation_result
    
    def _is_valid_time_format(self, time_str: str) -> bool:
        """验证时间格式"""
        try:
            if ':' not in time_str:
                return False
            
            hour, minute = map(int, time_str.split(':'))
            return 0 <= hour <= 23 and 0 <= minute <= 59
        except:
            return False
    
    def get_supported_formats(self) -> Dict[str, List[str]]:
        """获取支持的导入格式"""
        return {
            "图片格式": list(self.supported_image_types),
            "文本格式": list(self.supported_text_types),
            "文本输入": ["直接输入文本"]
        }

# 使用示例
if __name__ == "__main__":
    # 测试批量导入管理器
    try:
        manager = BatchImportManager()
        print("✅ 批量导入管理器初始化成功")
        
        # 测试文本导入
        test_text = "每天早上8点提醒吃早餐，每天晚上10点提醒睡觉"
        result = manager.import_from_text(test_text, "测试用户")
        
        print(f"\n文本导入结果: {json.dumps(result, ensure_ascii=False, indent=2)}")
        
        # 获取导入历史
        history = manager.get_import_history(10)
        print(f"\n导入历史数量: {len(history)}")
        
        # 获取支持的格式
        formats = manager.get_supported_formats()
        print(f"\n支持的格式: {json.dumps(formats, ensure_ascii=False, indent=2)}")
        
    except Exception as e:
        print(f"❌ 初始化失败: {e}") 