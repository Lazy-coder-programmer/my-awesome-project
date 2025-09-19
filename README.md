# WX Auto | 微信自动化定时助手（含Web管理与API）

一个基于 wxauto + Flask 的微信自动化定时发送与监听系统，支持：
- 管理员与服务用户两套控制台（网页）
- 定时发送：每日/每周/指定日期、随机范围、时间段任务
- 队列化发送（优先级、重试、统计）、并发安全
- 聊天命令一键增删查改任务（管理员/服务用户）
- 监听规则：收到特定消息自动回复
- 开放 API：第三方系统可创建任务/查询任务/发送消息/上传文件后发送
- AI 导入：文本/文件/对话式生成任务（对接“智谱AI GLM”，可选）

> 注意：本项目基于桌面版微信，通过 `wxauto` 操控。运行环境需安装 Windows + 微信客户端并保持登录。

---

## 目录
- 特性概览
- 快速开始
- 运行方式
- 配置说明（config.ini）
- Web 控制台
- 聊天命令
- 开放 API
- AI 导入（可选）
- 数据库存储
- 生产部署建议
- 常见问题（FAQ）
- 许可证

---

## 特性概览
- 管理侧与服务侧：`/admin` 管理后台、`/service` 服务用户控制台
- 定时任务：
  - 每日/每周/指定日期
  - 固定时刻与“±随机范围”
  - 时间段内随机（每日/每周）
  - 指定日期支持“每年重复”
- 队列发送：优先级、超时、重试、统计、激活聊天窗口缓存
- 监听自动回复：多种匹配方式（精确/模糊/前缀/后缀）
- API：任务管理、日志查询、队列状态、文本/文件发送、表单上传后发送
- 服务码/邀请体系：支持注册、通行密钥登录、特权邀请码

---

## 快速开始

### 环境要求
- Windows 10/11（需安装并登录 Windows 版微信）
- Python 3.9+

### 安装依赖
```bash
pip install -r requirements.txt
```

`requirements.txt` 主要依赖：
- wxauto
- Flask 3.x
- waitress（生产级 WSGI）
- requests
- openpyxl、reportlab（导出功能可选）

### 准备配置
在项目根目录创建 `config.ini`（UTF-8 编码，避免中文乱码）。示例：
```ini
[Web]
host = 127.0.0.1
port = 5000
debug = false
secret_key = change-this-secret-in-config-please
admin_username = admin
admin_password = admin123
service_access_token =
# 可选：永久服务码（逗号分隔）
permanent_service_codes = 
# 可选：特权邀请服务码（逗号分隔）
privileged_invite_codes = 

[Admin]
# 管理员账号昵称/群名，逗号分隔；仅这些来源的消息被视为管理员上下文
admin_users = your_wechat_nickname
# 聊天命令前缀（管理员）
task_command_prefix = !task
# 服务用户命令前缀
service_command_prefix = !set
# 可选：服务用户ID（允许在服务端控制台使用）
service_users = 
# 可选：服务群聊名称（群内@你时可触发特定指令）
service_groups = 

[Database]
# SQLite 文件路径
db_path = wx_auto.db

[Logging]
log_retention_days = 30
debug_mode = true

[Tasks]
# 默认精确匹配
default_exact_match = true
# 默认随机范围（分钟）
default_random_range = 30
# 管理员默认到期天数（0=永久）
default_expire_days_admin = 0
# 服务用户默认到期天数（0=永久，默认30）
default_expire_days_service = 30

[Listeners]
# 默认匹配类型：exact|fuzzy|startswith|endswith
default_match_type = exact
# 默认是否区分大小写
default_case_sensitive = false

[AI]
# 可选：启用智谱AI需配置
zhipu_api_key = 
default_text_model = glm-4.5-air
default_vision_model = glm-4.5v
max_retries = 3
```

> 提示：所有 `.py` 均从项目根目录执行；请用 UTF-8 保存配置与模板，避免中文乱码。

---

## 运行方式
项目提供三种入口，均从项目根目录执行：

- 仅跑 Web 管理（适合远程控制）：
```bash
python server_main.py
```
- 仅跑 Web（旧入口，等价形态）：
```bash
python web_main.py
```
- 一体化运行（主进程持有微信，Web 作为守护线程）：
```bash
python main.py
```

运行后访问：`http://<host>:<port>/`（默认跳转到 `/admin/dashboard`）。

> 初次运行会初始化 SQLite 数据库，自动建表与必要的迁移；控制台显示 WAL 优化等日志。

---

## 配置说明要点
- Web 管理登录：`admin_username` / `admin_password`
- 管理员上下文：只有来自 `Admin.admin_users` 列表中的聊天消息才被视为管理员命令
- 服务用户：注册后使用通行密钥登录 `/service` 控制台；其任务目标固定为“自己”
- 服务码体系：
  - 永久服务码：由配置导入或后台生成
  - 特权邀请码：可为特权用户批量生成一次性邀请码

---

## Web 控制台
- 管理端 `/admin`：
  - 控制台：数据库统计、队列状态、清空队列、清理旧日志
  - 任务列表、监听规则、AI 导入、服务码管理、API Key 管理
- 服务端 `/service`：
  - 注册（使用服务码）/ 登录（通行密钥）
  - 提交个人提醒任务（每日/每周/指定日期、随机范围、时间段）
  - 任务列表、删除任务

健康检查：`/healthz` 返回 JSON（数据库/队列运行状态）。

---

## 聊天命令
管理员命令前缀默认 `!task`；服务用户命令前缀 `!set`。

- 列表：
  - 管理员：`!task list`
  - 服务用户：`!set list`
- 状态（仅管理员）：`!task status`
- 新增（每日 固定/随机）：
  - 管理员：`!task add daily <task_id> <user> <HH:MM[±R]> <message> [-exp <天数|permanent>]`
  - 服务用户：`!set add daily <task_id> <HH:MM[±R]> <message> [-exp <天数|permanent>]`
- 新增（每周 固定/随机）：
  - 管理员：`!task add weekly <task_id> <user> <weekday> <HH:MM[±R]> <message> [-exp <天数|permanent>]`
  - 服务用户：`!set add weekly <task_id> <weekday> <HH:MM[±R]> <message> [-exp <天数|permanent>]`
- 新增（每日/每周 时间段）：
  - 管理员：`!task add range daily|weekly <task_id> [<user>|<weekday>] <HH:MM-HH:MM> <message>`
  - 服务用户：`!set add range daily|weekly <task_id> [<weekday>] <HH:MM-HH:MM> <message>`
- 指定日期：
  - 服务端/管理员对应 API/表单支持：`specific_date=YYYY-MM-DD`、`is_yearly_repeat=true`
- 删除：
  - 单个：`!task del <task_id>` / `!set del <task_id>`
  - 批量（服务用户）：`!set del all`
  - 批量（管理员）：`!task del all [-g <服务用户id|all>]`
- 启用/禁用：`!task enable <task_id>` / `!task disable <task_id>`（服务用户同理 `!set`）
- 更新：
  - 消息：`update <task_id> message <new_message>`
  - 时间：`update <task_id> time <HH:MM>`
  - 随机：`update <task_id> random <R>`

说明：
- `weekday`: 0=周一 ... 6=周日
- 随机写法：`HH:MM±R` 或 `HH:MM+-R`
- 建议 `message` 避免空格（当前未做引号解析）

---

## 开放 API
所有 API 均挂载于 `/api`，采用 API Key 验证：
- 通过管理端“API Key 管理”生成 Key，并记录/启停/删除
- 在请求头 `X-API-Key` 或 `?api_key=` 或 body 字段提供

典型接口（JSON）：

1) 创建任务（服务用户仅能给自己创建）
POST `/api/tasks`
```json
{
  "task_id": "api_task_001",
  "created_by": "wxid_xxx",
  "target_user": "wxid_xxx",
  "message": "喝水",
  "task_type": "daily",
  "exact": true,
  "hour": 9,
  "minute": 0,
  "random_range_minutes": 30
}
```
- 时间段任务：提供 `is_range_task=true`、`start_hour/start_minute/end_hour/end_minute`，`task_type=daily|weekly`，每周再加 `weekday`
- 指定日期：`task_type=specific_date`，必填 `specific_date=YYYY-MM-DD`，可选 `is_yearly_repeat`

2) 任务列表
GET `/api/tasks`

3) 删除任务
DELETE `/api/tasks/<task_id>`

4) 查询执行日志
GET `/api/logs?limit=100&offset=0[&task_type=daily|weekly|specific_date]`

5) 队列状态
GET `/api/queue`

6) 发送文本（立即入队）
POST `/api/send/text`
```json
{ "target_user": "wxid_xxx", "message": "Hi", "exact": true }
```

7) 发送文件（立即入队）
POST `/api/send/file`
```json
{ "target_user": "wxid_xxx", "file_path": "D:/tmp/a.pdf", "exact": true }
```

8) 上传并发送文件（multipart/form-data）
POST `/api/upload/send/file`
- form fields: `file`, `target_user`, `exact=true|false`

响应统一格式：`{"ok": true|false, data|error}`，并记录 API 调用日志（可在后台查看分页日志）。

---

## AI 导入（可选）
- 模块：`webapp/utils/glm_api.py`，依赖 `config.ini` 的 `[AI]` 配置，使用“智谱AI GLM”接口
- 管理端路由：`/admin/ai/import/...` 包括：
  - `POST /text`：从文本提取/生成任务
  - `POST /file`：文件+可选文本，OCR/解析后生成任务
  - `POST /plan`：按场景自动规划任务（work/student/health/...）
  - `POST /chat`：对话式导入（返回可读回复与生成任务摘要）

> 未配置 API Key 将无法使用上述 AI 能力。

---

## 数据库存储
- SQLite 文件：`wx_auto.db`（默认）
- 初始化：自动建表、WAL、性能参数设置
- 表：定时任务、监听规则、执行日志、服务用户、服务码、API Key、API 调用日志等

---

## 生产部署建议
- 使用 `server_main.py` 作为主入口，通过 waitress 提供 WSGI 服务
- Windows 保持桌面会话与微信登录，关闭系统休眠
- 配置 `Web.secret_key`、管理员口令；限制对外访问（Nginx 反代 + 基础鉴权/白名单）
- 定期清理日志（后台入口）与备份数据库

---

## 常见问题（FAQ）
- Q: 中文页面或配置出现乱码？
  - A: 请确保文件均为 UTF-8 编码，并在编辑器/IDE 中禁用 GBK 自动识别。
- Q: 找不到/无法激活聊天窗口？
  - A: 需确保 Windows 版微信打开且已登录；系统会尝试激活窗口并做兼容处理。
- Q: 服务用户注册失败/服务码无效？
  - A: 确认后台生成的服务码仍在有效期且未超使用次数；或按配置导入永久/特权码。
- Q: API 返回 invalid api key？
  - A: 先在后台生成 API Key，启用后在请求中携带。

---

## 许可证
MIT License