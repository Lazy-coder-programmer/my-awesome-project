from flask import Blueprint, current_app, render_template, request, redirect, url_for, session, flash, jsonify
from functools import wraps
import datetime
import io
from typing import Dict, List


admin_bp = Blueprint('admin', __name__, template_folder='../templates')


def login_required(view_func):
    @wraps(view_func)
    def wrapper(*args, **kwargs):
        if not session.get('admin_logged_in'):
            # 对于API请求（JSON），返回JSON错误
            if request.is_json or request.path.startswith('/admin/ai/'):
                return jsonify({
                    'success': False,
                    'error': '未登录，请先登录管理员账户'
                }), 401
            # 对于页面请求，重定向到登录页面
            return redirect(url_for('admin.login', next=request.url))
        return view_func(*args, **kwargs)
    return wrapper


@admin_bp.route('/login', methods=['GET', 'POST'])
def login():
    cfg = current_app.config['WX_CFG']
    if request.method == 'POST':
        username = request.form.get('username', '').strip()
        password = request.form.get('password', '').strip()
        if username == cfg.get_web_admin_username() and password == cfg.get_web_admin_password():
            session.permanent = True  # 设置session为持久化
            session['admin_logged_in'] = True
            session['admin_username'] = username
            return redirect(request.args.get('next') or url_for('admin.dashboard'))
        flash('用户名或密码错误', 'error')
    return render_template('admin/login.html')


@admin_bp.get('/logout')
def logout():
    session.clear()
    return redirect(url_for('admin.login'))


@admin_bp.get('/debug/session')
@login_required
def debug_session():
    """调试session内容"""
    return jsonify({
        'admin_logged_in': session.get('admin_logged_in'),
        'admin_username': session.get('admin_username'),
        'ai_chat_sessions': session.get('ai_chat_sessions', {}),
        'session_keys': list(session.keys())
    })


@admin_bp.get('/dashboard')
@login_required
def dashboard():
    db = current_app.config['WX_DB']
    stats = db.get_database_stats()
    codes = db.list_service_codes(include_inactive=True)
    queue_stats = current_app.config['WX_QUEUE'].get_queue_status()
    api_keys = db.list_api_keys(include_inactive=True)
    return render_template('admin/dashboard.html', stats=stats, queue=queue_stats, service_codes=codes, api_keys=api_keys)


# ============== API Key 管理 ==============

@admin_bp.post('/apikeys/create')
@login_required
def create_api_key():
    db = current_app.config['WX_DB']
    name = (request.form.get('name') or '').strip() or 'unnamed'
    note = (request.form.get('note') or '').strip()
    api_key = db.create_api_key(name=name, note=note)
    if api_key:
        flash(f'已创建 API Key：{api_key}', 'success')
    else:
        flash('创建 API Key 失败', 'error')
    next_url = request.args.get('next') or request.form.get('next')
    return redirect(next_url or url_for('admin.dashboard'))


@admin_bp.post('/apikeys/toggle')
@login_required
def toggle_api_key():
    db = current_app.config['WX_DB']
    api_key = (request.form.get('api_key') or '').strip()
    active = request.form.get('active')
    ok = False
    if api_key and active is not None:
        ok = db.set_api_key_active(api_key, bool(int(active)))
    flash('已更新' if ok else '更新失败', 'info' if ok else 'error')
    next_url = request.args.get('next') or request.form.get('next')
    return redirect(next_url or url_for('admin.dashboard'))


@admin_bp.post('/apikeys/delete')
@login_required
def delete_api_key():
    db = current_app.config['WX_DB']
    api_key = (request.form.get('api_key') or '').strip()
    ok = db.delete_api_key(api_key) if api_key else False
    flash('已删除' if ok else '删除失败', 'info' if ok else 'error')
    next_url = request.args.get('next') or request.form.get('next')
    return redirect(next_url or url_for('admin.dashboard'))


@admin_bp.get('/apikeys/logs')
@login_required
def api_logs():
    db = current_app.config['WX_DB']
    api_key = request.args.get('api_key')
    page = int(request.args.get('page', 1))
    page_size = 10  # 每页显示10条
    
    # 计算偏移量
    offset = (page - 1) * page_size
    
    # 获取总数和分页数据
    total_count = db.get_api_call_logs_count(api_key=api_key)
    logs = db.get_api_call_logs(limit=page_size, api_key=api_key, offset=offset)
    
    # 计算总页数
    total_pages = (total_count + page_size - 1) // page_size
    
    return render_template('admin/api_logs.html', 
                         logs=logs, 
                         api_key=api_key, 
                         page=page,
                         total_pages=total_pages,
                         total_count=total_count,
                         page_size=page_size)


@admin_bp.get('/apikeys')
@login_required
def apikeys():
    db = current_app.config['WX_DB']
    api_keys = db.list_api_keys(include_inactive=True)
    pending_requests = db.get_pending_api_key_requests()
    return render_template('admin/apikeys.html', api_keys=api_keys, pending_requests=pending_requests)


@admin_bp.post('/apikeys/<request_id>/approve')
@login_required
def approve_api_key(request_id: str):
    db = current_app.config['WX_DB']
    approved_by = session.get('admin_username', 'admin')
    
    api_key = db.approve_api_key(request_id, approved_by)
    if api_key:
        flash(f'API Key 申请已批准，生成的 Key: {api_key}', 'success')
    else:
        flash('批准失败，申请可能不存在或已被处理', 'error')
    
    return redirect(url_for('admin.apikeys'))


@admin_bp.post('/apikeys/<request_id>/reject')
@login_required
def reject_api_key(request_id: str):
    db = current_app.config['WX_DB']
    
    if db.reject_api_key(request_id):
        flash('API Key 申请已拒绝', 'success')
    else:
        flash('拒绝失败，申请可能不存在或已被处理', 'error')
    
    return redirect(url_for('admin.apikeys'))


@admin_bp.get('/tasks')
@login_required
def list_tasks():
    # 直接从数据库读取，避免线程锁影响
    db = current_app.config['WX_DB']
    all_tasks = db.load_scheduled_tasks()

    # 查询参数：分页与类型过滤
    page = request.args.get('page', 1, type=int)
    per_page = request.args.get('per_page', 20, type=int)
    task_type_filter = request.args.get('type', 'all')  # all | daily | weekly | specific_date

    # 统计各类型数量
    type_counts = {'all': len(all_tasks), 'daily': 0, 'weekly': 0, 'specific_date': 0}
    for t in all_tasks.values():
        ttype = t.get('type')
        if ttype in type_counts:
            type_counts[ttype] += 1

    # 过滤
    items = [(tid, t) for tid, t in all_tasks.items() if task_type_filter == 'all' or t.get('type') == task_type_filter]

    # 计算下次执行时间用于排序
    now = datetime.datetime.now()

    def compute_next_run(task: dict) -> datetime.datetime:
        try:
            ttype = task.get('type') or task.get('task_type')
            is_range = task.get('is_range_task')
            hour = task.get('start_hour') if is_range else task.get('hour')
            minute = task.get('start_minute') if is_range else task.get('minute')

            # 容错处理
            if hour is None:
                hour = 0
            if minute is None:
                minute = 0

            if ttype == 'specific_date':
                sd = task.get('specific_date')
                if isinstance(sd, str) and sd:
                    try:
                        sd_date = datetime.date.fromisoformat(sd)
                    except Exception:
                        return datetime.datetime.max
                else:
                    sd_date = sd
                if not sd_date:
                    return datetime.datetime.max

                # 每年重复：计算最近的下一次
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

            # 默认：每日任务
            candidate_dt = datetime.datetime.combine(now.date(), datetime.time(hour, minute))
            if candidate_dt < now:
                candidate_dt += datetime.timedelta(days=1)
            return candidate_dt
        except Exception:
            return datetime.datetime.max

    items.sort(key=lambda kv: compute_next_run(kv[1]))

    # 分页
    total = len(items)
    total_pages = max((total + per_page - 1) // per_page, 1)
    if page < 1:
        page = 1
    if page > total_pages:
        page = total_pages
    start = (page - 1) * per_page
    end = start + per_page
    page_items = items[start:end]

    from collections import OrderedDict
    tasks = OrderedDict(page_items)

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

    return render_template('admin/tasks.html', tasks=tasks, pagination=pagination, type_counts=type_counts, current_type=task_type_filter)


@admin_bp.post('/tasks/create')
@login_required
def create_task():
    scheduler = current_app.config['WX_SCHEDULER']
    form = request.form
    task_id = form.get('task_id') or f"task_{int(datetime.datetime.now().timestamp())}"
    target_user = form.get('target_user', '').strip()
    message = form.get('message', '').strip()
    task_type = form.get('task_type', 'daily')
    exact = form.get('exact', 'true').lower() == 'true'
    created_by = session.get('admin_username', 'admin')
    created_role = 'admin'
    expire_days_raw = form.get('expire_days', '').strip()
    expire_days = int(expire_days_raw) if expire_days_raw.isdigit() else None

    if form.get('is_range_task') == 'true':
        start_hour = int(form.get('start_hour', 9))
        start_minute = int(form.get('start_minute', 0))
        end_hour = int(form.get('end_hour', 18))
        end_minute = int(form.get('end_minute', 0))
        weekday = form.get('weekday')
        if task_type == 'weekly' and weekday is not None:
            scheduler.add_random_range_task(task_id, target_user, start_hour, start_minute, end_hour, end_minute, message, 'weekly', int(weekday), exact, created_by, created_role, expire_days)
        else:
            scheduler.add_random_range_task(task_id, target_user, start_hour, start_minute, end_hour, end_minute, message, 'daily', None, exact, created_by, created_role, expire_days)
    else:
        hour = int(form.get('hour', 9))
        minute = int(form.get('minute', 0))
        random_range_minutes = form.get('random_range_minutes')
        
        if task_type == 'specific_date':
            # 处理指定日期任务
            specific_date_str = form.get('specific_date', '').strip()
            if not specific_date_str:
                flash('指定日期任务必须设置日期', 'error')
                return redirect(url_for('admin.list_tasks'))
            
            try:
                specific_date = datetime.datetime.strptime(specific_date_str, '%Y-%m-%d').date()
            except ValueError:
                flash('日期格式错误，请使用YYYY-MM-DD格式', 'error')
                return redirect(url_for('admin.list_tasks'))
            
            is_yearly_repeat = form.get('is_yearly_repeat', 'false').lower() == 'true'
            
            scheduler.add_specific_date_task(task_id, target_user, specific_date, hour, minute, message, 
                                           exact, int(random_range_minutes) if random_range_minutes else None, 
                                           is_yearly_repeat, created_by, created_role, expire_days)
        elif task_type == 'weekly':
            scheduler.add_weekly_task(task_id, target_user, int(form.get('weekday', 0)), hour, minute, message, exact, int(random_range_minutes) if random_range_minutes else None, created_by, created_role, expire_days)
        else:
            scheduler.add_daily_task(task_id, target_user, hour, minute, message, exact, int(random_range_minutes) if random_range_minutes else None, created_by, created_role, expire_days)

    return redirect(url_for('admin.list_tasks'))


@admin_bp.post('/tasks/<task_id>/toggle')
@login_required
def toggle_task(task_id: str):
    scheduler = current_app.config['WX_SCHEDULER']
    # 简单切换：若存在且启用则禁用，否则启用
    if task_id in scheduler.tasks and scheduler.tasks[task_id].get('enabled', True):
        scheduler.disable_task(task_id)
    else:
        scheduler.enable_task(task_id, by_role='admin')
    return redirect(url_for('admin.list_tasks'))


@admin_bp.post('/tasks/<task_id>/delete')
@login_required
def delete_task(task_id: str):
    scheduler = current_app.config['WX_SCHEDULER']
    scheduler.remove_task(task_id)
    return redirect(url_for('admin.list_tasks'))


@admin_bp.get('/rules')
@login_required
def list_rules():
    # 为了展示一致性，直接从监听器内存取（若未启动监听也能显示最近加载的规则）
    listener = current_app.config['WX_LISTENER']
    rules = getattr(listener, 'listen_rules', {})
    return render_template('admin/rules.html', rules=rules)


@admin_bp.post('/rules/create')
@login_required
def create_rule():
    listener = current_app.config['WX_LISTENER']
    rule_id = request.form.get('rule_id') or f"rule_{int(datetime.datetime.now().timestamp())}"
    target_user = request.form.get('target_user', '').strip()
    trigger_content = request.form.get('trigger_content', '').strip()
    reply_message = request.form.get('reply_message', '').strip()
    match_type = request.form.get('match_type', 'exact')
    case_sensitive = request.form.get('case_sensitive', 'false').lower() == 'true'
    listener.add_listen_rule(rule_id, target_user, trigger_content, reply_message, match_type, case_sensitive)
    return redirect(url_for('admin.list_rules'))


@admin_bp.post('/rules/<rule_id>/toggle')
@login_required
def toggle_rule(rule_id: str):
    listener = current_app.config['WX_LISTENER']
    rules = getattr(listener, 'listen_rules', {})
    rule = rules.get(rule_id)
    if rule and rule.get('enabled', True):
        listener.disable_rule(rule_id)
    elif rule:
        listener.enable_rule(rule_id)
    return redirect(url_for('admin.list_rules'))


@admin_bp.post('/rules/<rule_id>/delete')
@login_required
def delete_rule(rule_id: str):
    listener = current_app.config['WX_LISTENER']
    listener.remove_listen_rule(rule_id)
    return redirect(url_for('admin.list_rules'))


@admin_bp.get('/logs')
@login_required
def logs():
    db = current_app.config['WX_DB']
    task_type = request.args.get('task_type')
    page = int(request.args.get('page', 1))
    page_size = 10  # 每页显示10条
    
    # 计算偏移量
    offset = (page - 1) * page_size
    
    # 获取总数和分页数据
    total_count = db.get_execution_logs_count(task_type=task_type)
    logs = db.get_execution_logs(limit=page_size, task_type=task_type, offset=offset)
    
    # 计算总页数
    total_pages = (total_count + page_size - 1) // page_size
    
    return render_template('admin/logs.html', 
                         logs=logs, 
                         task_type=task_type,
                         page=page,
                         total_pages=total_pages,
                         total_count=total_count,
                         page_size=page_size)


@admin_bp.post('/listener/start')
@login_required
def start_listener():
    listener = current_app.config['WX_LISTENER']
    listener.start_listening()
    return redirect(url_for('admin.dashboard'))


@admin_bp.post('/listener/stop')
@login_required
def stop_listener():
    listener = current_app.config['WX_LISTENER']
    listener.stop_listening()
    return redirect(url_for('admin.dashboard'))


@admin_bp.post('/queue/clear')
@login_required
def clear_queue():
    q = current_app.config['WX_QUEUE']
    cleared = q.clear_queue()
    flash(f'已清空队列 {cleared} 条任务', 'info')
    return redirect(url_for('admin.dashboard'))


@admin_bp.post('/logs/cleanup')
@login_required
def cleanup_logs():
    db = current_app.config['WX_DB']
    cfg = current_app.config['WX_CFG']
    days = request.form.get('days')
    try:
        keep_days = int(days) if days else cfg.get_log_retention_days()
    except Exception:
        keep_days = cfg.get_log_retention_days()
    db.cleanup_old_logs(days=keep_days)
    flash(f'已清理旧日志，保留最近 {keep_days} 天', 'info')
    return redirect(url_for('admin.dashboard'))


# ============== 服务码管理 ==============

@admin_bp.get('/service-codes')
@login_required
def service_codes():
    db = current_app.config['WX_DB']
    codes = db.list_service_codes(include_inactive=True)
    return render_template('admin/service_codes.html', service_codes=codes)

@admin_bp.post('/service-codes/generate')
@login_required
def generate_service_codes():
    db = current_app.config['WX_DB']
    count = int(request.form.get('count', 5))
    length = int(request.form.get('length', 12))
    valid_days = int(request.form.get('valid_days', 30))
    # 统一为一次性
    codes = db.generate_temp_service_codes(count=count, length=length, valid_days=valid_days, max_uses=1)
    if codes:
        flash(f'已生成 {len(codes)} 个服务码', 'success')
    else:
        flash('未能生成服务码', 'error')
    return redirect(url_for('admin.service_codes'))


@admin_bp.post('/service-codes/delete')
@login_required
def delete_service_code():
    db = current_app.config['WX_DB']
    code = request.form.get('code', '').strip()
    if not code:
        return redirect(url_for('admin.service_codes'))
    ok = db.delete_service_code(code)
    flash('已删除' if ok else '删除失败', 'info' if ok else 'error')
    return redirect(url_for('admin.service_codes'))


@admin_bp.post('/service-codes/generate-invites')
@login_required
def generate_invite_codes_for_user():
    """为特权邀请用户生成5个一次性邀请码，owner 绑定到该用户。"""
    db = current_app.config['WX_DB']
    owner = request.form.get('owner_wechat_id', '').strip()
    if not owner:
        flash('缺少被授权的服务用户ID', 'error')
        return redirect(url_for('admin.service_codes'))
    # 检查该用户是否存在并具备特权
    try:
        import sqlite3
        conn = sqlite3.connect(db.db_path, timeout=5)
        cur = conn.cursor()
        cur.execute('SELECT wechat_id, is_privileged_inviter FROM service_users WHERE wechat_id = ?', (owner,))
        row = cur.fetchone()
        if not row:
            conn.close(); flash('服务用户不存在', 'error'); return redirect(url_for('admin.dashboard'))
        _, is_priv = row
        if not is_priv:
            conn.close(); flash('该用户不是特权邀请用户', 'error'); return redirect(url_for('admin.dashboard'))
        # 生成5个一次性邀请码
        codes = current_app.config['WX_DB'].generate_temp_service_codes(count=5, length=12, valid_days=3650, max_uses=1)
        for c in codes:
            try:
                cur.execute('UPDATE service_codes SET code_type = ?, owner_wechat_id = ?, expires_at = NULL WHERE code = ?', ('invite', owner, c))
            except Exception:
                pass
        conn.commit(); conn.close()
        flash(f'已为 {owner} 生成 {len(codes)} 个邀请码', 'success')
    except Exception as e:
        flash(f'生成邀请码失败: {e}', 'error')
    return redirect(url_for('admin.service_codes'))


# ============== 管理员日程视图 ==============

@admin_bp.get('/calendar')
@login_required
def calendar():
    # 获取当前登录的管理员用户名
    admin_username = session.get('admin_username', '')
    if not admin_username:
        flash('请先登录', 'error')
        return redirect(url_for('admin.login'))
    
    # 获取日期参数
    year = int(request.args.get('year', datetime.date.today().year))
    month = int(request.args.get('month', datetime.date.today().month))
    view_type = request.args.get('view', 'month')
    
    # 获取所有用户列表（用于任务过滤和创建）
    from config_loader import ConfigLoader
    config = ConfigLoader('config.ini')
    all_users = config.get_admin_users() + config.get_service_users()
    
    # 获取调度器实例
    scheduler = current_app.config['WX_SCHEDULER']
    
    # 获取所有任务数据
    all_tasks = scheduler.tasks if scheduler else {}
    
    # 获取当前日期
    today = datetime.date.today()
    
    # 安全计算月份天数，处理月份边界
    if month == 12:
        next_month = datetime.date(year + 1, 1, 1)
    else:
        next_month = datetime.date(year, month + 1, 1)
    days_in_month = (next_month - datetime.timedelta(days=1)).day
    
    # 计算日历布局
    first_day = datetime.date(year, month, 1)
    first_weekday = first_day.weekday()  # 0=周一, 6=周日
    
    # 计算上个月的天数
    if month == 1:
        prev_month = 12
        prev_year = year - 1
    else:
        prev_month = month - 1
        prev_year = year
    
    # 安全计算上个月天数
    if prev_month == 12:
        next_prev_month = datetime.date(prev_year + 1, 1, 1)
    else:
        next_prev_month = datetime.date(prev_year, prev_month + 1, 1)
    prev_month_days = (next_prev_month - datetime.timedelta(days=1)).day
    
    # 计算需要显示的上个月日期数量
    prev_days_to_show = first_weekday
    
    # 计算剩余天数
    total_days_shown = prev_days_to_show + days_in_month
    remaining_days = (7 - (total_days_shown % 7)) % 7
    
    # 根据视图类型处理任务数据
    tasks = {}
    
    if view_type == 'month':
        # 月视图：显示指定日期任务
        for task_id, task in all_tasks.items():
            if task.get('type') == 'specific_date':
                task_date = task.get('specific_date')
                if task_date:
                    # 处理年度重复任务
                    if task.get('is_yearly_repeat', False):
                        # 检查是否在当前月份
                        current_month_date = datetime.date(year, month, 1)
                        if task_date.month == month:
                            # 创建当前年份的日期
                            current_year_date = datetime.date(year, task_date.month, task_date.day)
                            date_str = current_year_date.strftime('%Y-%m-%d')
                            if date_str not in tasks:
                                tasks[date_str] = []
                            
                            # 格式化时间显示
                            hour = task.get('hour', 0)
                            minute = task.get('minute', 0)
                            time_str = f"{hour:02d}:{minute:02d}"
                            
                            tasks[date_str].append({
                    'id': task_id,
                                'type': 'specific_date',
                    'message': task.get('message', ''),
                                'target_user': task.get('target_user', ''),
                                'time': time_str,
                    'enabled': task.get('enabled', True),
                                'created_by': task.get('created_by', ''),
                                'created_role': task.get('created_role', ''),
                                'is_yearly_repeat': True
                            })
                    else:
                        # 非年度重复，检查是否在当前月份
                        if task_date.year == year and task_date.month == month:
                            date_str = task_date.strftime('%Y-%m-%d')
                            if date_str not in tasks:
                                tasks[date_str] = []
                            
                            # 格式化时间显示
                            hour = task.get('hour', 0)
                            minute = task.get('minute', 0)
                            time_str = f"{hour:02d}:{minute:02d}"
                            
                            tasks[date_str].append({
                                'id': task_id,
                                'type': 'specific_date',
                                'message': task.get('message', ''),
                    'target_user': task.get('target_user', ''),
                                'time': time_str,
                                'enabled': task.get('enabled', True),
                    'created_by': task.get('created_by', ''),
                                'created_role': task.get('created_role', ''),
                                'is_yearly_repeat': False
                            })
    
    elif view_type == 'day':
        # 日视图：显示每日任务
        for task_id, task in all_tasks.items():
            if task.get('type') == 'daily':
                    # 格式化时间显示
                    hour = task.get('hour', 0)
                    minute = task.get('minute', 0)
                    time_str = f"{hour:02d}:{minute:02d}"
                    
                    # 为每日任务创建一个虚拟日期键，用于显示
                    date_str = f"daily_{task_id}"
                    if date_str not in tasks:
                        tasks[date_str] = []
                    
                    tasks[date_str].append({
                        'id': task_id,
                        'type': 'daily',
                        'message': task.get('message', ''),
                        'target_user': task.get('target_user', ''),
                        'time': time_str,
                        'enabled': task.get('enabled', True),
                        'created_by': task.get('created_by', ''),
                        'created_role': task.get('created_role', ''),
                        'hour': hour,
                        'minute': minute,
                        'random_range_minutes': task.get('random_range_minutes'),
                        'exact': task.get('exact', True)
                    })
    
    elif view_type == 'week':
        # 周视图：显示每周任务
        for task_id, task in all_tasks.items():
            if task.get('type') == 'weekly':
                # 格式化时间显示
                hour = task.get('hour', 0)
                minute = task.get('minute', 0)
                time_str = f"{hour:02d}:{minute:02d}"
                weekday = task.get('weekday', 0)
                
                # 为每周任务创建一个虚拟日期键，用于显示
                date_str = f"weekly_{task_id}"
                if date_str not in tasks:
                    tasks[date_str] = []
                
                tasks[date_str].append({
                    'id': task_id,
                    'type': 'weekly',
                    'message': task.get('message', ''),
                    'target_user': task.get('target_user', ''),
                    'time': time_str,
                    'enabled': task.get('enabled', True),
                    'created_by': task.get('created_by', ''),
                    'created_role': task.get('created_role', ''),
                    'weekday': weekday,
                    'hour': hour,
                    'minute': minute,
                    'random_range_minutes': task.get('random_range_minutes'),
                    'exact': task.get('exact', True)
                })
    
    return render_template('admin/calendar.html', 
                         year=year, month=month, view_type=view_type,
                         tasks=tasks, all_users=all_users,
                         days_in_month=days_in_month, first_weekday=first_weekday,
                         prev_month_days=prev_month_days, remaining_days=remaining_days,
                         today=today, all_tasks=all_tasks)


# ============== 任务导出功能 ==============

@admin_bp.get('/tasks/export')
@login_required
def export_tasks():
    """导出任务数据"""
    try:
        # 获取当前登录的管理员用户名
        admin_username = session.get('admin_username', '')
        if not admin_username:
            return jsonify({'error': '未登录'}), 401
        
        # 获取导出参数
        format_type = request.args.get('format', 'excel')
        view_type = request.args.get('view_type', 'month')
        year = int(request.args.get('year', datetime.date.today().year))
        month = int(request.args.get('month', datetime.date.today().month))
        
        # 获取过滤参数
        filters = {
            'task_type': request.args.get('task_type', ''),
            'target_user': request.args.get('target_user', ''),
            'status': request.args.get('status', ''),
            'date_from': request.args.get('date_from', ''),
            'date_to': request.args.get('date_to', '')
        }
        
        # 验证参数
        if format_type not in ['excel', 'csv', 'json', 'pdf']:
            return jsonify({'error': '不支持的导出格式'}), 400
        
        if view_type not in ['day', 'week', 'month']:
            return jsonify({'error': '不支持的视图类型'}), 400
        
        # 获取调度器实例和任务数据
        scheduler = current_app.config['WX_SCHEDULER']
        all_tasks = scheduler.tasks if scheduler else {}
        
        # 根据视图类型处理任务数据
        tasks = process_tasks_for_export(all_tasks, view_type, year, month)
        
        # 应用过滤条件
        filtered_tasks = apply_export_filters(tasks, filters)
        
        if not filtered_tasks:
            return jsonify({'error': '没有符合条件的任务数据'}), 404
        
        # 导入导出工具
        from webapp.utils.export_utils import (
            ExportManager, ExportConfig, ExportFormat, ViewType, create_task_data_from_dict
        )
        
        # 创建导出配置
        export_config = ExportConfig(
            format=ExportFormat(format_type),
            view_type=ViewType(view_type),
            year=year,
            month=month,
            filters=filters,
            include_metadata=True
        )
        
        # 创建导出管理器
        export_manager = ExportManager()
        
        # 验证配置
        if not export_manager.validate_config(export_config):
            return jsonify({'error': '导出配置无效'}), 400
        
        # 转换任务数据格式
        task_data_list = []
        for task in filtered_tasks:
            task_data = create_task_data_from_dict(task)
            task_data_list.append(task_data)
        
        # 执行导出
        export_result = export_manager.export_tasks(export_config, task_data_list)
        
        # 生成文件名
        timestamp = datetime.datetime.now().strftime('%Y%m%d_%H%M%S')
        view_suffix = {
            'day': '日视图',
            'week': '周视图', 
            'month': '月视图'
        }.get(view_type, '视图')
        
        format_ext = {
            'excel': 'xlsx',
            'csv': 'csv',
            'json': 'json',
            'pdf': 'pdf'
        }.get(format_type, 'txt')
        
        filename = f"任务列表_{view_suffix}_{year}_{month}_{timestamp}.{format_ext}"
        
        # 设置MIME类型
        mime_types = {
            'excel': 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
            'csv': 'text/csv',
            'json': 'application/json',
            'pdf': 'application/pdf'
        }
        
        # 返回文件下载
        from flask import send_file
        return send_file(
            io.BytesIO(export_result),
            mimetype=mime_types.get(format_type, 'application/octet-stream'),
            as_attachment=True,
            download_name=filename
        )
        
    except Exception as e:
        current_app.logger.error(f"导出任务失败: {e}")
        return jsonify({'error': f'导出失败: {str(e)}'}), 500


def process_tasks_for_export(all_tasks: Dict, view_type: str, year: int, month: int) -> List[Dict]:
    """处理任务数据用于导出"""
    tasks = []
    
    if view_type == 'month':
        # 月视图：显示指定日期任务
        for task_id, task in all_tasks.items():
            if task.get('type') == 'specific_date':
                task_date = task.get('specific_date')
                if task_date:
                    # 处理年度重复任务
                    if task.get('is_yearly_repeat', False):
                        # 检查是否在当前月份
                        if task_date.month == month:
                            # 创建当前年份的日期
                            current_year_date = datetime.date(year, task_date.month, task_date.day)
                            date_str = current_year_date.strftime('%Y-%m-%d')
                            
                            # 格式化时间显示
                            hour = task.get('hour', 0)
                            minute = task.get('minute', 0)
                            time_str = f"{hour:02d}:{minute:02d}"
                            
                            tasks.append({
                                'id': task_id,
                                'type': 'specific_date',
                                'message': task.get('message', ''),
                                'target_user': task.get('target_user', ''),
                                'time': time_str,
                                'enabled': task.get('enabled', True),
                                'created_by': task.get('created_by', ''),
                                'created_role': task.get('created_role', ''),
                                'is_yearly_repeat': True,
                                'created_at': task.get('created_at'),
                                'expire_at': task.get('expire_at'),
                                'last_sent_date': task.get('last_sent_date')
                            })
            else:
                        # 非年度重复，检查是否在当前月份
                        if task_date.year == year and task_date.month == month:
                            date_str = task_date.strftime('%Y-%m-%d')
                            
                            # 格式化时间显示
                            hour = task.get('hour', 0)
                            minute = task.get('minute', 0)
                            time_str = f"{hour:02d}:{minute:02d}"
                            
                            tasks.append({
                                'id': task_id,
                                'type': 'specific_date',
                                'message': task.get('message', ''),
                                'target_user': task.get('target_user', ''),
                                'time': time_str,
                                'enabled': task.get('enabled', True),
                                'created_by': task.get('created_by', ''),
                                'created_role': task.get('created_role', ''),
                                'is_yearly_repeat': False,
                                'created_at': task.get('created_at'),
                                'expire_at': task.get('expire_at'),
                                'last_sent_date': task.get('last_sent_date')
                            })
    
    elif view_type == 'day':
        # 日视图：显示每日任务
        for task_id, task in all_tasks.items():
            if task.get('type') == 'daily':
                # 格式化时间显示
                hour = task.get('hour', 0)
                minute = task.get('minute', 0)
                time_str = f"{hour:02d}:{minute:02d}"
                
                tasks.append({
                    'id': task_id,
                    'type': 'daily',
                    'message': task.get('message', ''),
                    'target_user': task.get('target_user', ''),
                    'time': time_str,
                    'enabled': task.get('enabled', True),
                    'created_by': task.get('created_by', ''),
                    'created_role': task.get('created_role', ''),
                    'hour': hour,
                    'minute': minute,
                    'random_range_minutes': task.get('random_range_minutes'),
                    'exact': task.get('exact', True),
                    'created_at': task.get('created_at'),
                    'expire_at': task.get('expire_at'),
                    'last_sent_date': task.get('last_sent_date')
                })
    
    elif view_type == 'week':
        # 周视图：显示每周任务
        for task_id, task in all_tasks.items():
            if task.get('type') == 'weekly':
                # 格式化时间显示
                hour = task.get('hour', 0)
                minute = task.get('minute', 0)
                time_str = f"{hour:02d}:{minute:02d}"
                weekday = task.get('weekday', 0)
                
                tasks.append({
                    'id': task_id,
                    'type': 'weekly',
                    'message': task.get('message', ''),
                    'target_user': task.get('target_user', ''),
                    'time': time_str,
                    'enabled': task.get('enabled', True),
                    'created_by': task.get('created_by', ''),
                    'created_role': task.get('created_role', ''),
                    'weekday': weekday,
                    'hour': hour,
                    'minute': minute,
                    'random_range_minutes': task.get('random_range_minutes'),
                    'exact': task.get('exact', True),
                    'created_at': task.get('created_at'),
                    'expire_at': task.get('expire_at'),
                    'last_sent_date': task.get('last_sent_date')
                })
    
    return tasks


def apply_export_filters(tasks: List[Dict], filters: Dict) -> List[Dict]:
    """应用导出过滤条件"""
    filtered_tasks = tasks
    
    # 任务类型过滤
    if filters.get('task_type'):
        filtered_tasks = [t for t in filtered_tasks if t.get('type') == filters['task_type']]
    
    # 目标用户过滤
    if filters.get('target_user'):
        filtered_tasks = [t for t in filtered_tasks if t.get('target_user') == filters['target_user']]
    
    # 状态过滤
    if filters.get('status'):
        if filters['status'] == 'enabled':
            filtered_tasks = [t for t in filtered_tasks if t.get('enabled')]
        elif filters['status'] == 'disabled':
            filtered_tasks = [t for t in filtered_tasks if not t.get('enabled')]
    
    # 日期范围过滤
    if filters.get('date_from') or filters.get('date_to'):
        filtered_tasks = [t for t in filtered_tasks if _filter_by_date_range(t, filters)]
    
    return filtered_tasks


def _filter_by_date_range(task: Dict, filters: Dict) -> bool:
    """根据日期范围过滤任务"""
    try:
        created_at = task.get('created_at')
        if not created_at:
            return True
        
        # 转换日期格式
        if isinstance(created_at, str):
            created_date = datetime.datetime.fromisoformat(created_at).date()
        else:
            created_date = created_at
        
        # 开始日期过滤
        if filters.get('date_from'):
            start_date = datetime.datetime.fromisoformat(filters['date_from']).date()
            if created_date < start_date:
                return False
        
        # 结束日期过滤
        if filters.get('date_to'):
            end_date = datetime.datetime.fromisoformat(filters['date_to']).date()
            if created_date > end_date:
                return False
        
        return True
        
    except Exception:
        # 如果日期解析失败，保留该任务
        return True


# 服务器端会话存储 - 解决Flask session序列化问题
_ai_chat_sessions = {}  # 全局字典存储会话数据

def get_ai_sessions():
    """获取AI会话存储"""
    return _ai_chat_sessions

def cleanup_expired_sessions():
    """清理过期的会话"""
    import datetime
    current_time = datetime.datetime.now()
    sessions_to_remove = []
    
    for sid, chat_session in _ai_chat_sessions.items():
        # 移除旧的UUID格式会话ID（不是以ai_session_开头的）
        if not sid.startswith('ai_session_'):
            sessions_to_remove.append(sid)
            continue
        
        # 移除过期的会话
        created_at = datetime.datetime.fromisoformat(chat_session['created_at'])
        if (current_time - created_at).total_seconds() > 86400:  # 24小时
            sessions_to_remove.append(sid)
    
    for sid in sessions_to_remove:
        del _ai_chat_sessions[sid]
        print(f"🗑️ 清理过期会话: {sid}")

# AI聊天系统相关路由
@admin_bp.route('/ai/chat/init', methods=['POST'])
@login_required
def ai_chat_init():
    """初始化或获取AI聊天会话"""
    try:
        import uuid
        import hashlib
        
        # 确保session是持久的
        session.permanent = True
        
        # 获取当前登录的管理员用户名
        current_user = session.get('admin_username', '管理员')
        
        # 基于用户生成持久化会话ID
        user_hash = hashlib.md5(current_user.encode('utf-8')).hexdigest()[:8]
        persistent_session_id = f"ai_session_{user_hash}"
        
        # 使用服务器端存储
        ai_sessions = get_ai_sessions()
        
        # 检查是否强制刷新会话
        force_refresh = request.get_json().get('force_refresh', False) if request.is_json else False
        
        # 清理过期的会话
        cleanup_expired_sessions()
        
        # 检查是否存在有效会话
        existing_session = ai_sessions.get(persistent_session_id)
        
        if existing_session and not force_refresh:
            # 使用现有会话
            session_id = persistent_session_id
            # 更新最后访问时间
            existing_session['last_accessed'] = datetime.datetime.now().isoformat()
            message = 'AI聊天会话已恢复'
        else:
            # 创建新会话
            session_id = persistent_session_id
            ai_sessions[session_id] = {
                'created_at': datetime.datetime.now().isoformat(),
                'last_accessed': datetime.datetime.now().isoformat(),
                'messages': [],
                'pending_tasks': [],
                'target_user': current_user,
                'uploaded_files': {},  # 添加文件存储
                'is_new_session': True  # 标记为新会话
            }
            message = 'AI聊天会话已初始化'
        
        # 在Flask session中只存储会话ID，不存储整个会话数据
        session['current_ai_session_id'] = session_id
        
        return jsonify({
            'success': True,
            'session_id': session_id,
            'message': message,
            'is_new_session': ai_sessions[session_id].get('is_new_session', False)
        })
    except Exception as e:
        return jsonify({
            'success': False,
            'error': f'初始化失败: {str(e)}'
        })


@admin_bp.route('/ai/chat/send', methods=['POST'])
@login_required
def ai_chat_send():
    """处理AI聊天消息"""
    try:
        data = request.get_json()
        session_id = data.get('session_id')
        message = data.get('message', '').strip()
        pending_tasks = data.get('tasks', [])
        file_id = data.get('file_id')  # 新增：支持文件ID
        
        if not session_id or not message:
            return jsonify({
                'success': False,
                'error': '缺少必要参数'
            })
        
        # 确保session是持久的
        session.permanent = True
        
        # 使用服务器端存储
        ai_sessions = get_ai_sessions()
        
        # 清理过期的会话
        cleanup_expired_sessions()
        
        # 添加调试信息
        print(f"🔍 发送消息调试信息:")
        print(f"   - 请求的session_id: {session_id}")
        print(f"   - 当前session中的会话: {list(ai_sessions.keys())}")
        print(f"   - 会话是否存在: {session_id in ai_sessions}")
        print(f"   - 文件ID: {file_id}")
        
        if session_id in ai_sessions:
            chat_session = ai_sessions[session_id]
            uploaded_files = chat_session.get('uploaded_files', {})
            print(f"   - 会话中的文件数量: {len(uploaded_files)}")
            print(f"   - 文件ID列表: {list(uploaded_files.keys())}")
            if file_id:
                print(f"   - 请求的文件ID是否存在: {file_id in uploaded_files}")
            
            # 添加更详细的会话信息调试
            print(f"   - 会话创建时间: {chat_session.get('created_at', 'N/A')}")
            print(f"   - 会话最后访问: {chat_session.get('last_accessed', 'N/A')}")
            print(f"   - 会话消息数量: {len(chat_session.get('messages', []))}")
            
            # 检查会话对象的内存地址
            print(f"   - 会话对象ID: {id(chat_session)}")
            print(f"   - ai_sessions对象ID: {id(ai_sessions)}")
        
        if session_id not in ai_sessions:
            # 提供更详细的错误信息
            error_msg = f'会话不存在 (请求ID: {session_id}, 可用会话: {list(ai_sessions.keys())})'
            print(f"❌ {error_msg}")
            return jsonify({
                'success': False,
                'error': '会话不存在'
            })
        
        chat_session = ai_sessions[session_id]
        
        # 如果有文件ID，处理文件+说明的组合
        if file_id:
            # 检查文件是否存在
            uploaded_files = chat_session.get('uploaded_files', {})
            parsing_tasks = chat_session.get('parsing_tasks', {})
            
            if file_id not in uploaded_files:
                return jsonify({
                    'success': False,
                    'error': '文件不存在或已过期'
                })
            
            file_info = uploaded_files[file_id]
            filename = file_info['filename']
            
            # 检查是否有异步解析任务
            if file_id in parsing_tasks:
                parse_task_id = parsing_tasks[file_id]
                
                # 获取解析状态
                from webapp.utils.async_file_parser import get_async_parser
                async_parser = get_async_parser()
                task_status = async_parser.get_task_status(parse_task_id)
                
                if task_status and task_status['status'] == 'completed':
                    # 基于用户输入判断是否明确下达“创建任务”意图
                    creation_keywords = ['创建', '生成', '设置', '设定', '添加', '建立', '下达', '导入', '转换', '转成', '保存', '提醒', '提醒我']
                    domain_keywords = ['任务', '提醒', '清单']
                    is_creation_intent = any(k in message for k in creation_keywords) and any(k in message for k in domain_keywords)

                    if is_creation_intent:
                        # 仅在用户明确下达任务时，基于解析结果生成任务清单（保留上下文）
                        # 添加用户消息到会话历史
                        chat_session['messages'].append({
                            'type': 'user',
                            'content': f'📎 文件: {filename}\n💬 说明: {message}',
                            'timestamp': datetime.datetime.now().isoformat(),
                            'file_id': file_id
                        })

                        # 结合解析内容与用户说明，走统一的对话处理以保留上下文
                        parsed_content = task_status.get('parsed_content', '')
                        combined_content = f"文件内容：\n{parsed_content}\n\n用户说明：\n{message}"

                        ai_result = process_ai_message(combined_content, chat_session.get('messages', []))

                        # 添加AI回复到会话历史
                        chat_session['messages'].append({
                            'type': 'ai',
                            'content': ai_result['message'],
                            'timestamp': datetime.datetime.now().isoformat()
                        })

                        # 清理临时文件和解析任务
                        import os
                        try:
                            if os.path.exists(file_info['temp_path']):
                                os.unlink(file_info['temp_path'])
                        except Exception as e:
                            print(f"⚠️ 清理临时文件失败: {e}")

                        # 从会话中移除文件信息和解析任务
                        del uploaded_files[file_id]
                        del parsing_tasks[file_id]
                        chat_session['uploaded_files'] = uploaded_files
                        chat_session['parsing_tasks'] = parsing_tasks

                        # 更新会话信息
                        chat_session['last_accessed'] = datetime.datetime.now().isoformat()
                        ai_sessions[session_id] = chat_session

                        print(f"✅ 异步解析+说明处理成功（已生成任务清单，保留上下文），会话已更新: {session_id}")

                        return jsonify({
                            'success': True,
                            'message': ai_result['message'],
                            'tasks': ai_result.get('tasks', []),
                            'target_user': ai_result.get('target_user'),
                            'checklist': ai_result.get('checklist')
                        })
                    else:
                        # 仅将文件解析结果作为上下文，不生成任何任务
                        # 添加用户消息到会话历史
                        chat_session['messages'].append({
                            'type': 'user',
                            'content': f'📎 文件: {filename}\n💬 说明: {message}',
                            'timestamp': datetime.datetime.now().isoformat(),
                            'file_id': file_id
                        })

                        # 给出引导性回复，提示用户明确下达创建任务的指令
                        ack_message = (
                            f'✅ 文件 "{filename}" 已解析并加入上下文（不创建任务）。\n'
                            f'如需生成任务清单，请明确指令，例如："按课表为每节课提前5分钟创建提醒"。'
                        )
                        chat_session['messages'].append({
                            'type': 'ai',
                            'content': ack_message,
                            'timestamp': datetime.datetime.now().isoformat()
                        })

                        # 不删除临时文件与解析任务，保留以便后续用户下达创建指令时使用
                        chat_session['last_accessed'] = datetime.datetime.now().isoformat()
                        ai_sessions[session_id] = chat_session

                        return jsonify({
                            'success': True,
                            'message': ack_message,
                            'tasks': [],
                            'target_user': None
                        })
                
                elif task_status and task_status['status'] == 'failed':
                    # 解析失败
                    error_msg = task_status.get('error', '文件解析失败')
                    
                    # 添加用户消息到会话历史
                    chat_session['messages'].append({
                        'type': 'user',
                        'content': f'📎 文件: {filename}\n💬 说明: {message}',
                        'timestamp': datetime.datetime.now().isoformat(),
                        'file_id': file_id
                    })
                    
                    # 添加AI回复到会话历史
                    chat_session['messages'].append({
                        'type': 'ai',
                        'content': f'❌ 文件解析失败: {error_msg}',
                        'timestamp': datetime.datetime.now().isoformat()
                    })
                    
                    # 清理临时文件和解析任务
                    import os
                    try:
                        if os.path.exists(file_info['temp_path']):
                            os.unlink(file_info['temp_path'])
                    except Exception as e:
                        print(f"⚠️ 清理临时文件失败: {e}")
                    
                    # 从会话中移除文件信息和解析任务
                    del uploaded_files[file_id]
                    del parsing_tasks[file_id]
                    chat_session['uploaded_files'] = uploaded_files
                    chat_session['parsing_tasks'] = parsing_tasks
                    
                    # 更新会话信息
                    chat_session['last_accessed'] = datetime.datetime.now().isoformat()
                    ai_sessions[session_id] = chat_session
                    
                    return jsonify({
                        'success': False,
                        'error': f'文件解析失败: {error_msg}'
                    })
                
                else:
                    # 解析尚未完成
                    return jsonify({
                        'success': False,
                        'error': '文件解析尚未完成，请稍候再试',
                        'is_parsing': True,
                        'progress': task_status.get('progress', 0) if task_status else 0
                    })
            
            else:
                # 没有异步解析任务，按用户意图决定是否立即生成任务
                creation_keywords = ['创建', '生成', '设置', '设定', '添加', '建立', '下达', '导入', '转换', '转成', '保存', '提醒', '提醒我']
                domain_keywords = ['任务', '提醒', '清单']
                is_creation_intent = any(k in message for k in creation_keywords) and any(k in message for k in domain_keywords)

                # 添加用户消息到会话历史（包含文件信息）
                chat_session['messages'].append({
                    'type': 'user',
                    'content': f'📎 文件: {filename}\n💬 说明: {message}',
                    'timestamp': datetime.datetime.now().isoformat(),
                    'file_id': file_id
                })

                if is_creation_intent:
                    # 仅在用户明确下达任务时，解析文件内容并结合说明，走统一对话处理以保留上下文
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
                        # 解析失败，返回错误
                        error_msg = f'文件解析失败：{str(e)}'
                        chat_session['messages'].append({
                            'type': 'ai',
                            'content': f'❌ {error_msg}',
                            'timestamp': datetime.datetime.now().isoformat()
                        })
                        ai_sessions[session_id] = chat_session
                        return jsonify({'success': False, 'error': error_msg})

                    combined_content = f"文件内容：\n{parsed_content}\n\n用户说明：\n{message}"
                    ai_result = process_ai_message(combined_content, chat_session.get('messages', []))

                    chat_session['messages'].append({
                        'type': 'ai',
                        'content': ai_result['message'],
                        'timestamp': datetime.datetime.now().isoformat()
                    })

                    # 清理临时文件
                    import os
                    try:
                        if os.path.exists(file_path):
                            os.unlink(file_path)
                    except Exception as e:
                        print(f"⚠️ 清理临时文件失败: {e}")

                    # 从会话中移除文件信息
                    del uploaded_files[file_id]
                    chat_session['uploaded_files'] = uploaded_files

                    # 更新会话信息
                    chat_session['last_accessed'] = datetime.datetime.now().isoformat()
                    ai_sessions[session_id] = chat_session

                    print(f"✅ 文件+说明处理成功（已生成任务清单，保留上下文），会话已更新: {session_id}")

                    return jsonify({
                        'success': True,
                        'message': ai_result['message'],
                        'tasks': ai_result.get('tasks', []),
                        'target_user': ai_result.get('target_user'),
                        'checklist': ai_result.get('checklist')
                    })
                else:
                    # 仅将文件作为上下文保留，不生成任何任务，也不立即解析
                    ack_message = (
                        f'✅ 已收到文件 "{filename}"，将其作为上下文保存（不创建任务）。\n'
                        f'当你明确下达创建任务的指令时，我会基于该文件生成任务清单。'
                    )
                    chat_session['messages'].append({
                        'type': 'ai',
                        'content': ack_message,
                        'timestamp': datetime.datetime.now().isoformat()
                    })

                    # 更新会话信息（保留文件以便后续使用）
                    chat_session['last_accessed'] = datetime.datetime.now().isoformat()
                    ai_sessions[session_id] = chat_session

                    return jsonify({
                        'success': True,
                        'message': ack_message,
                        'tasks': [],
                        'target_user': None
                    })
        
        else:
            # 普通文本消息处理
            # 优先判断是否为创建类意图，且用户未显式携带 file_id 的情况下，尝试自动绑定最近完成解析的文件
            creation_keywords = ['创建', '生成', '设置', '设定', '添加', '建立', '下达', '导入', '转换', '转成', '保存', '提醒', '提醒我']
            domain_keywords = ['任务', '提醒', '清单']
            is_creation_intent = any(k in message for k in creation_keywords) and any(k in message for k in domain_keywords)

            if is_creation_intent:
                uploaded_files = chat_session.get('uploaded_files', {})
                parsing_tasks = chat_session.get('parsing_tasks', {})

                try:
                    # 选择最近上传且解析完成的文件
                    from webapp.utils.async_file_parser import get_async_parser
                    async_parser = get_async_parser()

                    # 按上传时间倒序遍历候选文件
                    def parse_iso(ts):
                        try:
                            return datetime.datetime.fromisoformat(ts)
                        except Exception:
                            return datetime.datetime.min

                    sorted_candidates = sorted(
                        uploaded_files.items(),
                        key=lambda kv: parse_iso(kv[1].get('upload_time', '')),
                        reverse=True
                    )

                    selected_file_id = None
                    selected_file_info = None
                    selected_status = None

                    for fid, finfo in sorted_candidates:
                        if fid in parsing_tasks:
                            status = async_parser.get_task_status(parsing_tasks[fid])
                            if status and status.get('status') == 'completed':
                                selected_file_id = fid
                                selected_file_info = finfo
                                selected_status = status
                                break

                    if selected_file_id and selected_status:
                        filename = selected_file_info.get('filename', '已上传文件')

                        # 记录带文件上下文的用户消息
                        chat_session['messages'].append({
                            'type': 'user',
                            'content': f'📎 文件: {filename}\n💬 说明: {message}',
                            'timestamp': datetime.datetime.now().isoformat(),
                            'file_id': selected_file_id
                        })

                        parsed_content = selected_status.get('parsed_content', '')
                        combined_content = f"文件内容：\n{parsed_content}\n\n用户说明：\n{message}"

                        ai_response = process_ai_message(combined_content, chat_session.get('messages', []))

                        # 记录AI回复
                        chat_session['messages'].append({
                            'type': 'ai',
                            'content': ai_response['message'],
                            'timestamp': datetime.datetime.now().isoformat()
                        })

                        # 清理临时文件与解析任务
                        try:
                            import os
                            temp_path = selected_file_info.get('temp_path')
                            if temp_path and os.path.exists(temp_path):
                                os.unlink(temp_path)
                        except Exception as e:
                            print(f"⚠️ 清理临时文件失败: {e}")

                        # 从会话移除
                        try:
                            if selected_file_id in uploaded_files:
                                del uploaded_files[selected_file_id]
                            if selected_file_id in parsing_tasks:
                                del parsing_tasks[selected_file_id]
                            chat_session['uploaded_files'] = uploaded_files
                            chat_session['parsing_tasks'] = parsing_tasks
                        except Exception:
                            pass

                        # 更新会话
                        chat_session['last_accessed'] = datetime.datetime.now().isoformat()
                        ai_sessions[session_id] = chat_session

                        return jsonify({
                            'success': True,
                            'message': ai_response['message'],
                            'tasks': ai_response.get('tasks', []),
                            'target_user': ai_response.get('target_user'),
                            'checklist': ai_response.get('checklist')
                        })
                except Exception as e:
                    # 回退到普通对话路径
                    print(f"⚠️ 自动绑定已解析文件失败，将按普通消息处理: {e}")
            # 添加用户消息到会话历史
            chat_session['messages'].append({
                'type': 'user',
                'content': message,
                'timestamp': datetime.datetime.now().isoformat()
            })
            
            # 更新待处理任务
            chat_session['pending_tasks'] = pending_tasks
            
            # 调用AI处理消息（只传递消息历史，避免循环引用）
            ai_response = process_ai_message(message, chat_session.get('messages', []))
            
            # 添加AI回复到会话历史
            chat_session['messages'].append({
                'type': 'ai',
                'content': ai_response['message'],
                'timestamp': datetime.datetime.now().isoformat()
            })
            
            # 更新会话信息
            chat_session['last_accessed'] = datetime.datetime.now().isoformat()
            ai_sessions[session_id] = chat_session
            
            print(f"✅ 消息处理成功，会话已更新: {session_id}")
            
            return jsonify({
                'success': True,
                'message': ai_response['message'],
                'tasks': ai_response.get('tasks', []),
                'target_user': ai_response.get('target_user'),
                'checklist': ai_response.get('checklist')
            })
        
    except Exception as e:
        return jsonify({
            'success': False,
            'error': f'处理消息失败: {str(e)}'
        })


@admin_bp.route('/ai/chat/refresh', methods=['POST'])
@login_required
def ai_chat_refresh():
    """刷新AI聊天会话"""
    try:
        # 确保session是持久的
        session.permanent = True
        
        # 获取当前登录的管理员用户名
        current_user = session.get('admin_username', '管理员')
        
        # 基于用户生成持久化会话ID
        import hashlib
        user_hash = hashlib.md5(current_user.encode('utf-8')).hexdigest()[:8]
        persistent_session_id = f"ai_session_{user_hash}"
        
        # 使用服务器端存储
        ai_sessions = get_ai_sessions()
        
        # 清理过期的会话
        cleanup_expired_sessions()
        
        # 强制创建新会话
        ai_sessions[persistent_session_id] = {
            'created_at': datetime.datetime.now().isoformat(),
            'last_accessed': datetime.datetime.now().isoformat(),
            'messages': [],
            'pending_tasks': [],
            'target_user': current_user,
            'uploaded_files': {},  # 添加文件存储
            'is_new_session': True
        }
        
        # 在Flask session中只存储会话ID
        session['current_ai_session_id'] = persistent_session_id
        
        return jsonify({
            'success': True,
            'session_id': persistent_session_id,
            'message': 'AI聊天会话已刷新'
        })
    except Exception as e:
        return jsonify({
            'success': False,
            'error': f'刷新失败: {str(e)}'
        })


@admin_bp.route('/ai/chat/upload', methods=['POST'])
@login_required
def ai_chat_upload():
    """处理AI聊天文件上传 - 上传后立即开始后台解析"""
    try:
        session_id = request.form.get('session_id')
        file = request.files.get('file')
        
        if not session_id or not file:
            return jsonify({
                'success': False,
                'error': '缺少文件或会话ID'
            })
        
        # 确保session是持久的
        session.permanent = True
        
        # 使用服务器端存储
        ai_sessions = get_ai_sessions()
        
        # 清理过期的会话
        cleanup_expired_sessions()
        
        # 添加调试信息
        print(f"🔍 文件上传调试信息:")
        print(f"   - 请求的session_id: {session_id}")
        print(f"   - 当前session中的会话: {list(ai_sessions.keys())}")
        print(f"   - 会话是否存在: {session_id in ai_sessions}")
        
        if session_id in ai_sessions:
            chat_session = ai_sessions[session_id]
            print(f"   - 会话创建时间: {chat_session.get('created_at', 'N/A')}")
            print(f"   - 会话最后访问: {chat_session.get('last_accessed', 'N/A')}")
            print(f"   - 会话消息数量: {len(chat_session.get('messages', []))}")
            print(f"   - 会话对象ID: {id(chat_session)}")
            print(f"   - ai_sessions对象ID: {id(ai_sessions)}")
        
        if session_id not in ai_sessions:
            error_msg = f'会话不存在 (请求ID: {session_id}, 可用会话: {list(ai_sessions.keys())})'
            print(f"❌ {error_msg}")
            return jsonify({
                'success': False,
                'error': '会话不存在'
            })
        
        chat_session = ai_sessions[session_id]
        
        # 保存文件到临时目录
        import tempfile
        import os
        import uuid
        
        # 创建临时文件
        file_extension = os.path.splitext(file.filename)[1]
        temp_file = tempfile.NamedTemporaryFile(delete=False, suffix=file_extension)
        file.save(temp_file.name)
        temp_file.close()
        
        # 生成文件ID
        file_id = str(uuid.uuid4())
        
        # 保存文件信息到会话中
        if 'uploaded_files' not in chat_session:
            chat_session['uploaded_files'] = {}
        
        chat_session['uploaded_files'][file_id] = {
            'filename': file.filename,
            'temp_path': temp_file.name,
            'upload_time': datetime.datetime.now().isoformat()
        }
        
        # 添加文件上传消息到会话历史
        chat_session['messages'].append({
            'type': 'user',
            'content': f'📎 上传了文件: {file.filename}',
            'timestamp': datetime.datetime.now().isoformat(),
            'file_id': file_id
        })
        
        # 更新会话信息
        ai_sessions[session_id] = chat_session
        
        # 立即开始异步解析
        from webapp.utils.async_file_parser import get_async_parser
        async_parser = get_async_parser()
        parse_task_id = async_parser.start_parsing(
            file_path=temp_file.name,
            filename=file.filename,
            session_id=session_id
        )
        
        # 保存解析任务ID到会话中
        if 'parsing_tasks' not in chat_session:
            chat_session['parsing_tasks'] = {}
        chat_session['parsing_tasks'][file_id] = parse_task_id
        
        # 更新会话信息
        ai_sessions[session_id] = chat_session
        
        print(f"✅ 文件上传成功，文件ID: {file_id}, 解析任务ID: {parse_task_id}")
        
        return jsonify({
            'success': True,
            'message': f'✅ 文件 "{file.filename}" 上传成功！\n\n🔄 正在后台解析文件，请稍候...\n\n💡 您可以在解析过程中输入任务说明，解析完成后即可生成任务。',
            'file_id': file_id,
            'filename': file.filename,
            'parse_task_id': parse_task_id,
            'is_parsing': True
        })
        
    except Exception as e:
        return jsonify({
            'success': False,
            'error': f'文件上传失败: {str(e)}'
        })


@admin_bp.route('/ai/chat/parse-status', methods=['POST'])
@login_required
def ai_chat_parse_status():
    """查询文件解析状态"""
    try:
        data = request.get_json()
        session_id = data.get('session_id')
        file_id = data.get('file_id')
        
        if not session_id or not file_id:
            return jsonify({
                'success': False,
                'error': '缺少会话ID或文件ID'
            })
        
        # 使用服务器端存储
        ai_sessions = get_ai_sessions()
        
        if session_id not in ai_sessions:
            return jsonify({
                'success': False,
                'error': '会话不存在'
            })
        
        chat_session = ai_sessions[session_id]
        parsing_tasks = chat_session.get('parsing_tasks', {})
        
        if file_id not in parsing_tasks:
            return jsonify({
                'success': False,
                'error': '文件解析任务不存在'
            })
        
        parse_task_id = parsing_tasks[file_id]
        
        # 获取解析状态
        from webapp.utils.async_file_parser import get_async_parser
        async_parser = get_async_parser()
        task_status = async_parser.get_task_status(parse_task_id)
        
        if not task_status:
            return jsonify({
                'success': False,
                'error': '解析任务不存在'
            })
        
        return jsonify({
            'success': True,
            'status': task_status['status'],
            'progress': task_status['progress'],
            'message': task_status.get('message', ''),
            'is_completed': task_status['status'] == 'completed',
            'is_failed': task_status['status'] == 'failed',
            'error': task_status.get('error')
        })
        
    except Exception as e:
        return jsonify({
            'success': False,
            'error': f'查询状态失败: {str(e)}'
        })


@admin_bp.route('/ai/chat/execute', methods=['POST'])
@login_required
def ai_chat_execute():
    """执行AI聊天中的数据库操作"""
    try:
        data = request.get_json()
        session_id = data.get('session_id')
        tasks = data.get('tasks', [])
        
        if not session_id or not tasks:
            return jsonify({
                'success': False,
                'error': '缺少必要参数'
            })
        
        # 获取会话信息（使用服务器端全局存储，与其他接口保持一致）
        ai_sessions = get_ai_sessions()
        # 可选：在执行前清理过期会话
        cleanup_expired_sessions()
        if session_id not in ai_sessions:
            error_msg = f'会话不存在 (请求ID: {session_id}, 可用会话: {list(ai_sessions.keys())})'
            print(f"❌ {error_msg}")
            return jsonify({
                'success': False,
                'error': '会话不存在'
            })
        
        chat_session = ai_sessions[session_id]
        # 使用当前登录的管理员用户作为目标用户
        target_user = session.get('admin_username', '管理员')
        
        # 执行任务创建
        db = current_app.config['WX_DB']
        saved_count = 0
        
        for task_data in tasks:
            try:
                # 生成任务ID
                import random
                from datetime import datetime
                task_id = f"ai_task_{int(datetime.now().timestamp())}_{random.randint(1000, 9999)}"
                
                # 准备任务数据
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
                    'created_by': session.get('admin_username', 'admin'),
                    'created_role': 'admin'
                }
                
                # 使用正确的方法保存任务
                if db.save_scheduled_task(task_dict):
                    saved_count += 1
                    
            except Exception as e:
                print(f"创建任务失败: {str(e)}")
                continue
        
        # 清空待处理任务
        chat_session['pending_tasks'] = []
        ai_sessions[session_id] = chat_session
        
        return jsonify({
            'success': True,
            'saved_count': saved_count,
            'message': f'成功创建 {saved_count} 个任务'
        })
        
    except Exception as e:
        return jsonify({
            'success': False,
            'error': f'执行失败: {str(e)}'
        })


@admin_bp.route('/ai/chat')
@login_required
def ai_chat():
    """AI聊天页面"""
    return render_template('admin/ai_chat.html')


def process_ai_message(message, messages_history):
    """处理AI消息"""
    try:
        # 导入AI处理模块
        from webapp.utils.glm_api import GLMClient
        
        # 获取当前登录的管理员用户名
        current_user = session.get('admin_username', '管理员')
        
        # 构建上下文（最近20条消息，提供更好的记忆）
        recent_messages = messages_history[-20:] if len(messages_history) > 20 else messages_history
        context_messages = []
        
        for msg in recent_messages:
            if msg['type'] == 'user':
                context_messages.append({
                    'role': 'user',
                    'content': msg['content']
                })
            elif msg['type'] == 'ai':
                context_messages.append({
                    'role': 'assistant',
                    'content': msg['content']
                })
        
        # 添加当前消息
        context_messages.append({
            'role': 'user',
            'content': message
        })
        
        # 添加调试信息
        print(f"🧠 上下文记忆调试:")
        print(f"   - 历史消息总数: {len(messages_history)}")
        print(f"   - 使用的上下文消息数: {len(context_messages)}")
        print(f"   - 最近消息预览: {[msg['content'][:50] + '...' if len(msg['content']) > 50 else msg['content'] for msg in recent_messages[-3:]]}")
        
        # 构建系统提示词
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

重要：所有任务的目标用户(target_user)都必须是"{current_user}"，这是当前登录的管理员用户。不要询问用户指定目标用户，直接使用"{current_user}"作为target_user。

上下文记忆：
- 记住之前的对话内容
- 理解用户的偏好和习惯
- 基于历史对话提供更精准的建议
- 如果用户提到"之前"、"刚才"、"上次"等词汇，要结合对话历史来理解

请根据用户的需求和对话历史，解析出具体的任务信息。优先使用函数工具生成“任务清单”，调用 create_task_checklist，并在其中的 tasks 数组里罗列待创建任务（不要直接落库）。只有当信息不足时，才向用户追问澄清。

返回格式示例（供文字展示用，实际应通过函数调用返回清单）：
{{
    "message": "我已经理解了你的需求，准备创建以下任务：",
    "tasks": [
        {{
            "type": "daily",
            "time": "08:00",
            "hour": 8,
            "minute": 0,
            "message": "早上好，记得开会",
            "target_user": "{current_user}"
        }}
    ],
    "target_user": "{current_user}"
}}

如果用户的需求不够明确，请询问更多细节，不要返回tasks字段。

函数工具使用说明：
- 统一调用 create_task_checklist 生成清单（title、summary、notes 可选，tasks 必填）
- tasks 中的每一项包含 type、time、message，可选 weekday/specific_date/is_yearly_repeat 等
- target_user 固定为“{current_user}”
"""
        
        # 调用AI API
        glm_client = GLMClient()
        response = glm_client.chat_with_text(
            prompt=message,
            system_message=system_prompt,
            context_messages=context_messages[:-1]  # 排除当前消息，因为会单独添加
        )
        
        # 解析AI回复
        if response.get('success'):
            ai_response = response.get('content', '')
            
            # 检查是否有工具调用（任务创建）
            if response.get('has_tool_calls'):
                # 从工具调用执行结果中提取任务
                tasks = []
                target_user = current_user  # 使用当前登录的管理员用户
                
                # 从execution_results中提取任务信息
                execution_results = response.get('execution_results', [])
                checklist = None
                for result in execution_results:
                    # 新增：若模型返回 create_task_checklist，则优先使用清单
                    if result.get('function_name') == 'create_task_checklist' and result.get('success'):
                        checklist = result.get('checklist', {})
                        # 归一化 tasks 字段为后续执行接口可直接使用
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
                    # 兼容旧的 single/batch 结果
                    for result in execution_results:
                        if result.get('function_name') == 'create_single_task' and result.get('success'):
                            task_data = result.get('task_data', {})
                            task = {
                                'type': task_data.get('type', 'daily'),
                                'message': task_data.get('message', ''),
                                'time': task_data.get('time', '09:00'),
                                'hour': int(task_data.get('time', '09:00').split(':')[0]),
                                'minute': int(task_data.get('time', '09:00').split(':')[1])
                            }
                            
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
                                task = {
                                    'type': task_data.get('type', 'daily'),
                                    'message': task_data.get('message', ''),
                                    'time': task_data.get('time', '09:00'),
                                    'hour': int(task_data.get('time', '09:00').split(':')[0]),
                                    'minute': int(task_data.get('time', '09:00').split(':')[1])
                                }
                                
                                if task_data.get('type') == 'weekly':
                                    task['weekday'] = task_data.get('weekday', 0)
                                elif task_data.get('type') == 'specific_date':
                                    task['specific_date'] = task_data.get('specific_date')
                                    task['is_yearly_repeat'] = task_data.get('is_yearly_repeat', False)
                                
                                tasks.append(task)
                
                # 构造用于前端展示的消息
                display_message = ai_response or '我已经理解了你的需求，准备创建以下任务：'
                if checklist and checklist.get('title'):
                    display_message = f"{checklist.get('title')}\n{checklist.get('summary') or ''}"
                
                return {
                    'message': display_message,
                    'tasks': tasks,
                    'target_user': target_user,
                    'checklist': checklist  # 供前端展示更丰富的信息
                }
            else:
                # 普通对话回复
                return {
                    'message': ai_response,
                    'tasks': [],
                    'target_user': None
                }
        else:
            # API调用失败
            return {
                'message': f'抱歉，AI服务暂时不可用：{response.get("error", "未知错误")}',
                'tasks': [],
                'target_user': None
            }
        
    except Exception as e:
        return {
            'message': f'抱歉，处理你的消息时出现了错误：{str(e)}。请重试或联系管理员。',
            'tasks': [],
            'target_user': None
        }


def process_uploaded_file(file):
    """处理上传的文件"""
    try:
        # 获取当前登录的管理员用户名
        current_user = session.get('admin_username', '管理员')
        
        # 获取文件信息
        filename = file.filename
        file_content = file.read()
        
        # 根据文件类型处理
        if filename.lower().endswith(('.txt', '.md', '.docx', '.doc')):
            # 支持的文件类型：文本文件和Word文档
            from webapp.utils.glm_api import GLMClient
            glm_client = GLMClient()
            
            if filename.lower().endswith(('.txt', '.md')):
                # 文本文件
                text_content = file_content.decode('utf-8', errors='ignore')
                response = glm_client.parse_schedule_text(text_content)
            else:
                # Word文档 - 使用文档解析功能
                import tempfile
                import os
                
                # 创建临时文件
                with tempfile.NamedTemporaryFile(delete=False, suffix=os.path.splitext(filename)[1]) as temp_file:
                    temp_file.write(file_content)
                    temp_file_path = temp_file.name
                
                try:
                    # 使用新的文件解析API
                    response = glm_client.parse_document_file_with_api(temp_file_path)
                finally:
                    # 清理临时文件
                    if os.path.exists(temp_file_path):
                        os.unlink(temp_file_path)
            
            # 处理AI响应 - 新API直接返回任务列表
            if response.get('success'):
                ai_response = response.get('message', '文档解析成功，已创建定时任务。')
                tasks = response.get('tasks', [])
                target_user = current_user  # 使用当前登录的管理员用户
                
                # 转换任务格式以匹配前端期望
                formatted_tasks = []
                for task in tasks:
                    formatted_task = {
                        'type': task.get('type', 'daily'),
                        'message': task.get('message', ''),
                        'time': task.get('time', '09:00'),
                        'hour': task.get('hour', 9),
                        'minute': task.get('minute', 0)
                    }
                    
                    if task.get('type') == 'weekly':
                        formatted_task['weekday'] = task.get('weekday', 0)
                    elif task.get('type') == 'specific_date':
                        formatted_task['specific_date'] = task.get('specific_date')
                        formatted_task['is_yearly_repeat'] = task.get('is_yearly_repeat', False)
                    
                    formatted_tasks.append(formatted_task)
                
                tasks = formatted_tasks
                
                return {
                    'message': ai_response or f'已分析文件 {filename}，提取了以下任务：',
                    'tasks': tasks,
                    'target_user': target_user
                }
            else:
                # API调用失败
                return {
                    'message': f'文件分析失败：{response.get("error", "未知错误")}',
                    'tasks': [],
                    'target_user': None
                }
            
        else:
            # 其他文件类型暂时不支持
            return {
                'message': f'文件 {filename} 格式暂不支持，请上传 .txt、.md、.docx 或 .doc 格式的文件。',
                'tasks': [],
                'target_user': None
            }
            
    except Exception as e:
        return {
            'message': f'文件处理失败：{str(e)}',
            'tasks': [],
            'target_user': None
        }


def process_uploaded_file_with_description(file_path, filename, description):
    """处理上传的文件+用户说明的组合"""
    try:
        # 获取当前登录的管理员用户名
        current_user = session.get('admin_username', '管理员')
        
        # 根据文件类型处理
        if filename.lower().endswith(('.txt', '.md', '.docx', '.doc')):
            # 支持的文件类型：文本文件和Word文档
            from webapp.utils.glm_api import GLMClient
            glm_client = GLMClient()
            
            if filename.lower().endswith(('.txt', '.md')):
                # 文本文件
                with open(file_path, 'r', encoding='utf-8', errors='ignore') as f:
                    text_content = f.read()
                
                # 结合文件内容和用户说明
                combined_content = f"文件内容：\n{text_content}\n\n用户说明：\n{description}"
                response = glm_client.parse_schedule_text(combined_content)
            else:
                # Word文档 - 使用文档解析功能
                try:
                    # 使用新的文件解析API，并添加用户说明
                    response = glm_client.parse_document_file_with_api(file_path, additional_text=description)
                except Exception as e:
                    print(f"⚠️ 文档解析失败: {e}")
                    return {
                        'message': f'文档解析失败：{str(e)}',
                        'tasks': [],
                        'target_user': None
                    }
            
            # 处理AI响应 - 新API直接返回任务列表
            if response.get('success'):
                ai_response = response.get('message', '文档解析成功，已创建定时任务。')
                tasks = response.get('tasks', [])
                target_user = current_user  # 使用当前登录的管理员用户
                
                # 转换任务格式以匹配前端期望
                formatted_tasks = []
                for task in tasks:
                    formatted_task = {
                        'type': task.get('type', 'daily'),
                        'message': task.get('message', ''),
                        'time': task.get('time', '09:00'),
                        'hour': task.get('hour', 9),
                        'minute': task.get('minute', 0)
                    }
                    
                    if task.get('type') == 'weekly':
                        formatted_task['weekday'] = task.get('weekday', 0)
                    elif task.get('type') == 'specific_date':
                        formatted_task['specific_date'] = task.get('specific_date')
                        formatted_task['is_yearly_repeat'] = task.get('is_yearly_repeat', False)
                    
                    formatted_tasks.append(formatted_task)
                
                tasks = formatted_tasks
                
                return {
                    'message': ai_response or f'已分析文件 {filename} 并结合您的说明，提取了以下任务：',
                    'tasks': tasks,
                    'target_user': target_user
                }
            else:
                # API调用失败
                return {
                    'message': f'文件分析失败：{response.get("error", "未知错误")}',
                    'tasks': [],
                    'target_user': None
                }
            
        else:
            # 其他文件类型暂时不支持
            return {
                'message': f'文件 {filename} 格式暂不支持，请上传 .txt、.md、.docx 或 .doc 格式的文件。',
                'tasks': [],
                'target_user': None
            }
            
    except Exception as e:
        return {
            'message': f'文件处理失败：{str(e)}',
            'tasks': [],
            'target_user': None
        }

