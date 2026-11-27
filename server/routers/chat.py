"""对话相关接口：新建会话、定位会话、读取消息、发送消息、清空消息。"""
import json

from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse

from server.database import get_db, row_to_dict
from server.routers.config import _read_config
from server.schemas import BranchIn, ChatIn, ConversationIn, ResolveIn, RollbackIn
from server.services import agent

router = APIRouter(prefix="/api", tags=["对话"])


def _messages_of(conn, conv_id):
    """读取某会话的全部有效消息（已回溯归档的不返回）。"""
    rows = conn.execute(
        "SELECT * FROM messages WHERE conversation_id = ? AND archived = 0 ORDER BY id", (conv_id,)
    ).fetchall()
    messages = []
    for row in rows:
        msg = row_to_dict(row)
        # payload 仅 assistant 消息存在，解析为 answer 字段供前端渲染
        msg["answer"] = json.loads(msg["payload"]) if msg["payload"] else None
        del msg["payload"]
        messages.append(msg)
    return messages


def _conversation_detail(conn, conv_id):
    """会话详情 + 消息列表的统一返回结构。"""
    conv = conn.execute("SELECT * FROM conversations WHERE id = ?", (conv_id,)).fetchone()
    if not conv:
        raise HTTPException(404, "会话不存在")
    return {"conversation": row_to_dict(conv), "messages": _messages_of(conn, conv_id)}


@router.get("/conversations")
def list_conversations(limit: int = 50):
    """历史对话列表：只返回有消息的会话，按最新在前，供侧栏展示。"""
    conn = get_db()
    try:
        rows = conn.execute(
            "SELECT c.id, c.title, c.project_id, c.parent_id, c.created_at,"
            "       COUNT(m.id) AS message_count, MAX(m.created_at) AS last_at"
            " FROM conversations c"
            " JOIN messages m ON m.conversation_id = c.id AND m.archived = 0"
            " GROUP BY c.id HAVING message_count > 0"
            " ORDER BY c.id DESC LIMIT ?",
            (max(1, min(limit, 200)),),
        ).fetchall()
        return {"conversations": [row_to_dict(r) for r in rows]}
    finally:
        conn.close()


@router.post("/conversations")
def create_conversation(data: ConversationIn):
    """新建空会话（对应前端「新建对话」按钮）。"""
    conn = get_db()
    try:
        cur = conn.execute(
            "INSERT INTO conversations (project_id, title) VALUES (?, ?)",
            (data.project_id, data.title),
        )
        conn.commit()
        return {"id": cur.lastrowid, "title": data.title}
    finally:
        conn.close()


@router.post("/conversations/resolve")
def resolve_conversation(data: ResolveIn):
    """按项目或任务定位会话：已有关联会话则返回，否则自动创建并关联。

    用于侧栏项目点击、任务列表「进入对话」。
    """
    conn = get_db()
    try:
        conv_id = None
        if data.task_id is not None:
            # 任务维度：优先复用任务已关联的会话
            task = conn.execute("SELECT * FROM tasks WHERE id = ?", (data.task_id,)).fetchone()
            if not task:
                raise HTTPException(404, "任务不存在")
            conv_id = task["conversation_id"]
            if conv_id is None:
                cur = conn.execute("INSERT INTO conversations (title) VALUES (?)", (task["name"],))
                conv_id = cur.lastrowid
                conn.execute("UPDATE tasks SET conversation_id = ? WHERE id = ?", (conv_id, data.task_id))
        elif data.project_id is not None:
            # 项目维度：取该项目最新一条会话，没有则创建
            row = conn.execute(
                "SELECT id FROM conversations WHERE project_id = ? ORDER BY id DESC LIMIT 1",
                (data.project_id,),
            ).fetchone()
            if row:
                conv_id = row["id"]
            else:
                cur = conn.execute(
                    "INSERT INTO conversations (project_id, title) VALUES (?, '新对话')",
                    (data.project_id,),
                )
                conv_id = cur.lastrowid
        else:
            raise HTTPException(400, "project_id 与 task_id 至少提供一个")
        conn.commit()
        return _conversation_detail(conn, conv_id)
    finally:
        conn.close()


@router.get("/conversations/{conv_id}")
def get_conversation(conv_id: int):
    """读取会话详情与全部消息。"""
    conn = get_db()
    try:
        return _conversation_detail(conn, conv_id)
    finally:
        conn.close()


def _sse(payload: dict) -> str:
    """把字典包装成一条 SSE 事件。"""
    return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"


@router.post("/chat")
def chat(data: ChatIn):
    """发送消息（SSE 流式返回）。

    事件顺序：meta（会话信息，立即返回）→ delta（模型增量，逐个推送）→ done。
    相同提问命中缓存时，整段回答会在毫秒级一次性推送。
    """
    # ---------- 准备阶段：毫秒级完成，先让前端拿到会话信息 ----------
    conn = get_db()
    try:
        conv_id = data.conversation_id
        if conv_id is None:
            cur = conn.execute(
                "INSERT INTO conversations (project_id, title) VALUES (?, '新对话')",
                (data.project_id,),
            )
            conv_id = cur.lastrowid
        elif not conn.execute("SELECT 1 FROM conversations WHERE id = ?", (conv_id,)).fetchone():
            raise HTTPException(404, "会话不存在")

        user_msg = conn.execute(
            "INSERT INTO messages (conversation_id, role, content) VALUES (?, 'user', ?)",
            (conv_id, data.message),
        )
        user_msg_id = user_msg.lastrowid

        # 首条消息时更新会话标题（截取前 22 字）
        title = conn.execute("SELECT title FROM conversations WHERE id = ?", (conv_id,)).fetchone()["title"]
        if title == "新对话":
            title = data.message[:22] + ("…" if len(data.message) > 22 else "")
            conn.execute("UPDATE conversations SET title = ? WHERE id = ?", (title, conv_id))

        # 先提交用户消息，模型生成期间不占用写锁
        conn.commit()
        config = _read_config(conn)
    finally:
        conn.close()

    model = agent.resolve_model(config, data.model)
    cached = agent.get_cached(data.message, config, model)

    def event_stream():
        """流式生成器：推送增量，结束后统一落库并写缓存。"""
        yield _sse({
            "type": "meta",
            "conversation_id": conv_id,
            "title": title,
            "cached": bool(cached),
            "user_message_id": user_msg_id,  # 供前端给该条消息挂上检查点
        })

        parts = [cached] if cached else []
        try:
            if cached:
                yield _sse({"type": "delta", "content": cached})
            else:
                for delta in agent.stream_answer(data.message, config, model):
                    parts.append(delta)
                    yield _sse({"type": "delta", "content": delta})
        except RuntimeError as exc:
            # 模型不可用：推送错误事件，前端在对话流中展示原因
            yield _sse({"type": "error", "message": str(exc)})
            return

        content = "".join(parts).strip()
        if not content:
            yield _sse({"type": "error", "message": "模型返回为空，请重试"})
            return

        # 写入助手消息（结束后新开连接，避免长时间持有）
        db = get_db()
        try:
            cur = db.execute(
                "INSERT INTO messages (conversation_id, role, content, payload) VALUES (?, 'assistant', ?, ?)",
                (conv_id, content, json.dumps({"content": content}, ensure_ascii=False)),
            )
            assistant_msg_id = cur.lastrowid
            db.commit()
        finally:
            db.close()

        if not cached:
            agent.put_cache(data.message, config, model, content)
        yield _sse({"type": "done", "assistant_message_id": assistant_msg_id})

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )


@router.post("/conversations/{conv_id}/rollback")
def rollback(conv_id: int, data: RollbackIn):
    """检查点回溯：把指定消息之后的消息归档，并将会话恢复到该点状态。

    归档而非物理删除，历史仍保留在库中便于审计；返回回溯后的会话与消息。
    """
    conn = get_db()
    try:
        if not conn.execute("SELECT 1 FROM conversations WHERE id = ?", (conv_id,)).fetchone():
            raise HTTPException(404, "会话不存在")

        # 检查点必须属于当前会话
        checkpoint = conn.execute(
            "SELECT * FROM messages WHERE id = ? AND conversation_id = ?",
            (data.message_id, conv_id),
        ).fetchone()
        if not checkpoint:
            raise HTTPException(404, "检查点不存在")

        archived = conn.execute(
            "UPDATE messages SET archived = 1 WHERE conversation_id = ? AND id > ? AND archived = 0",
            (conv_id, data.message_id),
        ).rowcount
        conn.commit()

        detail = _conversation_detail(conn, conv_id)
        detail["archived"] = archived
        return detail
    finally:
        conn.close()


@router.post("/conversations/{conv_id}/branches")
def create_branch(conv_id: int, data: BranchIn):
    """以指定消息为起点创建独立分支。

    做法：新建会话并复制「起点及之前」的有效消息，之后两条会话互不影响。
    """
    conn = get_db()
    try:
        source = conn.execute("SELECT * FROM conversations WHERE id = ?", (conv_id,)).fetchone()
        if not source:
            raise HTTPException(404, "会话不存在")
        point = conn.execute(
            "SELECT 1 FROM messages WHERE id = ? AND conversation_id = ?",
            (data.message_id, conv_id),
        ).fetchone()
        if not point:
            raise HTTPException(404, "分支起点不存在")

        # 自动命名：原会话标题 + 分支序号
        branch_count = conn.execute(
            "SELECT COUNT(*) FROM conversations WHERE parent_id = ?", (conv_id,)
        ).fetchone()[0]
        title = (data.title or f"{source['title'][:16]} · 分支{branch_count + 1}")[:50]

        cur = conn.execute(
            "INSERT INTO conversations (project_id, title, parent_id, fork_message_id) VALUES (?, ?, ?, ?)",
            (source["project_id"], title, conv_id, data.message_id),
        )
        new_id = cur.lastrowid

        # 复制起点及之前的消息，使分支拥有完整上下文且与源会话解耦
        rows = conn.execute(
            "SELECT role, content, payload, created_at FROM messages"
            " WHERE conversation_id = ? AND archived = 0 AND id <= ? ORDER BY id",
            (conv_id, data.message_id),
        ).fetchall()
        conn.executemany(
            "INSERT INTO messages (conversation_id, role, content, payload, created_at)"
            " VALUES (?, ?, ?, ?, ?)",
            [(new_id, r["role"], r["content"], r["payload"], r["created_at"]) for r in rows],
        )
        conn.commit()
        return _conversation_detail(conn, new_id)
    finally:
        conn.close()


@router.get("/conversations/{conv_id}/branches")
def list_branches(conv_id: int):
    """返回同一分支族（主会话 + 全部分支），供前端切换。"""
    conn = get_db()
    try:
        conv = conn.execute("SELECT * FROM conversations WHERE id = ?", (conv_id,)).fetchone()
        if not conv:
            raise HTTPException(404, "会话不存在")
        root_id = conv["parent_id"] or conv["id"]
        rows = conn.execute(
            "SELECT id, title, parent_id, created_at FROM conversations"
            " WHERE id = ? OR parent_id = ? ORDER BY id",
            (root_id, root_id),
        ).fetchall()
        return {"root_id": root_id, "current": conv_id, "items": [row_to_dict(r) for r in rows]}
    finally:
        conn.close()


@router.delete("/conversations/{conv_id}/messages")
def clear_messages(conv_id: int):
    """清空指定会话的全部消息（对应前端「清空对话」）。"""
    conn = get_db()
    try:
        conn.execute("DELETE FROM messages WHERE conversation_id = ?", (conv_id,))
        conn.commit()
        return {"ok": True}
    finally:
        conn.close()
