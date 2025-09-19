"""
AI批量导入路由处理
"""
import os
import json
import logging
from flask import Blueprint, request, jsonify, session
from functools import wraps
from werkzeug.utils import secure_filename
from webapp.utils.batch_import_manager import BatchImportManager

# 创建蓝图
ai_import_bp = Blueprint('ai_import', __name__, url_prefix='/admin/ai/import')

# 配置日志
logger = logging.getLogger(__name__)

# 允许的文件扩展名
ALLOWED_EXTENSIONS = {'txt', 'md', 'json', 'csv', 'jpg', 'jpeg', 'png', 'bmp', 'gif', 'webp', 'pdf', 'doc', 'docx'}

def allowed_file(filename):
    """检查文件扩展名是否允许"""
    return '.' in filename and filename.rsplit('.', 1)[1].lower() in ALLOWED_EXTENSIONS

def admin_required(f):
    """管理员权限装饰器"""
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if not session.get('admin_logged_in'):
            return jsonify({'success': False, 'error': '需要管理员权限'}), 403
        return f(*args, **kwargs)
    return decorated_function

@ai_import_bp.route('/text', methods=['POST'])
@admin_required
def import_from_text():
    """文本导入接口"""
    try:
        data = request.get_json()
        text = data.get('text', '').strip()
        target_user = data.get('target_user', '').strip()
        
        if not text:
            return jsonify({'success': False, 'error': '请提供日程描述文本'})
        
        if not target_user:
            return jsonify({'success': False, 'error': '请提供目标用户'})
        
        # 创建批量导入管理器
        manager = BatchImportManager()
        
        # 执行导入
        result = manager.import_from_text(text, target_user)
        
        if result['success']:
            # 格式化任务数据用于前端显示
            tasks = []
            for task in result.get('tasks', []):
                tasks.append({
                    'type': task.get('type', 'unknown'),
                    'time': task.get('time', ''),
                    'message': task.get('message', '')
                })
            
            return jsonify({
                'success': True,
                'saved_count': result.get('saved_count', 0),
                'tasks': tasks,
                'message': f"成功导入 {result.get('saved_count', 0)} 个任务"
            })
        else:
            return jsonify({
                'success': False,
                'error': result.get('error', '导入失败')
            })
            
    except Exception as e:
        logger.error(f"文本导入失败: {str(e)}")
        return jsonify({'success': False, 'error': f'导入失败: {str(e)}'})

@ai_import_bp.route('/file', methods=['POST'])
@admin_required
def import_from_file():
    """文件导入接口 - 支持附带文字描述"""
    try:
        # 检查文件
        if 'file' not in request.files:
            return jsonify({'success': False, 'error': '没有上传文件'})
        
        file = request.files['file']
        target_user = request.form.get('target_user', '').strip()
        additional_text = request.form.get('additional_text', '').strip()  # 获取附加的文字描述
        
        if file.filename == '':
            return jsonify({'success': False, 'error': '没有选择文件'})
        
        if not target_user:
            return jsonify({'success': False, 'error': '请提供目标用户'})
        
        if not allowed_file(file.filename):
            return jsonify({'success': False, 'error': '不支持的文件格式'})
        
        # 保存文件到临时目录
        filename = secure_filename(file.filename)
        temp_dir = os.path.join('webapp', 'temp')
        os.makedirs(temp_dir, exist_ok=True)
        filepath = os.path.join(temp_dir, filename)
        file.save(filepath)
        
        try:
            # 创建批量导入管理器
            manager = BatchImportManager()
            
            # 执行导入，传入附加文字描述
            result = manager.import_from_file(filepath, target_user, additional_text=additional_text)
            
            if result['success']:
                # 格式化任务数据
                tasks = []
                for task in result.get('tasks', []):
                    tasks.append({
                        'type': task.get('type', 'unknown'),
                        'time': task.get('time', ''),
                        'message': task.get('message', '')
                    })
                
                return jsonify({
                    'success': True,
                    'saved_count': result.get('saved_count', 0),
                    'tasks': tasks,
                    'message': f"成功导入 {result.get('saved_count', 0)} 个任务"
                })
            else:
                return jsonify({
                    'success': False,
                    'error': result.get('error', '导入失败')
                })
                
        finally:
            # 删除临时文件
            if os.path.exists(filepath):
                os.remove(filepath)
                
    except Exception as e:
        logger.error(f"文件导入失败: {str(e)}")
        return jsonify({'success': False, 'error': f'导入失败: {str(e)}'})

@ai_import_bp.route('/plan', methods=['POST'])
@admin_required
def generate_plan():
    """AI智能规划接口"""
    try:
        data = request.get_json()
        prompt = data.get('prompt', '').strip()
        schedule_type = data.get('schedule_type', 'custom')
        target_user = data.get('target_user', '').strip()
        
        if not prompt:
            return jsonify({'success': False, 'error': '请提供规划需求'})
        
        if not target_user:
            return jsonify({'success': False, 'error': '请提供目标用户'})
        
        # 创建批量导入管理器
        manager = BatchImportManager()
        
        # 根据不同类型添加更详细的提示
        enhanced_prompt = prompt
        if schedule_type == 'work':
            enhanced_prompt += " 请包含上班打卡、午休、下班打卡等工作相关提醒。"
        elif schedule_type == 'student':
            enhanced_prompt += " 请包含起床、上课、自习、运动、睡觉等学生作息。"
        elif schedule_type == 'health':
            enhanced_prompt += " 请包含运动、喝水、用餐、休息等健康相关提醒。"
        elif schedule_type == 'productivity':
            enhanced_prompt += " 请包含专注工作、休息间隔、任务复盘等高效办公提醒。"
        elif schedule_type == 'family':
            enhanced_prompt += " 请包含家务、亲子时间、家庭聚餐等家庭生活提醒。"
        
        # 执行AI生成和导入
        result = manager.import_from_text(enhanced_prompt, target_user)
        
        if result['success']:
            # 格式化任务数据
            tasks = []
            for task in result.get('tasks', []):
                tasks.append({
                    'type': task.get('type', 'unknown'),
                    'time': task.get('time', ''),
                    'message': task.get('message', '')
                })
            
            return jsonify({
                'success': True,
                'saved_count': result.get('saved_count', 0),
                'tasks': tasks,
                'message': f"AI成功生成并导入 {result.get('saved_count', 0)} 个任务"
            })
        else:
            return jsonify({
                'success': False,
                'error': result.get('error', 'AI生成失败')
            })
            
    except Exception as e:
        logger.error(f"AI规划生成失败: {str(e)}")
        return jsonify({'success': False, 'error': f'生成失败: {str(e)}'})

@ai_import_bp.route('/chat', methods=['POST'])
@admin_required
def chat_import():
    """AI对话式导入接口"""
    try:
        data = request.get_json()
        message = data.get('message', '').strip()
        target_user = data.get('target_user', '').strip()
        
        if not message:
            return jsonify({'success': False, 'error': '请输入消息'})
        
        if not target_user:
            return jsonify({'success': False, 'error': '请提供目标用户'})
        
        # 创建批量导入管理器
        manager = BatchImportManager()
        
        # 分析用户意图并生成合适的提示
        enhanced_message = message
        
        # 检测关键词并增强提示
        if '程序员' in message or '工作' in message:
            enhanced_message += " 请生成适合程序员的工作日程，包括编码时间、会议、代码审查等。"
        elif '学生' in message or '学习' in message:
            enhanced_message += " 请生成适合学生的学习日程，包括上课、自习、复习等。"
        elif '运动' in message or '健身' in message:
            enhanced_message += " 请包含运动健身相关的提醒。"
        elif '考研' in message or '考试' in message:
            enhanced_message += " 请生成考研复习计划，包含各科目学习时间。"
        
        # 执行AI生成和导入
        result = manager.import_from_text(enhanced_message, target_user)
        
        if result['success']:
            # 格式化任务数据
            tasks = []
            for task in result.get('tasks', []):
                tasks.append({
                    'type': task.get('type', 'unknown'),
                    'time': task.get('time', ''),
                    'message': task.get('message', '')
                })
            
            # 生成AI回复消息
            ai_message = f"我已经为您创建了 {result.get('saved_count', 0)} 个日程任务。"
            if tasks:
                ai_message += " 包括："
                for i, task in enumerate(tasks[:3]):  # 只显示前3个
                    ai_message += f"\n{i+1}. {task['message']} ({task['time']})"
                if len(tasks) > 3:
                    ai_message += f"\n... 以及其他 {len(tasks)-3} 个任务"
            
            return jsonify({
                'success': True,
                'saved_count': result.get('saved_count', 0),
                'tasks': tasks,
                'message': ai_message
            })
        else:
            # 生成友好的错误提示
            error_msg = result.get('error', '抱歉，我无法理解您的需求')
            ai_message = f"😔 {error_msg}。请尝试更详细地描述您的日程需求。"
            
            return jsonify({
                'success': False,
                'error': ai_message
            })
            
    except Exception as e:
        logger.error(f"AI对话导入失败: {str(e)}")
        return jsonify({
            'success': False,
            'error': f'抱歉，处理您的请求时出现了问题: {str(e)}'
        })

@ai_import_bp.route('/history', methods=['GET'])
@admin_required
def get_import_history():
    """获取导入历史"""
    try:
        manager = BatchImportManager()
        history = manager.get_import_history(limit=20)
        
        return jsonify({
            'success': True,
            'history': history
        })
        
    except Exception as e:
        logger.error(f"获取导入历史失败: {str(e)}")
        return jsonify({'success': False, 'error': str(e)})