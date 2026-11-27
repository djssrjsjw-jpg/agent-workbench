# 企业运营分析智能体 · 全栈工作台

基于 **FastAPI + SQLite + 原生 HTML/CSS/JS** 的企业级 Agent 工作台，前后端同源部署，零前端构建依赖。

- 前端：AI 对话（推荐任务 / 模型原文回答）、任务管理（统计 / 筛选 / 搜索）、智能体配置（模型参数 / 工具开关）
- 后端：配置、对话、项目、任务、模型共 5 组 REST API，数据持久化于 SQLite
- 回答生成：接入 **DeepSeek** 大模型（密钥存于 `config/llm.env`），页面直接展示模型返回的原文

---

## 一、技术栈

| 层 | 技术 | 说明 |
| --- | --- | --- |
| 前端 | 原生 HTML / CSS / JavaScript | 无需 Node.js 与构建工具 |
| 后端 | Python 3.10+ / FastAPI / Uvicorn | 自带 Swagger 接口文档 `/docs` |
| 数据库 | SQLite（Python 标准库 sqlite3） | 免安装，单文件 `data/app.db` |
| 大模型 | DeepSeek（`deepseek-chat`） | 密钥配置于 `config/llm.env`，失败时返回明确错误 |

## 二、目录结构

```
agent_5/
├── index.html              # 前端入口页面（结构 + 全部视图 + 弹窗/抽屉）
├── css/
│   └── styles.css          # 设计令牌与全站样式
├── js/
│   └── app.js              # 前端交互（fetch / SSE 调用 /api/*，渲染数据）
├── run.py                  # 启动脚本：python run.py（IPv4 + IPv6 双监听）
├── requirements.txt        # Python 依赖清单
├── .gitignore              # 忽略密钥、运行时数据与构建产物
├── config/
│   ├── llm.env             # 【本地密钥】DeepSeek 密钥与模型参数（不提交）
│   └── llm.env.example     # 配置示例，复制为 llm.env 后填密钥
├── server/                 # 后端包
│   ├── main.py             # FastAPI 入口：路由注册 + 前端静态托管
│   ├── database.py         # SQLite 连接、建表、字段迁移、种子数据
│   ├── schemas.py          # Pydantic 入参校验模型
│   ├── llm_config.py       # 读取 config/llm.env 的模型接入配置
│   ├── routers/            # 路由层（按业务域划分）
│   │   ├── config.py       #   配置读写 / 恢复默认 / 模型列表 / 配置调试
│   │   ├── chat.py         #   会话 / 流式对话 / 检查点回溯 / 对话分支 / 历史
│   │   ├── projects.py     #   项目列表 / 创建
│   │   └── tasks.py        #   任务列表 / 详情 / 计划 / 执行 / 中止 / 步骤回溯
│   └── services/
│       └── agent.py        # 调用 DeepSeek（SSE 流式 + 缓存），返回模型原文
└── data/                   # 运行时生成（不提交）
    └── app.db              # SQLite 数据库
```

## 三、快速开始

### 1. 环境要求

- Python 3.10 或以上（`python --version` 确认）

### 2. 安装依赖

```bash
pip install -r requirements.txt
```

依赖仅 3 项：`fastapi`、`uvicorn[standard]`、`python-multipart`（文件上传）。

### 3. 启动服务

在项目根目录执行：

```bash
python run.py
```

首次启动自动完成：建表 → 写入默认配置 / 示例项目 / 示例会话 / 4 条示例任务。

### 4. 访问

| 入口 | 地址 |
| --- | --- |
| 工作台页面 | http://127.0.0.1:8000/ （或 http://localhost:8000/） |
| 接口文档（Swagger） | http://127.0.0.1:8000/docs |

服务同时监听 IPv4 与 IPv6，`127.0.0.1`、`localhost`、`[::1]` 均可访问。
停止服务：在运行终端按 `Ctrl + C`。

## 四、功能与接口对照

### 4.1 配置 `server/routers/config.py`

| 方法 | 路径 | 说明 | 对应前端操作 |
| --- | --- | --- | --- |
| GET | `/api/config` | 读取智能体配置 | 进入「配置」页自动填充表单 |
| PUT | `/api/config` | 保存配置（名称/模型/温度/Tokens/提示词/工具开关） | 「保存配置」按钮 |
| POST | `/api/config/reset` | 恢复默认配置 | 「恢复默认」按钮 |
| GET | `/api/models` | 可选推理模型列表 | 配置页与对话输入区下拉框 |
| POST | `/api/config/test` | 用当前表单参数真实调用一次模型，返回回答 / 耗时 / 生效工具 | 「测试模型」按钮（无需保存即可调试） |

保存后对话空状态的智能体名称、职责、已启用工具数会同步更新；温度参数会体现在回答的「解析任务意图」步骤中。

### 4.2 对话 `server/routers/chat.py`

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| POST | `/api/chat` | 发送消息，**SSE 流式**返回模型原文；`conversation_id` 为空时自动建会话 |
| GET | `/api/conversations?limit=50` | 历史对话列表（仅有消息的会话，最新在前，含消息数与最后活动时间） |
| POST | `/api/conversations` | 新建空会话 |
| POST | `/api/conversations/resolve` | 按 `project_id` 或 `task_id` 定位（或创建）会话，返回会话与全部消息 |
| GET | `/api/conversations/{id}` | 读取会话详情与消息 |
| DELETE | `/api/conversations/{id}/messages` | 清空会话消息（「清空对话」按钮） |
| POST | `/api/conversations/{id}/rollback` | 检查点回溯：`{message_id}` 之后的消息全部归档，返回回溯后的会话状态 |
| POST | `/api/conversations/{id}/branches` | 对话分支：`{message_id}` 为起点复制上下文到新会话，返回分支详情 |
| GET | `/api/conversations/{id}/branches` | 分支族列表（主会话 + 各分支），供前端切换 |

`/api/chat` 请求体示例：

```json
{ "message": "帮我写个 NDR 的 SQL", "conversation_id": null, "project_id": null }
```

回答以 SSE 事件流返回，事件类型如下：

| 事件 | 说明 |
| --- | --- |
| `meta` | 立即返回：`conversation_id` / `title` / `cached`（是否命中缓存） |
| `delta` | 模型增量文本，前端逐段追加渲染 |
| `done` | 生成结束，回答已落库 |
| `error` | 模型不可用，`message` 为具体原因 |

回答内容为模型原文，前端按纯文本渲染，支持 Markdown 的标题、列表、粗体、行内代码与 ``` 代码块。
回答完全由模型生成，不再套用固定模板。

**检查点回溯**：每条用户消息旁悬停出现「回溯」按钮，点击并确认后，该消息之后的所有消息被标记为 `archived=1`，会话立即恢复到该检查点状态；被归档的消息不做物理删除，仍保留在库中便于审计，后续新消息会从检查点继续追加。读取会话时只返回 `archived = 0` 的消息。

**历史对话**：侧栏下半部分列出全部有消息的会话（标题 + 最后活动时间 + 消息条数，分支会标注「分支」），点击即恢复该会话的完整上下文；新对话发送首条消息后自动出现在列表中，当前会话高亮显示。

**配置实际生效**：配置页的每一项都参与真实的模型请求——`name` 与 `duty` 组成角色设定，`tools` 的三个开关决定告诉模型"已启用 / 未启用哪些能力"，`system_prompt` 追加在系统提示词末尾，`model` / `temperature` / `max_tokens` 直接作为请求参数。任一字段变化都会使回答缓存失效。点击「测试模型」会用**当前表单（无需保存）**发起一次真实调用，展示模型、耗时与实时回答，便于调试提示词效果。

**对话分支**：任意一条消息（提问或回答）悬停时出现「分支」按钮，点击即以该消息为起点创建新会话——新会话会复制起点及之前的有效消息，获得完整上下文，随后两条会话**各自演进、互不影响**。同一主会话可创建多个分支，对话区上方会出现「对话分支」切换条，点击即可在主线与各分支之间来回切换，便于对比同一问题的不同选择产生的结果。数据库层面通过 `conversations.parent_id` 与 `fork_message_id` 记录分叉关系。

**速度优化**：调用 DeepSeek 时使用 `http.client` **直连**，不读取系统代理——实测走系统代理建连耗时 18 秒，直连仅约 0.3 秒。相同提问（模型 / 温度 / 提示词一致）会命中内存缓存，响应在 10 毫秒内。

### 4.3 项目 `server/routers/projects.py`

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/projects` | 侧栏项目列表（含会话数角标、最新会话标题） |
| POST | `/api/projects` | 创建项目（重名返回 409） |
| POST | `/api/projects/apply` | 申请加入已有项目（演示实现，可扩展审批流） |

### 4.4 任务 `server/routers/tasks.py`

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/tasks?status=all&keyword=` | 任务列表 + 统计；`status` 取值 `all/doing/todo/done`，`keyword` 按名称模糊搜索 |
| POST | `/api/tasks` | 新建任务（初始为「待处理」），入参 `name/priority/project` |
| GET | `/api/tasks/{id}` | 任务详情：基础信息 + 全部步骤与执行进度 |
| POST | `/api/tasks/{id}/plan` | 调用模型把任务拆解为 3~5 个步骤（覆盖旧计划） |
| POST | `/api/tasks/{id}/run` | 后台开始 / 继续执行，从第一个未完成步骤继续 |
| POST | `/api/tasks/{id}/stop` | 中止执行，已完成步骤全部保留 |
| POST | `/api/tasks/{id}/rollback` | 步骤回溯：`{step_id}` 之后重置为待执行，之前结果保留 |

统计始终基于全量任务，筛选只影响列表。`paused`（已中止）计入「进行中」统计。任务行「进入对话」通过 `resolve` 关联会话，首次进入自动以任务名发起提问；「新建任务」使用页面弹窗填写名称 / 优先级 / 所属项目。

**长任务检查点（任务详情）**：点击任务行「任务详情」打开右侧抽屉。流程为「生成执行计划 → 开始执行 → （可中止）→ 回溯 → 继续执行」。

- 计划：模型把任务拆解为 3~5 个步骤，写入 `task_steps` 表
- 执行：后台线程逐步调用模型，**每完成一步立即提交结果**，因此任务中止、模型报错或服务重启都不会丢失已完成进度
- 中止：`/stop` 在当前步骤结束后停止，任务标记为 `paused`
- 崩溃恢复：服务启动时自动把遗留的 `running` 步骤复位为 `pending`、任务标记为 `paused`
- 回溯：把目标步骤之后的步骤重置为待执行（清空结果），之前的结果保留；再次执行从该处继续

## 五、数据说明

数据库共 5 张表：`config`（单行配置）、`projects`、`conversations`、`messages`（assistant 消息含结构化 JSON）、`tasks`。

- 所有写操作即时持久化，重启服务数据不丢失。
- **恢复演示初始状态**：停止服务后删除 `data/app.db`，再次启动即重新生成种子数据。
- 上传文件与数据库互不影响，清空数据时可一并删除 `data/uploads/`。

## 六、接入 DeepSeek 大模型

回答由真实大模型生成，密钥统一放在**独立配置文件** `config/llm.env` 中，仅后端读取，不会出现在任何接口响应或前端资源里。

### 6.1 配置文件

先把示例文件复制为正式配置，再填入自己的密钥：

```bash
copy config\llm.env.example config\llm.env    # Windows
# cp config/llm.env.example config/llm.env    # macOS / Linux
```

```ini
DEEPSEEK_API_KEY=sk-xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx   # 密钥
DEEPSEEK_BASE_URL=https://api.deepseek.com             # 接口地址（可换代理）
DEEPSEEK_MODEL=deepseek-chat                           # deepseek-chat / deepseek-reasoner
DEEPSEEK_TIMEOUT=120                                   # 单次请求超时（秒）
LLM_ENABLED=true                                       # false 则模型不可用（会直接提示未配置）
```

修改后重启 `python run.py` 生效。`config/llm.env` 已写入 `.gitignore`，不会被提交。

### 6.2 调用流程

1. 用户发消息 → 前端 `POST /api/chat`，以 SSE 读取响应
2. `server/routers/chat.py` 先落库用户消息并返回 `meta`（会话 id / 标题 / 消息 id）
3. `server/services/agent.py` 用「名称 + 职责 + 已启用工具 + 系统提示词」组成 system 消息，直连 DeepSeek 流式请求
4. 每个增量以 `delta` 事件推给前端边收边渲染，结束后返回 `done`（含助手消息 id）
5. 未配置密钥、网络异常、密钥无效（401）、余额不足（402）、限流（429）时推送 `error`，前端在对话流中显示红色错误块并说明原因

### 6.3 注意事项

- 「配置」页的**温度系数 / 最大输出 Tokens / 系统提示词**会实时作用于模型调用；**模型下拉即真实模型名**（`deepseek-chat` / `deepseek-reasoner`），选择后随请求下发并直接使用，优先级：对话输入区选择 > 配置页默认 > `config/llm.env` 的 `DEEPSEEK_MODEL`。
- 首次启动只写入示例提问，不预置任何回答，回答始终来自模型。
- 密钥曾以明文形式出现在聊天记录中，建议在 DeepSeek 控制台**轮换密钥**后更新此文件。

## 七、自定义与扩展

| 需求 | 修改位置 |
| --- | --- |
| 更换端口 | `run.py` 中 `port=8000` |
| 增删可选模型 | `server/routers/config.py` 顶部 `MODELS` 列表 |
| 修改默认配置 / 种子任务 | `server/database.py` 中 `DEFAULT_CONFIG`、`SEED_TASKS`（需删除 `data/app.db` 后重启生效） |
| 更换大模型 / 密钥 | `config/llm.env`（见第六节） |
| 调整回答风格 | 「配置」页的系统提示词，或 `server/database.py` 中 `DEFAULT_CONFIG` |
| 项目申请审批流 | 在 `server/routers/projects.py` 的 `apply_project` 扩展申请表与审批接口 |

## 八、常见问题

**Q1：启动时报 `address already in use` / 端口被占用？**
8000 端口已有进程。Windows 可用 `netstat -ano | findstr :8000` 找到 PID 后结束该进程，或修改 `run.py` 的端口。

**Q2：页面能打开但接口全部 404？**
说明 8000 端口被其他静态服务（如 `python -m http.server`）占用，浏览器实际连到的是旧服务。结束旧进程后用 `python run.py` 启动，并确认 `http://127.0.0.1:8000/docs` 可打开。

**Q3：修改代码后页面没变化？**
静态资源可能被浏览器缓存，按 `Ctrl + F5` 强制刷新；前端 `index.html` 中 CSS/JS 引用带版本号（如 `?v=5`），大幅修改后可递增版本号。

**Q4： pip 安装依赖失败？**
检查网络或更换镜像源：`pip install -r requirements.txt -i https://pypi.tuna.tsinghua.edu.cn/simple`。

**Q5：如何验证各接口？**
打开 `/docs` 使用 Swagger UI 在线调试；或用命令行：

```bash
curl http://127.0.0.1:8000/api/config
# /api/chat 为流式接口，加 -N 关闭缓冲即可看到逐段输出
curl -N -X POST http://127.0.0.1:8000/api/chat -H "Content-Type: application/json" -d "{\"message\":\"你好\"}"
```
