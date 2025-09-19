from flask import Blueprint, current_app, request, jsonify
import datetime
from typing import Optional
import os
import uuid
import time
from werkzeug.utils import secure_filename


api_bp = Blueprint('api', __name__)


def _ok(data=None):
    return jsonify({'ok': True, 'data': data or {}})


def _error(msg: str, code: int = 400):
    return jsonify({'ok': False, 'error': msg}), code


def _get_client_ip() -> str:
    return request.headers.get('X-Forwarded-For') or request.remote_addr or ''

def _require_api_key() -> Optional[str]:
    """读取并校验 API Key。返回合法 key，否则 None。"""
    db = current_app.config['WX_DB']
    api_key = (
        request.headers.get('X-API-Key')
        or request.args.get('api_key')
        or request.form.get('api_key')
        or (request.get_json(silent=True) or {}).get('api_key')
    )
    if not api_key:
        return None
    if not db.is_api_key_valid(api_key):
        return None
    return api_key

@api_bp.post('/tasks')
def api_create_task():
    cfg = current_app.config['WX_CFG']
    scheduler = current_app.config['WX_SCHEDULER']
    payload = request.get_json(silent=True) or {}
    db = current_app.config['WX_DB']
    api_key = _require_api_key()
    if not api_key:
        return _error('invalid api key', 401)
    log_id = db.create_api_call_log(api_key, '/api/tasks', _get_client_ip(), f"create task:{payload.get('task_type','daily')}")

    task_id = payload.get('task_id') or f"api_task_{int(datetime.datetime.now().timestamp())}"
    created_by = payload.get('created_by', '')
    target_user = payload.get('target_user') or created_by
    message = payload.get('message', '')
    task_type = payload.get('task_type', 'daily')
    exact = bool(payload.get('exact', True))

    if not created_by:
        return _error('created_by is required')
    if not target_user:
        return _error('target_user is required')
    if not message:
        return _error('message is required')

    # 约束：服务用户任务的 target_user 必须等于 created_by
    if target_user != created_by:
        return _error('service user can only create tasks for self', 403)

    try:
        if bool(payload.get('is_range_task', False)):
            start_hour = int(payload.get('start_hour', 9))
            start_minute = int(payload.get('start_minute', 0))
            end_hour = int(payload.get('end_hour', 18))
            end_minute = int(payload.get('end_minute', 0))
            weekday = payload.get('weekday')
            if task_type == 'weekly' and weekday is not None:
                ok = scheduler.add_random_range_task(task_id, target_user, start_hour, start_minute, end_hour, end_minute, message, 'weekly', int(weekday), exact, created_by, 'service')
            else:
                ok = scheduler.add_random_range_task(task_id, target_user, start_hour, start_minute, end_hour, end_minute, message, 'daily', None, exact, created_by, 'service')
            if not ok:
                if log_id:
                    db.update_api_call_log(log_id, False, 'invalid time range', api_key=api_key)
                return _error('invalid time range')
        else:
            hour = int(payload.get('hour', 9))
            minute = int(payload.get('minute', 0))
            random_range_minutes = payload.get('random_range_minutes')

            if task_type == 'specific_date':
                # 处理指定日期任务
                specific_date_str = payload.get('specific_date', '').strip()
                if not specific_date_str:
                    if log_id:
                        db.update_api_call_log(log_id, False, 'specific_date is required for specific_date task', api_key=api_key)
                    return _error('specific_date is required for specific_date task')

                try:
                    specific_date = datetime.datetime.strptime(specific_date_str, '%Y-%m-%d').date()
                except ValueError:
                    if log_id:
                        db.update_api_call_log(log_id, False, 'invalid date format, use YYYY-MM-DD', api_key=api_key)
                    return _error('invalid date format, use YYYY-MM-DD')

                is_yearly_repeat = bool(payload.get('is_yearly_repeat', False))

                scheduler.add_specific_date_task(task_id, target_user, specific_date, hour, minute, message,
                                               exact, int(random_range_minutes) if random_range_minutes else None,
                                               is_yearly_repeat, created_by, 'service')
            elif task_type == 'weekly':
                scheduler.add_weekly_task(task_id, target_user, int(payload.get('weekday', 0)), hour, minute, message, exact, int(random_range_minutes) if random_range_minutes else None, created_by, 'service')
            else:
                scheduler.add_daily_task(task_id, target_user, hour, minute, message, exact, int(random_range_minutes) if random_range_minutes else None, created_by, 'service')
        if log_id:
            db.update_api_call_log(log_id, True, api_key=api_key)
        return _ok({'task_id': task_id})
    except Exception as e:
        if log_id:
            db.update_api_call_log(log_id, False, str(e), api_key=api_key)
        return _error(f'exception: {e}', 500)


@api_bp.get('/tasks')
def api_list_tasks():
    db = current_app.config['WX_DB']
    api_key = _require_api_key()
    if not api_key:
        return _error('invalid api key', 401)
    log_id = db.create_api_call_log(api_key, '/api/tasks', _get_client_ip(), 'list tasks')
    try:
        data = db.load_scheduled_tasks()
        if log_id:
            db.update_api_call_log(log_id, True, api_key=api_key)
        return _ok(data)
    except Exception as e:
        if log_id:
            db.update_api_call_log(log_id, False, str(e), api_key=api_key)
        return _error(str(e), 500)


@api_bp.delete('/tasks/<task_id>')
def api_delete_task(task_id: str):
    db = current_app.config['WX_DB']
    api_key = _require_api_key()
    if not api_key:
        return _error('invalid api key', 401)
    log_id = db.create_api_call_log(api_key, f'/api/tasks/{task_id}', _get_client_ip(), 'delete task')
    try:
        scheduler = current_app.config['WX_SCHEDULER']
        ok = scheduler.remove_task(task_id)
        if not ok:
            if log_id:
                db.update_api_call_log(log_id, False, 'task not found', api_key=api_key)
            return _error('task not found', 404)
        if log_id:
            db.update_api_call_log(log_id, True, api_key=api_key)
        return _ok({'deleted': task_id})
    except Exception as e:
        if log_id:
            db.update_api_call_log(log_id, False, str(e), api_key=api_key)
        return _error(str(e), 500)


@api_bp.get('/logs')
def api_logs():
    db = current_app.config['WX_DB']
    api_key = _require_api_key()
    if not api_key:
        return _error('invalid api key', 401)
    limit = int(request.args.get('limit', 100))
    offset = int(request.args.get('offset', 0))
    log_id = db.create_api_call_log(api_key, '/api/logs', _get_client_ip(), f'limit={limit},offset={offset}')
    try:
        task_type = request.args.get('task_type')
        data = db.get_execution_logs(limit=limit, task_type=task_type, offset=offset)
        if log_id:
            db.update_api_call_log(log_id, True, api_key=api_key)
        return _ok(data)
    except Exception as e:
        if log_id:
            db.update_api_call_log(log_id, False, str(e), api_key=api_key)
        return _error(str(e), 500)


@api_bp.get('/queue')
def api_queue_status():
    db = current_app.config['WX_DB']
    api_key = _require_api_key()
    if not api_key:
        return _error('invalid api key', 401)
    log_id = db.create_api_call_log(api_key, '/api/queue', _get_client_ip(), 'status')
    try:
        queue = current_app.config['WX_QUEUE']
        data = queue.get_queue_status()
        if log_id:
            db.update_api_call_log(log_id, True, api_key=api_key)
        return _ok(data)
    except Exception as e:
        if log_id:
            db.update_api_call_log(log_id, False, str(e), api_key=api_key)
        return _error(str(e), 500)


@api_bp.post('/send/text')
def api_send_text():
    payload = request.get_json(silent=True) or {}
    db = current_app.config['WX_DB']
    api_key = _require_api_key()
    if not api_key:
        return _error('invalid api key', 401)
    target_user = (payload.get('target_user') or '').strip()
    message = (payload.get('message') or '').strip()
    exact = bool(payload.get('exact', True))
    if not target_user or not message:
        return _error('target_user and message are required')
    log_id = db.create_api_call_log(api_key, '/api/send/text', _get_client_ip(), f'to={target_user}')
    try:
        q = current_app.config['WX_QUEUE']
        ok = q.send_text(task_id=f"api_text_{int(datetime.datetime.now().timestamp())}", target_user=target_user, message=message, exact_match=exact)
        if log_id:
            db.update_api_call_log(log_id, True if ok else False, None if ok else 'enqueue failed', api_key=api_key)
        return _ok({'enqueued': ok}) if ok else _error('enqueue failed', 500)
    except Exception as e:
        if log_id:
            db.update_api_call_log(log_id, False, str(e), api_key=api_key)
        return _error(str(e), 500)


@api_bp.post('/send/file')
def api_send_file():
    payload = request.get_json(silent=True) or {}
    db = current_app.config['WX_DB']
    api_key = _require_api_key()
    if not api_key:
        return _error('invalid api key', 401)
    target_user = (payload.get('target_user') or '').strip()
    file_path = (payload.get('file_path') or '').strip()
    exact = bool(payload.get('exact', True))
    if not target_user or not file_path:
        return _error('target_user and file_path are required')
    log_id = db.create_api_call_log(api_key, '/api/send/file', _get_client_ip(), f'to={target_user}')
    try:
        q = current_app.config['WX_QUEUE']
        ok = q.send_file(task_id=f"api_file_{int(datetime.datetime.now().timestamp())}", target_user=target_user, file_path=file_path, exact_match=exact)
        if log_id:
            db.update_api_call_log(log_id, True if ok else False, None if ok else 'enqueue failed', api_key=api_key)
        return _ok({'enqueued': ok}) if ok else _error('enqueue failed', 500)
    except Exception as e:
        if log_id:
            db.update_api_call_log(log_id, False, str(e), api_key=api_key)
        return _error(str(e), 500)


@api_bp.post('/upload/send/file')
def api_upload_and_send_file():
    """上传文件到服务器后立即加入队列发送。发送尝试完成后，无论成功与否，都会删除该文件。"""
    db = current_app.config['WX_DB']
    api_key = _require_api_key()
    if not api_key:
        return _error('invalid api key', 401)

    # 校验表单
    if 'file' not in request.files:
        return _error('missing file (multipart/form-data)')
    file = request.files['file']
    target_user = (request.form.get('target_user') or '').strip()
    exact = (request.form.get('exact') or 'true').lower() == 'true'
    if not target_user:
        return _error('target_user is required')
    if not file or file.filename is None or file.filename == '':
        return _error('empty filename')

    # 保存到临时目录
    uploads_dir = os.path.join(os.getcwd(), 'uploads')
    try:
        os.makedirs(uploads_dir, exist_ok=True)
    except Exception as e:
        return _error(f'cannot prepare upload dir: {e}', 500)

    safe_name = secure_filename(file.filename) or 'file.bin'
    unique_name = f"{int(time.time())}_{uuid.uuid4().hex[:8]}_{safe_name}"
    saved_path = os.path.join(uploads_dir, unique_name)
    try:
        file.save(saved_path)
    except Exception as e:
        return _error(f'cannot save file: {e}', 500)

    log_id = db.create_api_call_log(api_key, '/api/upload/send/file', _get_client_ip(), f'to={target_user};name={safe_name}')

    # 定义发送完成后的清理回调
    def _cleanup(success: bool, error_msg: str, task_id: str, path: str = saved_path):
        try:
            if os.path.exists(path):
                os.remove(path)
        except Exception:
            pass

    try:
        q = current_app.config['WX_QUEUE']
        ok = q.send_file(
            task_id=f"api_upload_file_{int(time.time())}",
            target_user=target_user,
            file_path=saved_path,
            exact_match=exact,
            callback=_cleanup,
        )
        if not ok:
            # 加入队列失败时立即删除文件
            try:
                if os.path.exists(saved_path):
                    os.remove(saved_path)
            except Exception:
                pass
            if log_id:
                db.update_api_call_log(log_id, False, 'enqueue failed', api_key=api_key)
            return _error('enqueue failed', 500)
        if log_id:
            db.update_api_call_log(log_id, True, api_key=api_key)
        return _ok({'enqueued': True, 'stored_path': saved_path})
    except Exception as e:
        # 异常时尝试删除文件
        try:
            if os.path.exists(saved_path):
                os.remove(saved_path)
        except Exception:
            pass
        if log_id:
            db.update_api_call_log(log_id, False, str(e), api_key=api_key)
        return _error(str(e), 500)


@api_bp.post('/rules')
def api_create_rule():
    payload = request.get_json(silent=True) or {}
    db = current_app.config['WX_DB']
    api_key = _require_api_key()
    if not api_key:
        return _error('invalid api key', 401)
    rule_id = payload.get('rule_id') or f"api_rule_{int(datetime.datetime.now().timestamp())}"
    target_user = (payload.get('target_user') or '').strip()
    trigger_content = (payload.get('trigger_content') or '').strip()
    reply_message = (payload.get('reply_message') or '').strip()
    match_type = payload.get('match_type', 'exact')
    case_sensitive = bool(payload.get('case_sensitive', False))
    if not target_user or not trigger_content or not reply_message:
        return _error('target_user, trigger_content, reply_message are required')
    log_id = db.create_api_call_log(api_key, '/api/rules', _get_client_ip(), f'id={rule_id}')
    try:
        listener = current_app.config['WX_LISTENER']
        listener.add_listen_rule(rule_id, target_user, trigger_content, reply_message, match_type, case_sensitive)
        if log_id:
            db.update_api_call_log(log_id, True, api_key=api_key)
        return _ok({'rule_id': rule_id})
    except Exception as e:
        if log_id:
            db.update_api_call_log(log_id, False, str(e), api_key=api_key)
        return _error(str(e), 500)


@api_bp.delete('/rules/<rule_id>')
def api_delete_rule(rule_id: str):
    db = current_app.config['WX_DB']
    api_key = _require_api_key()
    if not api_key:
        return _error('invalid api key', 401)
    log_id = db.create_api_call_log(api_key, f'/api/rules/{rule_id}', _get_client_ip(), 'delete rule')
    try:
        listener = current_app.config['WX_LISTENER']
        ok = listener.remove_listen_rule(rule_id)
        if not ok:
            if log_id:
                db.update_api_call_log(log_id, False, 'rule not found', api_key=api_key)
            return _error('rule not found', 404)
        if log_id:
            db.update_api_call_log(log_id, True, api_key=api_key)
        return _ok({'deleted': rule_id})
    except Exception as e:
        if log_id:
            db.update_api_call_log(log_id, False, str(e), api_key=api_key)
        return _error(str(e), 500)

