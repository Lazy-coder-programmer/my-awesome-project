from flask import Blueprint, current_app, render_template, request, redirect, url_for, flash, session, jsonify
import datetime


service_bp = Blueprint('service', __name__, template_folder='../templates')


@service_bp.get('/')
def index():
    if session.get('service_logged_in'):
        return render_template('service/index.html')
    return redirect(url_for('service.login'))


@service_bp.get('/submit')
def submit_task_page():
    if not session.get('service_logged_in'):
        return redirect(url_for('service.login'))
    return render_template('service/index.html')


@service_bp.post('/submit')
def submit_task():
    cfg = current_app.config['WX_CFG']
    scheduler = current_app.config['WX_SCHEDULER']
    # 仅允许登录后的服务用户提交
    if not session.get('service_logged_in'):
        flash('请先登录', 'error')
        return redirect(url_for('service.login'))
    created_by = session.get('service_wechat_id') or ''

    task_id = request.form.get('task_id') or f"svc_task_{int(datetime.datetime.now().timestamp())}"
    # 强制：服务用户的任务目标为自己
    target_user = created_by
    message = request.form.get('message', '').strip()
    task_type = request.form.get('task_type', 'daily')
    exact = request.form.get('exact', 'true').lower() == 'true'

    if not created_by:
        flash('登录状态异常', 'error')
        return redirect(url_for('service.login'))

    # 目标用户已强制为当前登录用户，无需校验表单中的目标

    if request.form.get('is_range_task') == 'true':
        start_hour = int(request.form.get('start_hour', 9))
        start_minute = int(request.form.get('start_minute', 0))
        end_hour = int(request.form.get('end_hour', 18))
        end_minute = int(request.form.get('end_minute', 0))
        weekday = request.form.get('weekday')
        if task_type == 'weekly' and weekday is not None:
            scheduler.add_random_range_task(task_id, target_user, start_hour, start_minute, end_hour, end_minute, message, 'weekly', int(weekday), exact, created_by, 'service')
        else:
            scheduler.add_random_range_task(task_id, target_user, start_hour, start_minute, end_hour, end_minute, message, 'daily', None, exact, created_by, 'service')
    else:
        hour = int(request.form.get('hour', 9))
        minute = int(request.form.get('minute', 0))
        random_range_minutes = request.form.get('random_range_minutes')
        
        if task_type == 'specific_date':
            # 处理指定日期任务
            specific_date_str = request.form.get('specific_date', '').strip()
            if not specific_date_str:
                flash('指定日期任务必须设置日期', 'error')
                return redirect(url_for('service.index'))
            
            try:
                specific_date = datetime.datetime.strptime(specific_date_str, '%Y-%m-%d').date()
            except ValueError:
                flash('日期格式错误，请使用YYYY-MM-DD格式', 'error')
                return redirect(url_for('service.index'))
            
            is_yearly_repeat = request.form.get('is_yearly_repeat', 'false').lower() == 'true'
            
            scheduler.add_specific_date_task(task_id, target_user, specific_date, hour, minute, message, 
                                           exact, int(random_range_minutes) if random_range_minutes else None, 
                                           is_yearly_repeat, created_by, 'service')
        elif task_type == 'weekly':
            scheduler.add_weekly_task(task_id, target_user, int(request.form.get('weekday', 0)), hour, minute, message, exact, int(random_range_minutes) if random_range_minutes else None, created_by, 'service')
        else:
            scheduler.add_daily_task(task_id, target_user, hour, minute, message, exact, int(random_range_minutes) if random_range_minutes else None, created_by, 'service')

    flash('任务已提交', 'success')
    return redirect(url_for('service.index'))


# ============== 服务用户注册与登录 ==============

@service_bp.get('/register')
def register_page():
    return render_template('service/register.html')


@service_bp.post('/register')
def register_submit():
    db = current_app.config['WX_DB']
    listener = current_app.config['WX_LISTENER']
    form = request.form
    wechat_id = (form.get('wechat_id') or '').strip()
    nickname = (form.get('nickname') or '').strip() or wechat_id
    passkey = (form.get('passkey') or '').strip()
    service_code = (form.get('service_code') or '').strip()
    # 校验并消费一次服务码
    ok_code, msg = db.consume_service_code(service_code)
    if not ok_code:
        flash(msg or '服务码无效', 'error')
        return redirect(url_for('service.register_page'))
    if not wechat_id or not passkey:
        flash('微信号和通行密钥不能为空', 'error')
        return redirect(url_for('service.register_page'))
    # 通过监听器的方法做存在性校验
    ok = False
    try:
        # 使用与首次启动同源的存在性探测（fail_fast=True 仅用 ChatWith+子窗口）
        ok = listener._validate_target_available(wechat_id, '服务用户', fail_fast=True)
    except Exception:
        ok = False
    if not ok:
        flash('微信号不存在或无法打开会话，请确认后重试', 'error')
        return redirect(url_for('service.register_page'))
    # 注册成功后，把使用的服务码绑定到用户
    if not db.upsert_service_user(wechat_id=wechat_id, nickname=nickname, passkey=passkey, source='register', is_active=True):
        flash('保存用户失败，请稍后再试', 'error')
        return redirect(url_for('service.register_page'))
    try:
        # 绑定注册码到用户并标记 code.used_by_wechat_id
        import sqlite3
        conn = sqlite3.connect(current_app.config['WX_DB'].db_path, timeout=5)
        cur = conn.cursor()
        cur.execute('UPDATE service_users SET registered_code = ? WHERE wechat_id = ?', (service_code, wechat_id))
        cur.execute('UPDATE service_codes SET used_by_wechat_id = ? WHERE code = ?', (wechat_id, service_code))
        # 若服务码是特权码，则该用户获得特权
        cur.execute("UPDATE service_users SET is_privileged_inviter = 1 WHERE wechat_id = ? AND EXISTS (SELECT 1 FROM service_codes WHERE code = ? AND code_type = 'privileged')", (wechat_id, service_code))
        conn.commit(); conn.close()
    except Exception:
        pass
    flash('注册成功，请使用通行密钥登录', 'success')
    return redirect(url_for('service.login'))


@service_bp.get('/login')
def login():
    return render_template('service/login.html')


@service_bp.post('/login')
def login_submit():
    db = current_app.config['WX_DB']
    passkey = (request.form.get('passkey') or '').strip()
    user = db.get_service_user_by_passkey(passkey)
    if not user or not user.get('is_active'):
        flash('通行密钥无效', 'error')
        return redirect(url_for('service.login'))
    session['service_logged_in'] = True
    session['service_wechat_id'] = user['wechat_id']
    session['service_nickname'] = user.get('nickname') or user['wechat_id']
    session['service_is_privileged'] = user.get('is_privileged_inviter', False)
    flash('登录成功', 'success')
    return redirect(url_for('service.index'))


@service_bp.get('/logout')
def logout():
    session.pop('service_logged_in', None)
    session.pop('service_wechat_id', None)
    session.pop('service_nickname', None)
    session.pop('service_is_privileged', None)
    return redirect(url_for('service.login'))


# ============== 服务用户 AI 聊天（与管理员端一致的功能） ==============

# 服务器端会话存储（服务端）
_svc_ai_chat_sessions = {}

def get_svc_ai_sessions():
    return _svc_ai_chat_sessions

def cleanup_expired_svc_sessions():
    import datetime as _dt
    current_time = _dt.datetime.now()
    sessions_to_remove = []
    for sid, chat_session in _svc_ai_chat_sessions.items():
        if not sid.startswith('svc_ai_session_'):
            sessions_to_remove.append(sid)
            continue
        created_at = _dt.datetime.fromisoformat(chat_session['created_at'])
        if (current_time - created_at).total_seconds() > 86400:
            sessions_to_remove.append(sid)
    for sid in sessions_to_remove:
        try:
            del _svc_ai_chat_sessions[sid]
        except Exception:
            pass


@service_bp.get('/ai/chat')
def svc_ai_chat_page():
    if not session.get('service_logged_in'):
        return redirect(url_for('service.login'))
    return render_template('service/ai_chat.html')


@service_bp.post('/ai/chat/init')
def svc_ai_chat_init():
    if not session.get('service_logged_in'):
        if request.is_json or request.path.startswith('/service/ai/'):
            return jsonify({'success': False, 'error': '未登录，请先登录服务账户'}), 401
        return redirect(url_for('service.login'))
    try:
        import hashlib
        session.permanent = True
        current_user = session.get('service_wechat_id') or session.get('service_nickname') or '服务用户'
        user_hash = hashlib.md5(str(current_user).encode('utf-8')).hexdigest()[:8]
        persistent_session_id = f"svc_ai_session_{user_hash}"
        ai_sessions = get_svc_ai_sessions()
        force_refresh = request.get_json().get('force_refresh', False) if request.is_json else False
        cleanup_expired_svc_sessions()
        existing_session = ai_sessions.get(persistent_session_id)
        if existing_session and not force_refresh:
            session_id = persistent_session_id
            existing_session['last_accessed'] = datetime.datetime.now().isoformat()
            message = 'AI聊天会话已恢复'
        else:
            session_id = persistent_session_id
            ai_sessions[session_id] = {
                'created_at': datetime.datetime.now().isoformat(),
                'last_accessed': datetime.datetime.now().isoformat(),
                'messages': [],
                'pending_tasks': [],
                'target_user': current_user,
                'uploaded_files': {},
                'is_new_session': True
            }
            message = 'AI聊天会话已初始化'
        session['current_service_ai_session_id'] = session_id
        return jsonify({
            'success': True,
            'session_id': session_id,
            'message': message,
            'is_new_session': bool(existing_session is None or force_refresh)
        })
    except Exception as e:
        return jsonify({'success': False, 'error': f'初始化失败: {str(e)}'})


@service_bp.post('/ai/chat/send')
def svc_ai_chat_send():
    if not session.get('service_logged_in'):
        return jsonify({'success': False, 'error': '未登录，请先登录服务账户'}), 401
    try:
        data = request.get_json()
        session_id = data.get('session_id')
        message = data.get('message', '').strip()
        pending_tasks = data.get('tasks', [])
        file_id = data.get('file_id')
        if not session_id or not message:
            return jsonify({'success': False, 'error': '缺少必要参数'})
        session.permanent = True
        ai_sessions = get_svc_ai_sessions()
        cleanup_expired_svc_sessions()
        if session_id not in ai_sessions:
            return jsonify({'success': False, 'error': '会话不存在'})
        chat_session = ai_sessions[session_id]

        # 文件+说明处理（同管理员端逻辑）
        if file_id:
            uploaded_files = chat_session.get('uploaded_files', {})
            parsing_tasks = chat_session.get('parsing_tasks', {})
            if file_id not in uploaded_files:
                return jsonify({'success': False, 'error': '文件不存在或已过期'})
            file_info = uploaded_files[file_id]
            filename = file_info['filename']
            if file_id in parsing_tasks:
                from webapp.utils.async_file_parser import get_async_parser
                async_parser = get_async_parser()
                task_status = async_parser.get_task_status(parsing_tasks[file_id])
                if task_status and task_status['status'] == 'completed':
                    creation_keywords = ['创建', '生成', '设置', '设定', '添加', '建立', '下达', '导入', '转换', '转成', '保存', '提醒', '提醒我']
                    domain_keywords = ['任务', '提醒', '清单']
                    is_creation_intent = any(k in message for k in creation_keywords) and any(k in message for k in domain_keywords)
                    chat_session['messages'].append({'type': 'user', 'content': f'📎 文件: {filename}\n💬 说明: {message}', 'timestamp': datetime.datetime.now().isoformat(), 'file_id': file_id})
                    if is_creation_intent:
                        parsed_content = task_status.get('parsed_content', '')
                        combined_content = f"文件内容：\n{parsed_content}\n\n用户说明：\n{message}"
                        ai_result = process_ai_message_svc(combined_content, chat_session.get('messages', []))
                        chat_session['messages'].append({'type': 'ai', 'content': ai_result['message'], 'timestamp': datetime.datetime.now().isoformat()})
                        # 清理临时文件与解析任务
                        import os
                        try:
                            if os.path.exists(file_info['temp_path']):
                                os.unlink(file_info['temp_path'])
                        except Exception:
                            pass
                        del uploaded_files[file_id]
                        del parsing_tasks[file_id]
                        chat_session['uploaded_files'] = uploaded_files
                        chat_session['parsing_tasks'] = parsing_tasks
                        chat_session['last_accessed'] = datetime.datetime.now().isoformat()
                        ai_sessions[session_id] = chat_session
                        return jsonify({'success': True, 'message': ai_result['message'], 'tasks': ai_result.get('tasks', []), 'target_user': ai_result.get('target_user'), 'checklist': ai_result.get('checklist')})
                    else:
                        ack_message = (f'✅ 文件 "{filename}" 已解析并加入上下文（不创建任务）。\n如需生成任务清单，请明确指令，例如："按课表为每节课提前5分钟创建提醒"。')
                        chat_session['messages'].append({'type': 'ai', 'content': ack_message, 'timestamp': datetime.datetime.now().isoformat()})
                        chat_session['last_accessed'] = datetime.datetime.now().isoformat()
                        ai_sessions[session_id] = chat_session
                        return jsonify({'success': True, 'message': ack_message, 'tasks': [], 'target_user': None})
                elif task_status and task_status['status'] == 'failed':
                    error_msg = task_status.get('error', '文件解析失败')
                    chat_session['messages'].append({'type': 'ai', 'content': f'❌ 文件解析失败: {error_msg}', 'timestamp': datetime.datetime.now().isoformat()})
                    # 清理临时文件与解析任务
                    import os
                    try:
                        if os.path.exists(file_info['temp_path']):
                            os.unlink(file_info['temp_path'])
                    except Exception:
                        pass
                    del uploaded_files[file_id]
                    del parsing_tasks[file_id]
                    chat_session['uploaded_files'] = uploaded_files
                    chat_session['parsing_tasks'] = parsing_tasks
                    chat_session['last_accessed'] = datetime.datetime.now().isoformat()
                    ai_sessions[session_id] = chat_session
                    return jsonify({'success': False, 'error': f'文件解析失败: {error_msg}'})
                else:
                    return jsonify({'success': False, 'error': '文件解析尚未完成，请稍候再试', 'is_parsing': True, 'progress': task_status.get('progress', 0) if task_status else 0})
            else:
                creation_keywords = ['创建', '生成', '设置', '设定', '添加', '建立', '下达', '导入', '转换', '转成', '保存', '提醒', '提醒我']
                domain_keywords = ['任务', '提醒', '清单']
                is_creation_intent = any(k in message for k in creation_keywords) and any(k in message for k in domain_keywords)
                chat_session['messages'].append({'type': 'user', 'content': f'📎 文件: {filename}\n💬 说明: {message}', 'timestamp': datetime.datetime.now().isoformat(), 'file_id': file_id})
                if is_creation_intent:
                    file_path = file_info['temp_path']
                    parsed_content = ''
                    try:
                        if filename.lower().endswith(('.txt', '.md')):
                            with open(file_path, 'r', encoding='utf-8', errors='ignore') as f:
                                parsed_content = f.read()
                        elif filename.lower().endswith(('.doc', '.docx', '.pdf')):
                            from webapp.utils.glm_api import GLMClient
                            glm_client = GLMClient()
                            parse_result = glm_client.parse_file_with_zhipu_api(file_path)
                            if not parse_result.get('success'):
                                raise Exception(parse_result.get('error', '文件解析失败'))
                            parsed_content = parse_result.get('content', '')
                        else:
                            raise Exception('不支持的文件类型')
                    except Exception as e:
                        error_msg = f'文件解析失败：{str(e)}'
                        chat_session['messages'].append({'type': 'ai', 'content': f'❌ {error_msg}', 'timestamp': datetime.datetime.now().isoformat()})
                        ai_sessions[session_id] = chat_session
                        return jsonify({'success': False, 'error': error_msg})
                    combined_content = f"文件内容：\n{parsed_content}\n\n用户说明：\n{message}"
                    ai_result = process_ai_message_svc(combined_content, chat_session.get('messages', []))
                    chat_session['messages'].append({'type': 'ai', 'content': ai_result['message'], 'timestamp': datetime.datetime.now().isoformat()})
                    import os
                    try:
                        if os.path.exists(file_path):
                            os.unlink(file_path)
                    except Exception:
                        pass
                    del uploaded_files[file_id]
                    chat_session['uploaded_files'] = uploaded_files
                    chat_session['last_accessed'] = datetime.datetime.now().isoformat()
                    ai_sessions[session_id] = chat_session
                    return jsonify({'success': True, 'message': ai_result['message'], 'tasks': ai_result.get('tasks', []), 'target_user': ai_result.get('target_user'), 'checklist': ai_result.get('checklist')})
                else:
                    ack_message = (f'✅ 已收到文件 "{filename}"，将其作为上下文保存（不创建任务）。\n当你明确下达创建任务的指令时，我会基于该文件生成任务清单。')
                    chat_session['messages'].append({'type': 'ai', 'content': ack_message, 'timestamp': datetime.datetime.now().isoformat()})
                    chat_session['last_accessed'] = datetime.datetime.now().isoformat()
                    ai_sessions[session_id] = chat_session
                    return jsonify({'success': True, 'message': ack_message, 'tasks': [], 'target_user': None})

        # 普通文本消息
        chat_session['messages'].append({'type': 'user', 'content': message, 'timestamp': datetime.datetime.now().isoformat()})
        chat_session['pending_tasks'] = pending_tasks
        ai_response = process_ai_message_svc(message, chat_session.get('messages', []))
        chat_session['messages'].append({'type': 'ai', 'content': ai_response['message'], 'timestamp': datetime.datetime.now().isoformat()})
        chat_session['last_accessed'] = datetime.datetime.now().isoformat()
        ai_sessions[session_id] = chat_session
        return jsonify({'success': True, 'message': ai_response['message'], 'tasks': ai_response.get('tasks', []), 'target_user': ai_response.get('target_user'), 'checklist': ai_response.get('checklist')})
    except Exception as e:
        return jsonify({'success': False, 'error': f'处理消息失败: {str(e)}'})


@service_bp.post('/ai/chat/upload')
def svc_ai_chat_upload():
    if not session.get('service_logged_in'):
        return jsonify({'success': False, 'error': '未登录，请先登录服务账户'}), 401
    try:
        session_id = request.form.get('session_id')
        file = request.files.get('file')
        if not session_id or not file:
            return jsonify({'success': False, 'error': '缺少文件或会话ID'})
        session.permanent = True
        ai_sessions = get_svc_ai_sessions()
        cleanup_expired_svc_sessions()
        if session_id not in ai_sessions:
            return jsonify({'success': False, 'error': '会话不存在'})
        chat_session = ai_sessions[session_id]
        import tempfile, os, uuid
        file_extension = os.path.splitext(file.filename)[1]
        temp_file = tempfile.NamedTemporaryFile(delete=False, suffix=file_extension)
        file.save(temp_file.name)
        temp_file.close()
        file_id = str(uuid.uuid4())
        if 'uploaded_files' not in chat_session:
            chat_session['uploaded_files'] = {}
        chat_session['uploaded_files'][file_id] = { 'filename': file.filename, 'temp_path': temp_file.name, 'upload_time': datetime.datetime.now().isoformat() }
        chat_session['messages'].append({'type': 'user', 'content': f'📎 上传了文件: {file.filename}', 'timestamp': datetime.datetime.now().isoformat(), 'file_id': file_id})
        ai_sessions[session_id] = chat_session
        from webapp.utils.async_file_parser import get_async_parser
        async_parser = get_async_parser()
        parse_task_id = async_parser.start_parsing(file_path=temp_file.name, filename=file.filename, session_id=session_id)
        if 'parsing_tasks' not in chat_session:
            chat_session['parsing_tasks'] = {}
        chat_session['parsing_tasks'][file_id] = parse_task_id
        ai_sessions[session_id] = chat_session
        return jsonify({'success': True, 'message': f'✅ 文件 "{file.filename}" 上传成功！\n\n🔄 正在后台解析文件，请稍候...\n\n💡 您可以在解析过程中输入任务说明，解析完成后即可生成任务。', 'file_id': file_id, 'filename': file.filename, 'parse_task_id': parse_task_id, 'is_parsing': True})
    except Exception as e:
        return jsonify({'success': False, 'error': f'文件上传失败: {str(e)}'})


@service_bp.post('/ai/chat/parse-status')
def svc_ai_chat_parse_status():
    if not session.get('service_logged_in'):
        return jsonify({'success': False, 'error': '未登录，请先登录服务账户'}), 401
    try:
        data = request.get_json()
        session_id = data.get('session_id')
        file_id = data.get('file_id')
        if not session_id or not file_id:
            return jsonify({'success': False, 'error': '缺少会话ID或文件ID'})
        ai_sessions = get_svc_ai_sessions()
        if session_id not in ai_sessions:
            return jsonify({'success': False, 'error': '会话不存在'})
        chat_session = ai_sessions[session_id]
        parsing_tasks = chat_session.get('parsing_tasks', {})
        if file_id not in parsing_tasks:
            return jsonify({'success': False, 'error': '文件解析任务不存在'})
        parse_task_id = parsing_tasks[file_id]
        from webapp.utils.async_file_parser import get_async_parser
        async_parser = get_async_parser()
        task_status = async_parser.get_task_status(parse_task_id)
        if not task_status:
            return jsonify({'success': False, 'error': '解析任务不存在'})
        return jsonify({ 'success': True, 'status': task_status['status'], 'progress': task_status['progress'], 'message': task_status.get('message', ''), 'is_completed': task_status['status'] == 'completed', 'is_failed': task_status['status'] == 'failed', 'error': task_status.get('error') })
    except Exception as e:
        return jsonify({'success': False, 'error': f'查询状态失败: {str(e)}'})


@service_bp.post('/ai/chat/execute')
def svc_ai_chat_execute():
    if not session.get('service_logged_in'):
        return jsonify({'success': False, 'error': '未登录，请先登录服务账户'}), 401
    try:
        data = request.get_json()
        session_id = data.get('session_id')
        tasks = data.get('tasks', [])
        if not session_id or not tasks:
            return jsonify({'success': False, 'error': '缺少必要参数'})
        ai_sessions = get_svc_ai_sessions()
        cleanup_expired_svc_sessions()
        if session_id not in ai_sessions:
            return jsonify({'success': False, 'error': '会话不存在'})
        chat_session = ai_sessions[session_id]
        target_user = session.get('service_wechat_id') or session.get('service_nickname')
        db = current_app.config['WX_DB']
        saved_count = 0
        for task_data in tasks:
            try:
                import random
                from datetime import datetime as _dt
                task_id = f"ai_task_{int(_dt.now().timestamp())}_{random.randint(1000, 9999)}"
                task_dict = {
                    'task_id': task_id,
                    'type': task_data.get('type', 'daily'),
                    'target_user': target_user,
                    'message': task_data.get('message', ''),
                    'hour': task_data.get('hour', 9),
                    'minute': task_data.get('minute', 0),
                    'weekday': task_data.get('weekday'),
                    'specific_date': task_data.get('specific_date'),
                    'is_yearly_repeat': task_data.get('is_yearly_repeat', False),
                    'random_range_minutes': task_data.get('random_range_minutes', 0),
                    'exact': task_data.get('exact', True),
                    'expire_days': task_data.get('expire_days', 0),
                    'created_by': target_user,
                    'created_role': 'service'
                }
                if db.save_scheduled_task(task_dict):
                    saved_count += 1
            except Exception:
                continue
        chat_session['pending_tasks'] = []
        ai_sessions[session_id] = chat_session
        return jsonify({'success': True, 'saved_count': saved_count, 'message': f'成功创建 {saved_count} 个任务'})
    except Exception as e:
        return jsonify({'success': False, 'error': f'执行失败: {str(e)}'})


def process_ai_message_svc(message, messages_history):
    try:
        from webapp.utils.glm_api import GLMClient
        current_user = session.get('service_wechat_id') or session.get('service_nickname') or '服务用户'
        recent_messages = messages_history[-20:] if len(messages_history) > 20 else messages_history
        context_messages = []
        for msg in recent_messages:
            if msg['type'] == 'user':
                context_messages.append({'role': 'user', 'content': msg['content']})
            elif msg['type'] == 'ai':
                context_messages.append({'role': 'assistant', 'content': msg['content']})
        context_messages.append({'role': 'user', 'content': message})
        system_prompt = f"""你是一个智能任务助手，专门帮助用户创建和管理微信自动发送任务。

你的主要功能：
1. 理解用户的日程安排需求
2. 解析自然语言描述的任务
3. 创建各种类型的任务（每日、每周、指定日期）
4. 提供任务优化建议
5. 记住对话历史，提供连贯的上下文体验

任务类型说明：
- daily: 每日任务，每天固定时间执行
- weekly: 每周任务，在指定星期几执行
- specific_date: 指定日期任务，在特定日期执行

重要：所有任务的目标用户(target_user)都必须是\"{current_user}\"，这是当前登录的服务用户。不要询问用户指定目标用户，直接使用\"{current_user}\"作为target_user。

上下文记忆：
- 记住之前的对话内容
- 理解用户的偏好和习惯
- 基于历史对话提供更精准的建议
- 如果用户提到\"之前\"、\"刚才\"、\"上次\"等词汇，要结合对话历史来理解

请根据用户的需求和对话历史，解析出具体的任务信息。优先使用函数工具生成“任务清单”，调用 create_task_checklist，并在其中的 tasks 数组里罗列待创建任务（不要直接落库）。只有当信息不足时，才向用户追问澄清。
"""
        glm_client = GLMClient()
        response = glm_client.chat_with_text(prompt=message, system_message=system_prompt, context_messages=context_messages[:-1])
        if response.get('success'):
            ai_response = response.get('content', '')
            if response.get('has_tool_calls'):
                tasks = []
                target_user = current_user
                execution_results = response.get('execution_results', [])
                checklist = None
                for result in execution_results:
                    if result.get('function_name') == 'create_task_checklist' and result.get('success'):
                        checklist = result.get('checklist', {})
                        for task_data in checklist.get('tasks', []):
                            task = {
                                'type': task_data.get('type', 'daily'),
                                'message': task_data.get('message', ''),
                                'time': task_data.get('time', '09:00'),
                                'hour': int(task_data.get('time', '09:00').split(':')[0]) if ':' in task_data.get('time', '09:00') else 9,
                                'minute': int(task_data.get('time', '09:00').split(':')[1]) if ':' in task_data.get('time', '09:00') else 0,
                                'random_range_minutes': task_data.get('random_range_minutes', 0),
                                'exact': task_data.get('exact', True),
                                'expire_days': task_data.get('expire_days', 0)
                            }
                            if task_data.get('type') == 'weekly':
                                task['weekday'] = task_data.get('weekday', 0)
                            elif task_data.get('type') == 'specific_date':
                                task['specific_date'] = task_data.get('specific_date')
                                task['is_yearly_repeat'] = task_data.get('is_yearly_repeat', False)
                            tasks.append(task)
                        break
                if checklist is None:
                    for result in execution_results:
                        if result.get('function_name') == 'create_single_task' and result.get('success'):
                            task_data = result.get('task_data', {})
                            task = { 'type': task_data.get('type', 'daily'), 'message': task_data.get('message', ''), 'time': task_data.get('time', '09:00'), 'hour': int(task_data.get('time', '09:00').split(':')[0]), 'minute': int(task_data.get('time', '09:00').split(':')[1]) }
                            if task_data.get('type') == 'weekly':
                                task['weekday'] = task_data.get('weekday', 0)
                            elif task_data.get('type') == 'specific_date':
                                task['specific_date'] = task_data.get('specific_date')
                                task['is_yearly_repeat'] = task_data.get('is_yearly_repeat', False)
                            tasks.append(task)
                        elif result.get('function_name') == 'create_batch_tasks' and result.get('success'):
                            batch_task_data = result.get('task_data', {})
                            batch_tasks = batch_task_data.get('tasks', [])
                            for task_data in batch_tasks:
                                task = { 'type': task_data.get('type', 'daily'), 'message': task_data.get('message', ''), 'time': task_data.get('time', '09:00'), 'hour': int(task_data.get('time', '09:00').split(':')[0]), 'minute': int(task_data.get('time', '09:00').split(':')[1]) }
                                if task_data.get('type') == 'weekly':
                                    task['weekday'] = task_data.get('weekday', 0)
                                elif task_data.get('type') == 'specific_date':
                                    task['specific_date'] = task_data.get('specific_date')
                                    task['is_yearly_repeat'] = task_data.get('is_yearly_repeat', False)
                                tasks.append(task)
                display_message = ai_response or '我已经理解了你的需求，准备创建以下任务：'
                if checklist and checklist.get('title'):
                    display_message = f"{checklist.get('title')}\n{checklist.get('summary') or ''}"
                return { 'message': display_message, 'tasks': tasks, 'target_user': target_user, 'checklist': checklist }
            else:
                return { 'message': ai_response, 'tasks': [], 'target_user': None }
        else:
            return { 'message': f"抱歉，AI服务暂时不可用：{response.get('error', '未知错误')}", 'tasks': [], 'target_user': None }
    except Exception as e:
        return { 'message': f'抱歉，处理你的消息时出现了错误：{str(e)}。请重试或联系管理员。', 'tasks': [], 'target_user': None }

# ============== 服务用户任务管理 ==============

@service_bp.get('/tasks')
def list_tasks():
    if not session.get('service_logged_in'):
        return redirect(url_for('service.login'))
    
    db = current_app.config['WX_DB']
    wechat_id = session.get('service_wechat_id')
    tasks = db.get_tasks_by_creator(wechat_id, 'service')

    # 查询参数：分页
    page = request.args.get('page', 1, type=int)
    per_page = request.args.get('per_page', 20, type=int)

    # 计算下次执行时间用于排序
    now = datetime.datetime.now()

    def compute_next_run(task: dict) -> datetime.datetime:
        try:
            ttype = task.get('task_type') or task.get('type')
            is_range = task.get('is_range_task')
            hour = task.get('start_hour') if is_range else task.get('hour')
            minute = task.get('start_minute') if is_range else task.get('minute')

            if hour is None:
                hour = 0
            if minute is None:
                minute = 0

            if ttype == 'specific_date':
                sd = task.get('specific_date')
                sd_date = None
                if isinstance(sd, str) and sd:
                    try:
                        sd_date = datetime.date.fromisoformat(sd)
                    except Exception:
                        return datetime.datetime.max
                else:
                    sd_date = sd
                if not sd_date:
                    return datetime.datetime.max
                if task.get('is_yearly_repeat'):
                    try:
                        candidate = datetime.datetime.combine(datetime.date(now.year, sd_date.month, sd_date.day), datetime.time(hour, minute))
                        if candidate < now:
                            candidate = datetime.datetime.combine(datetime.date(now.year + 1, sd_date.month, sd_date.day), datetime.time(hour, minute))
                        return candidate
                    except Exception:
                        return datetime.datetime.max
                else:
                    return datetime.datetime.combine(sd_date, datetime.time(hour, minute))

            if ttype == 'weekly':
                weekday = task.get('weekday')
                if weekday is None:
                    weekday = 0
                days_ahead = (weekday - now.weekday()) % 7
                candidate_date = now.date() + datetime.timedelta(days=days_ahead)
                candidate_dt = datetime.datetime.combine(candidate_date, datetime.time(hour, minute))
                if candidate_dt < now:
                    candidate_dt += datetime.timedelta(days=7)
                return candidate_dt

            candidate_dt = datetime.datetime.combine(now.date(), datetime.time(hour, minute))
            if candidate_dt < now:
                candidate_dt += datetime.timedelta(days=1)
            return candidate_dt
        except Exception:
            return datetime.datetime.max

    tasks.sort(key=lambda t: compute_next_run(t))

    # 分页
    total = len(tasks)
    total_pages = max((total + per_page - 1) // per_page, 1)
    if page < 1:
        page = 1
    if page > total_pages:
        page = total_pages
    start = (page - 1) * per_page
    end = start + per_page
    page_tasks = tasks[start:end]

    pagination = {
        'page': page,
        'per_page': per_page,
        'total': total,
        'total_pages': total_pages,
        'has_prev': page > 1,
        'has_next': page < total_pages,
        'prev_page': page - 1,
        'next_page': page + 1
    }

    return render_template('service/tasks.html', tasks=page_tasks, pagination=pagination)


@service_bp.post('/tasks/<task_id>/delete')
def delete_task(task_id):
    if not session.get('service_logged_in'):
        flash('请先登录', 'error')
        return redirect(url_for('service.login'))
    
    db = current_app.config['WX_DB']
    wechat_id = session.get('service_wechat_id')
    
    # 验证任务是否属于当前用户
    task = db.get_task(task_id)
    if not task or task.get('created_by') != wechat_id:
        flash('无权操作此任务', 'error')
        return redirect(url_for('service.list_tasks'))
    
    if db.delete_task(task_id):
        flash('任务已删除', 'success')
    else:
        flash('删除失败', 'error')
    
    return redirect(url_for('service.list_tasks'))


# ============== 服务用户执行日志 ==============

@service_bp.get('/logs')
def logs():
    if not session.get('service_logged_in'):
        return redirect(url_for('service.login'))
    
    db = current_app.config['WX_DB']
    wechat_id = session.get('service_wechat_id')
    logs = db.get_logs_by_creator(wechat_id, 'service', limit=100)
    return render_template('service/logs.html', logs=logs)


# ============== 邀请码管理（仅特权用户） ==============

@service_bp.get('/invite_codes')
def invite_codes():
    if not session.get('service_logged_in'):
        return redirect(url_for('service.login'))
    
    db = current_app.config['WX_DB']
    wechat_id = session.get('service_wechat_id')
    
    # 检查是否为特权用户
    user = db.get_service_user_by_wechat_id(wechat_id)
    if not user or not user.get('is_privileged_inviter'):
        flash('您没有权限访问此功能', 'error')
        return redirect(url_for('service.index'))
    
    codes = db.get_service_codes_by_owner(wechat_id)
    return render_template('service/invite_codes.html', codes=codes)


@service_bp.post('/invite_codes/create')
def create_invite_code():
    if not session.get('service_logged_in'):
        flash('请先登录', 'error')
        return redirect(url_for('service.login'))
    
    db = current_app.config['WX_DB']
    wechat_id = session.get('service_wechat_id')
    
    # 检查是否为特权用户
    user = db.get_service_user_by_wechat_id(wechat_id)
    if not user or not user.get('is_privileged_inviter'):
        flash('您没有权限执行此操作', 'error')
        return redirect(url_for('service.index'))
    
    note = request.form.get('note', '').strip()
    max_uses = request.form.get('max_uses')
    max_uses = int(max_uses) if max_uses and max_uses.isdigit() else None
    
    code = db.create_service_code(
        is_permanent=False,
        source='privileged_user',
        note=note,
        max_uses=max_uses,
        owner_wechat_id=wechat_id
    )
    
    if code:
        flash(f'邀请码已创建: {code}', 'success')
    else:
        flash('创建失败', 'error')
    
    return redirect(url_for('service.invite_codes'))


# ============== API Key 管理 ==============

@service_bp.get('/apikeys')
def apikeys():
    if not session.get('service_logged_in'):
        return redirect(url_for('service.login'))
    
    db = current_app.config['WX_DB']
    wechat_id = session.get('service_wechat_id')
    api_keys = db.get_user_api_keys(wechat_id)
    pending_requests = db.get_pending_api_key_requests()
    
    return render_template('service/apikeys.html', api_keys=api_keys, pending_requests=pending_requests)


@service_bp.post('/apikeys/request')
def request_apikey():
    if not session.get('service_logged_in'):
        flash('请先登录', 'error')
        return redirect(url_for('service.login'))
    
    db = current_app.config['WX_DB']
    wechat_id = session.get('service_wechat_id')
    name = request.form.get('name', '').strip()
    request_reason = request.form.get('request_reason', '').strip()
    
    if not name or not request_reason:
        flash('名称和申请理由不能为空', 'error')
        return redirect(url_for('service.apikeys'))
    
    request_id = db.request_api_key(wechat_id, name, request_reason)
    if request_id:
        flash('API Key 申请已提交，等待管理员审核', 'success')
    else:
        flash('申请失败', 'error')
    
    return redirect(url_for('service.apikeys'))


# ============== 日程视图 ==============

@service_bp.get('/calendar')
def calendar():
    if not session.get('service_logged_in'):
        return redirect(url_for('service.login'))
    
    db = current_app.config['WX_DB']
    wechat_id = session.get('service_wechat_id')
    view_type = request.args.get('view', 'month', type=str)  # month, day, week
    
    # 获取当前日期
    today = datetime.date.today()
    year = request.args.get('year', today.year, type=int)
    month = request.args.get('month', today.month, type=int)
    
    # 获取该月的所有任务
    tasks = db.load_scheduled_tasks()
    user_tasks = {}
    
    # 根据视图类型加载不同的任务
    if view_type == 'month':
        # 月视图：只显示指定日期任务
        for task_id, task in tasks.items():
            # 只显示当前用户发布的任务
            if task.get('created_by') != wechat_id:
                continue
                
            # 处理指定日期任务
            if task.get('type') == 'specific_date' and task.get('specific_date'):
                specific_date = task.get('specific_date')
                if isinstance(specific_date, str):
                    try:
                        specific_date = datetime.datetime.strptime(specific_date, '%Y-%m-%d').date()
                    except ValueError:
                        continue
                
                # 检查是否在该月范围内
                start_date = datetime.date(year, month, 1)
                if month == 12:
                    end_date = datetime.date(year + 1, 1, 1) - datetime.timedelta(days=1)
                else:
                    end_date = datetime.date(year, month + 1, 1) - datetime.timedelta(days=1)
                
                # 计算当前年份对应的指定日期
                current_year_date = datetime.date(year, specific_date.month, specific_date.day)
                
                # 如果任务已过期且不是每年重复，则跳过
                if current_year_date < datetime.date.today() and not task.get('is_yearly_repeat', False):
                    continue
                
                # 如果日期在该月范围内，则添加到日历
                if start_date <= current_year_date <= end_date:
                    date_str = current_year_date.strftime('%Y-%m-%d')
                    if date_str not in user_tasks:
                        user_tasks[date_str] = []
                    
                    repeat_desc = " (每年重复)" if task.get('is_yearly_repeat', False) else ""
                    task_info = {
                        'id': task_id,
                        'message': task.get('message', ''),
                        'time': f"{task.get('hour', 0):02d}:{task.get('minute', 0):02d}",
                        'type': 'specific_date',
                        'enabled': task.get('enabled', True),
                        'repeat_desc': repeat_desc
                    }
                    user_tasks[date_str].append(task_info)
    
    elif view_type == 'day':
        # 日视图：显示每日任务
        for task_id, task in tasks.items():
            # 只显示当前用户发布的任务
            if task.get('created_by') != wechat_id:
                continue
                
            if task.get('type') == 'daily':
                # 为日视图创建一个虚拟日期键
                date_str = f"{year}-{month:02d}-01"
                if date_str not in user_tasks:
                    user_tasks[date_str] = []
                
                task_info = {
                    'id': task_id,
                    'message': task.get('message', ''),
                    'time': f"{task.get('hour', 0):02d}:{task.get('minute', 0):02d}",
                    'type': 'daily',
                    'enabled': task.get('enabled', True)
                }
                user_tasks[date_str].append(task_info)
    
    elif view_type == 'week':
        # 周视图：显示每周任务
        for task_id, task in tasks.items():
            # 只显示当前用户发布的任务
            if task.get('created_by') != wechat_id:
                continue
                
            if task.get('type') == 'weekly' and task.get('weekday') is not None:
                # 为周视图创建一个虚拟日期键
                date_str = f"{year}-{month:02d}-01"
                if date_str not in user_tasks:
                    user_tasks[date_str] = []
                
                task_info = {
                    'id': task_id,
                    'message': task.get('message', ''),
                    'time': f"{task.get('hour', 0):02d}:{task.get('minute', 0):02d}",
                    'type': 'weekly',
                    'enabled': task.get('enabled', True),
                    'weekday': task.get('weekday')
                }
                user_tasks[date_str].append(task_info)

    # 计算日历所需的日期信息
    first_day = datetime.date(year, month, 1)
    first_weekday = first_day.weekday()
    days_in_month = (datetime.date(year, month + 1, 1) - datetime.timedelta(days=1)).day
    
    # 计算上个月的信息
    if month == 1:
        prev_month = 12
        prev_year = year - 1
    else:
        prev_month = month - 1
        prev_year = year
    
    prev_month_days = (datetime.date(prev_year, prev_month + 1, 1) - datetime.timedelta(days=1)).day
    
    # 计算下个月的信息
    if month == 12:
        next_month = 1
        next_year = year + 1
    else:
        next_month = month + 1
        next_year = year
    
    last_day = datetime.date(year, month, days_in_month)
    last_weekday = last_day.weekday()
    remaining_days = 6 - last_weekday
    
    return render_template('service/calendar.html', 
                         year=year, 
                         month=month, 
                         today=today,
                         tasks=user_tasks,
                         first_weekday=first_weekday,
                         days_in_month=days_in_month,
                         prev_month_days=prev_month_days,
                         remaining_days=remaining_days,
                         view_type=view_type)

