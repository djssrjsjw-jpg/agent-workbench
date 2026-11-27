"""项目相关接口：项目列表（含会话数与最新会话标题）、创建项目、申请项目。"""
from fastapi import APIRouter, HTTPException

from server.database import get_db
from server.schemas import ProjectIn

router = APIRouter(prefix="/api/projects", tags=["项目"])


@router.get("")
def list_projects():
    """返回侧栏项目列表。

    每个项目附带：count（会话数，用作角标）、last_title（最新会话标题，用作子条目）。
    """
    conn = get_db()
    try:
        rows = conn.execute(
            """
            SELECT p.id, p.name,
                   (SELECT COUNT(*) FROM conversations c WHERE c.project_id = p.id) AS count,
                   (SELECT c.title FROM conversations c
                     WHERE c.project_id = p.id ORDER BY c.id DESC LIMIT 1) AS last_title
            FROM projects p ORDER BY p.id
            """
        ).fetchall()
        return {"projects": [dict(r) for r in rows]}
    finally:
        conn.close()


@router.post("", status_code=201)
def create_project(data: ProjectIn):
    """创建项目；名称重复时返回 409。"""
    conn = get_db()
    try:
        if conn.execute("SELECT 1 FROM projects WHERE name = ?", (data.name,)).fetchone():
            raise HTTPException(409, "项目已存在")
        cur = conn.execute("INSERT INTO projects (name) VALUES (?)", (data.name,))
        conn.commit()
        return {"id": cur.lastrowid, "name": data.name}
    finally:
        conn.close()


@router.post("/apply")
def apply_project(data: ProjectIn):
    """申请加入已有项目（演示实现：校验项目存在后返回成功提示）。

    如需审批流，可在此扩展申请表与审批接口。
    """
    conn = get_db()
    try:
        if not conn.execute("SELECT 1 FROM projects WHERE name = ?", (data.name,)).fetchone():
            raise HTTPException(404, "项目不存在，请使用「创建」")
        return {"ok": True, "message": f"已提交加入「{data.name}」的申请"}
    finally:
        conn.close()
