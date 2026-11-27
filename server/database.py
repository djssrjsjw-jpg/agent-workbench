"""数据层：SQLite 连接、建表与种子数据。

使用 Python 标准库 sqlite3，无需安装外部数据库。
数据库文件位于项目根目录 data/app.db，首次启动自动初始化。
"""
import json
import sqlite3
from pathlib import Path

from server.llm_config import AVAILABLE_MODELS

# 数据库文件路径（项目根目录 / data / app.db）
BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
DB_PATH = DATA_DIR / "app.db"

# 建表语句：配置、项目、会话、消息、任务，共 5 张表
SCHEMA = """
CREATE TABLE IF NOT EXISTS config (
    id            INTEGER PRIMARY KEY CHECK (id = 1),  -- 单行配置
    name          TEXT NOT NULL,                        -- 智能体名称
    model         TEXT NOT NULL,                        -- 默认推理模型
    duty          TEXT NOT NULL,                        -- 职责说明
    temperature   REAL NOT NULL,                        -- 温度系数 0~1
    max_tokens    INTEGER NOT NULL,                     -- 最大输出 Tokens
    system_prompt TEXT NOT NULL,                        -- 系统提示词
    tools         TEXT NOT NULL                         -- 工具开关，JSON: {key: bool}
);
CREATE TABLE IF NOT EXISTS projects (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    name       TEXT NOT NULL UNIQUE,                    -- 项目名称
    created_at TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);
CREATE TABLE IF NOT EXISTS conversations (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id      INTEGER REFERENCES projects(id),     -- 所属项目，可空
    title           TEXT NOT NULL DEFAULT '新对话',       -- 会话标题
    parent_id       INTEGER REFERENCES conversations(id),-- 分支来源会话，主会话为空
    fork_message_id INTEGER,                             -- 分支起点消息（来源会话中的消息 id）
    created_at      TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);
CREATE TABLE IF NOT EXISTS messages (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    conversation_id INTEGER NOT NULL REFERENCES conversations(id),
    role            TEXT NOT NULL,                      -- user / assistant
    content         TEXT NOT NULL DEFAULT '',           -- 用户文本或回答文本
    payload         TEXT,                               -- 助手回答 JSON {"content": ...}
    archived        INTEGER NOT NULL DEFAULT 0,         -- 1 = 已回溯归档，不参与展示
    created_at      TEXT NOT NULL DEFAULT (datetime('now', 'localtime'))
);
CREATE TABLE IF NOT EXISTS tasks (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    name            TEXT NOT NULL,                      -- 任务名称
    project         TEXT NOT NULL DEFAULT '默认工作区',  -- 所属项目
    priority        TEXT NOT NULL DEFAULT '中',          -- 高 / 中 / 低
    status          TEXT NOT NULL DEFAULT 'todo',       -- doing / paused / todo / done
    updated_at      TEXT NOT NULL,                      -- 列表展示用时间文本
    conversation_id INTEGER REFERENCES conversations(id),
    total           INTEGER NOT NULL DEFAULT 0,         -- 计划步骤总数
    done_steps      INTEGER NOT NULL DEFAULT 0          -- 已完成步骤数
);
CREATE TABLE IF NOT EXISTS task_steps (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id     INTEGER NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
    seq         INTEGER NOT NULL,                       -- 步骤序号，从 1 开始
    title       TEXT NOT NULL,                          -- 步骤标题
    result      TEXT,                                   -- 该步骤执行结果（完成即落库）
    status      TEXT NOT NULL DEFAULT 'pending',        -- pending / running / done / failed
    started_at  TEXT,
    finished_at TEXT
);
"""

# 默认配置：与前端「配置」页演示数据一致
DEFAULT_CONFIG = {
    "name": "企业运营分析智能体",
    "model": AVAILABLE_MODELS[0],
    "duty": "面向企业内部研发、运营与法务团队的多工具协同智能体。擅长结构化拆解与企业知识库检索，提升横向业务流转效率。",
    "temperature": 0.3,
    "max_tokens": 4096,
    "system_prompt": "你是一名严谨、专业的企业级 SaaS 智能助手。请用简洁清晰的中文直接回答用户的问题，必要时给出依据与可执行步骤。",
    "tools": {"doc_parse": True, "rag": True, "sql_tool": True},
}

# 历史版本默认系统提示词：首次升级时自动替换为上面更自然的表述
LEGACY_SYSTEM_PROMPT = (
    "你是一名严谨的企业级 SaaS 智能助手。回答需遵循结构化输出规范："
    "先给出核心结论，再列出依据与可执行步骤；涉及数据与规范时标注口径来源，避免空泛表述。"
)

# 种子任务：与前端「任务管理」演示表格一致
SEED_TASKS = [
    ("Q4 华东区大客户拜访战报查看", "高", "doing", "10:24"),
    ("多租户权限中心 PRD 验收清单生成", "中", "done", "昨天 18:10"),
    ("年度采购框架议价竞品合规比对", "高", "todo", "昨天 16:40"),
    ("SaaS 净留存率 (NDR) SQL 口径核对", "低", "done", "11-18"),
]


def get_db():
    """获取数据库连接（每请求一个连接，用完关闭）。

    row_factory 设置为 sqlite3.Row，支持按列名访问。
    """
    DATA_DIR.mkdir(exist_ok=True)
    # timeout：写锁被占用时的最长等待秒数（默认仅 5s，大模型响应期间容易超时报 locked）
    conn = sqlite3.connect(DB_PATH, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")  # 启用外键约束
    conn.execute("PRAGMA journal_mode = WAL")  # WAL 模式：读写可并发，避免读被写阻塞
    conn.execute("PRAGMA busy_timeout = 30000")  # 写锁等待 30 秒再报错
    return conn


def init_db():
    """初始化数据库：建表并写入种子数据（仅当表为空时）。"""
    conn = get_db()
    try:
        conn.executescript(SCHEMA)

        # 字段迁移：老库缺少 archived 列时补上（检查点回溯标记）
        columns = [row[1] for row in conn.execute("PRAGMA table_info(messages)").fetchall()]
        if "archived" not in columns:
            conn.execute("ALTER TABLE messages ADD COLUMN archived INTEGER NOT NULL DEFAULT 0")
            conn.commit()

        # 字段迁移：对话分支所需的父会话与分叉点
        conv_columns = [row[1] for row in conn.execute("PRAGMA table_info(conversations)").fetchall()]
        if "parent_id" not in conv_columns:
            conn.execute("ALTER TABLE conversations ADD COLUMN parent_id INTEGER REFERENCES conversations(id)")
        if "fork_message_id" not in conv_columns:
            conn.execute("ALTER TABLE conversations ADD COLUMN fork_message_id INTEGER")

        # 字段迁移：任务步骤进度
        task_columns = [row[1] for row in conn.execute("PRAGMA table_info(tasks)").fetchall()]
        if "total" not in task_columns:
            conn.execute("ALTER TABLE tasks ADD COLUMN total INTEGER NOT NULL DEFAULT 0")
        if "done_steps" not in task_columns:
            conn.execute("ALTER TABLE tasks ADD COLUMN done_steps INTEGER NOT NULL DEFAULT 0")

        # 服务重启后不存在执行线程：把中断的执行标记为已中止，保留已完成步骤
        conn.execute(
            "UPDATE tasks SET status = 'paused' WHERE status = 'doing'"
            " AND id IN (SELECT DISTINCT task_id FROM task_steps WHERE status = 'running')"
        )
        conn.execute("UPDATE task_steps SET status = 'pending' WHERE status = 'running'")
        conn.commit()

        # 配置表：仅插入一次默认配置
        if conn.execute("SELECT COUNT(*) FROM config").fetchone()[0] == 0:
            conn.execute(
                "INSERT INTO config (id, name, model, duty, temperature, max_tokens, system_prompt, tools)"
                " VALUES (1, ?, ?, ?, ?, ?, ?, ?)",
                (*[DEFAULT_CONFIG[k] for k in
                   ("name", "model", "duty", "temperature", "max_tokens", "system_prompt")],
                 json.dumps(DEFAULT_CONFIG["tools"], ensure_ascii=False)),
            )

        # 项目 + 示例会话：与侧栏「Q4 财报分析」一致
        if conn.execute("SELECT COUNT(*) FROM projects").fetchone()[0] == 0:
            cur = conn.execute("INSERT INTO projects (name) VALUES (?)", ("Q4 财报分析",))
            question = "帮我编写查询近 30 天各区域 SaaS 续费率与净留存率（NDR）的 PostgreSQL 语句。"
            cur2 = conn.execute(
                "INSERT INTO conversations (project_id, title) VALUES (?, ?)",
                (cur.lastrowid, question[:22] + "…"),
            )
            conv_id = cur2.lastrowid
            # 仅写入示例提问，不预置任何回答（回答始终来自模型）
            conn.execute(
                "INSERT INTO messages (conversation_id, role, content) VALUES (?, 'user', ?)",
                (conv_id, question),
            )

        # 任务表种子数据
        if conn.execute("SELECT COUNT(*) FROM tasks").fetchone()[0] == 0:
            conn.executemany(
                "INSERT INTO tasks (name, priority, status, updated_at) VALUES (?, ?, ?, ?)",
                SEED_TASKS,
            )

        # 模型名迁移：历史库中不存在于当前模型列表的旧名称统一替换为可用模型
        placeholders = ",".join("?" * len(AVAILABLE_MODELS))
        conn.execute(
            f"UPDATE config SET model = ? WHERE model NOT IN ({placeholders})",
            (AVAILABLE_MODELS[0], *AVAILABLE_MODELS),
        )

        # 提示词迁移：旧的「结构化输出规范」提示词会诱导模型套模板，统一替换
        conn.execute(
            "UPDATE config SET system_prompt = ? WHERE system_prompt = ?",
            (DEFAULT_CONFIG["system_prompt"], LEGACY_SYSTEM_PROMPT),
        )
        conn.commit()
    finally:
        conn.close()


def row_to_dict(row):
    """sqlite3.Row 转普通 dict，便于 JSON 序列化。"""
    return {k: row[k] for k in row.keys()}
