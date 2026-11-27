"""任务相关接口：列表 / 新建 / 详情 / 拆解计划 / 执行 / 中止 / 回溯。

长任务被拆成多个步骤，每完成一步立即写库：
- 任务突然中止（异常、服务重启）时，已完成步骤全部保留；
- 可「回溯」到任意已完成步骤，其后的步骤重置为待执行；
- 再次执行从第一个未完成步骤继续，不重复已完成部分。
"""
import threading
from datetime import datetime

from fastapi import APIRouter, HTTPException

from server.database import get_db, row_to_dict
from server.routers.config import _read_config
from server.schemas import StepRollbackIn, TaskIn
from server.services import agent

router = APIRouter(prefix="/api/tasks", tags=["任务"])

# 进程内运行状态：哪些任务正在执行、哪些被要求中止
_RUNNING: set[int] = set()
_STOP_FLAGS: dict[int, bool] = {}
_LOCK = threading.Lock()


def _now() -> str:
    """统一的更新时间文本。"""
    return datetime.now().strftime("%H:%M")


def _detail(conn, task_id: int) -> dict:
    """任务详情：基础字段 + 全部步骤。"""
    task = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
    if not task:
        raise HTTPException(404, "任务不存在")
    data = row_to_dict(task)
    data["steps"] = [
        row_to_dict(r)
        for r in conn.execute(
            "SELECT * FROM task_steps WHERE task_id = ? ORDER BY seq", (task_id,)
        ).fetchall()
    ]
    return data


def _sync_progress(conn, task_id: int) -> tuple[int, int]:
    """按步骤实际状态回写任务的完成数与总数，返回 (done, total)。"""
    total = conn.execute(
        "SELECT COUNT(*) FROM task_steps WHERE task_id = ?", (task_id,)
    ).fetchone()[0]
    done = conn.execute(
        "SELECT COUNT(*) FROM task_steps WHERE task_id = ? AND status = 'done'", (task_id,)
    ).fetchone()[0]
    conn.execute(
        "UPDATE tasks SET total = ?, done_steps = ?, updated_at = ? WHERE id = ?",
        (total, done, _now(), task_id),
    )
    return done, total


@router.get("")
def list_tasks(status: str = "all", keyword: str = ""):
    """返回任务列表与统计。

    参数：
        status  —— all / doing / todo / done，仅筛选列表，不影响统计
        keyword —— 任务名称模糊搜索（不区分大小写）
    paused（已中止）归入「进行中」统计，便于观察未完成任务。
    """
    conn = get_db()
    try:
        stats = {"all": 0, "doing": 0, "todo": 0, "done": 0}
        for row in conn.execute("SELECT status, COUNT(*) AS n FROM tasks GROUP BY status"):
            bucket = "doing" if row["status"] in ("doing", "paused") else row["status"]
            stats[bucket] = stats.get(bucket, 0) + row["n"]
            stats["all"] += row["n"]

        sql = "SELECT * FROM tasks WHERE 1=1"
        params = []
        if status == "doing":
            sql += " AND status IN ('doing', 'paused')"
        elif status != "all":
            sql += " AND status = ?"
            params.append(status)
        if keyword:
            sql += " AND LOWER(name) LIKE ?"
            params.append(f"%{keyword.lower()}%")
        sql += " ORDER BY id"
        tasks = [row_to_dict(r) for r in conn.execute(sql, params).fetchall()]
        return {"stats": stats, "tasks": tasks}
    finally:
        conn.close()


@router.post("", status_code=201)
def create_task(data: TaskIn):
    """新建任务：初始状态为待处理（todo），更新时间取当前时刻。"""
    conn = get_db()
    try:
        cur = conn.execute(
            "INSERT INTO tasks (name, project, priority, status, updated_at) VALUES (?, ?, ?, 'todo', ?)",
            (data.name, data.project, data.priority, _now()),
        )
        conn.commit()
        row = conn.execute("SELECT * FROM tasks WHERE id = ?", (cur.lastrowid,)).fetchone()
        return row_to_dict(row)
    finally:
        conn.close()


@router.get("/{task_id}")
def get_task(task_id: int):
    """任务详情（含步骤与执行进度），前端轮询此接口刷新。"""
    conn = get_db()
    try:
        return _detail(conn, task_id)
    finally:
        conn.close()


@router.post("/{task_id}/plan")
def plan_task(task_id: int):
    """调用模型把任务拆解为 3~5 个步骤；重新生成会清空旧计划。"""
    if task_id in _RUNNING:
        raise HTTPException(409, "任务正在执行，请先中止")

    conn = get_db()
    try:
        task = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
        if not task:
            raise HTTPException(404, "任务不存在")
        config = _read_config(conn)
    finally:
        conn.close()

    prompt = (
        f"任务名称：{task['name']}\n"
        "请把该任务拆解为 3~5 个可执行步骤，每行一个步骤标题。"
        "只输出步骤标题，不要编号、不要解释、不要多余空行。"
    )
    try:
        text = "".join(agent.stream_answer(prompt, config, agent.resolve_model(config, None)))
    except RuntimeError as exc:
        raise HTTPException(502, str(exc)) from exc

    # 解析步骤：去掉编号前缀，过滤空行，最多 5 条
    steps = []
    for line in text.splitlines():
        title = line.strip().lstrip("-*0123456789.、) ").strip()
        if title:
            steps.append(title)
    steps = steps[:5]
    if not steps:
        raise HTTPException(502, "模型未返回有效步骤，请重试")

    conn = get_db()
    try:
        conn.execute("DELETE FROM task_steps WHERE task_id = ?", (task_id,))
        conn.executemany(
            "INSERT INTO task_steps (task_id, seq, title, status) VALUES (?, ?, ?, 'pending')",
            [(task_id, i + 1, title) for i, title in enumerate(steps)],
        )
        conn.execute(
            "UPDATE tasks SET status = 'todo', total = ?, done_steps = 0, updated_at = ? WHERE id = ?",
            (len(steps), _now(), task_id),
        )
        conn.commit()
        return _detail(conn, task_id)
    finally:
        conn.close()


def _run_worker(task_id: int) -> None:
    """后台执行线程：逐步调用模型，每步完成立即落库，失败/中止时保留已完成进度。"""
    conn = get_db()
    try:
        config = _read_config(conn)
        task = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
        done_rows = conn.execute(
            "SELECT seq, title, result FROM task_steps WHERE task_id = ? AND status = 'done' ORDER BY seq",
            (task_id,),
        ).fetchall()
    finally:
        conn.close()

    context = "\n".join(f"{r['seq']}. {r['title']}：{r['result'] or ''}" for r in done_rows) or "（暂无）"

    while True:
        if _STOP_FLAGS.get(task_id):
            break

        # 取下一个待执行步骤
        conn = get_db()
        try:
            step = conn.execute(
                "SELECT * FROM task_steps WHERE task_id = ? AND status IN ('pending', 'running') ORDER BY seq LIMIT 1",
                (task_id,),
            ).fetchone()
            if not step:
                break
            conn.execute(
                "UPDATE task_steps SET status = 'running', started_at = ? WHERE id = ?",
                (_now(), step["id"]),
            )
            conn.commit()
        finally:
            conn.close()

        prompt = (
            f"任务名称：{task['name']}\n"
            f"已完成步骤与结果：\n{context}\n\n"
            f"当前步骤：{step['title']}\n"
            "请给出该步骤的执行结果，200 字以内，务实具体，不要重复任务描述。"
        )

        try:
            result = "".join(agent.stream_answer(prompt, config, agent.resolve_model(config, None))).strip()
        except RuntimeError as exc:
            # 模型不可用：标记失败，任务转为已中止，已完成进度保留
            conn = get_db()
            try:
                conn.execute(
                    "UPDATE task_steps SET status = 'failed', result = ?, finished_at = ? WHERE id = ?",
                    (f"执行失败：{exc}", _now(), step["id"]),
                )
                conn.execute("UPDATE tasks SET status = 'paused', updated_at = ? WHERE id = ?", (_now(), task_id))
                conn.commit()
            finally:
                conn.close()
            return

        # 该步骤完成：写入结果并回写进度（立即提交，保证中断不丢）
        conn = get_db()
        try:
            conn.execute(
                "UPDATE task_steps SET status = 'done', result = ?, finished_at = ? WHERE id = ?",
                (result, _now(), step["id"]),
            )
            done, total = _sync_progress(conn, task_id)
            status = "done" if total and done == total else "doing"
            conn.execute("UPDATE tasks SET status = ? WHERE id = ?", (status, task_id))
            conn.commit()
        finally:
            conn.close()

        context += f"\n{step['seq']}. {step['title']}：{result}"

    # 循环结束：全部完成则保持 done，否则标记为已中止（可继续/回溯）
    conn = get_db()
    try:
        done, total = _sync_progress(conn, task_id)
        if not (total and done == total):
            conn.execute(
                "UPDATE tasks SET status = 'paused' WHERE id = ? AND status != 'done'", (task_id,)
            )
        conn.commit()
    finally:
        conn.close()

    with _LOCK:
        _RUNNING.discard(task_id)
        _STOP_FLAGS.pop(task_id, None)


@router.post("/{task_id}/run")
def run_task(task_id: int):
    """开始 / 继续执行：后台线程从第一个未完成步骤开始，立即返回。"""
    with _LOCK:
        if task_id in _RUNNING:
            raise HTTPException(409, "任务正在执行中")
        _STOP_FLAGS[task_id] = False
        _RUNNING.add(task_id)

    conn = get_db()
    try:
        task = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
        if not task:
            with _LOCK:
                _RUNNING.discard(task_id)
            raise HTTPException(404, "任务不存在")
        total = conn.execute("SELECT COUNT(*) FROM task_steps WHERE task_id = ?", (task_id,)).fetchone()[0]
        if not total:
            with _LOCK:
                _RUNNING.discard(task_id)
            raise HTTPException(400, "请先生成执行计划")

        # 上次异常退出遗留的 running 状态复位为 pending，避免卡住
        conn.execute(
            "UPDATE task_steps SET status = 'pending' WHERE task_id = ? AND status IN ('running', 'failed')",
            (task_id,),
        )
        conn.execute(
            "UPDATE tasks SET status = 'doing', updated_at = ? WHERE id = ?", (_now(), task_id)
        )
        conn.commit()
    finally:
        conn.close()

    threading.Thread(target=_run_worker, args=(task_id,), daemon=True).start()
    return {"ok": True, "running": True}


@router.post("/{task_id}/stop")
def stop_task(task_id: int):
    """中止执行：当前步骤执行完后停止，已完成步骤全部保留。"""
    with _LOCK:
        running = task_id in _RUNNING
        _STOP_FLAGS[task_id] = True

    if not running:
        # 无执行线程（如服务重启后），直接把状态标记为已中止
        conn = get_db()
        try:
            conn.execute(
                "UPDATE tasks SET status = 'paused', updated_at = ? WHERE id = ? AND status = 'doing'",
                (_now(), task_id),
            )
            conn.execute(
                "UPDATE task_steps SET status = 'pending' WHERE task_id = ? AND status = 'running'",
                (task_id,),
            )
            conn.commit()
        finally:
            conn.close()
    return {"ok": True, "running": running}


@router.post("/{task_id}/rollback")
def rollback_task(task_id: int, data: StepRollbackIn):
    """回溯到指定步骤完成后的状态：保留该步及之前结果，重置其后的步骤。

    回溯后再次执行会从该步骤的下一步继续，已完成进度不会丢失。
    """
    if task_id in _RUNNING:
        raise HTTPException(409, "任务正在执行，请先中止")

    conn = get_db()
    try:
        task = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
        if not task:
            raise HTTPException(404, "任务不存在")
        target = conn.execute(
            "SELECT * FROM task_steps WHERE id = ? AND task_id = ?", (data.step_id, task_id)
        ).fetchone()
        if not target:
            raise HTTPException(404, "步骤不存在")

        # 保留目标步骤，重置其后的步骤与结果
        conn.execute(
            "UPDATE task_steps SET status = 'pending', result = NULL, started_at = NULL, finished_at = NULL"
            " WHERE task_id = ? AND seq > ?",
            (task_id, target["seq"]),
        )
        done, total = _sync_progress(conn, task_id)
        status = "done" if total and done == total else "paused"
        conn.execute(
            "UPDATE tasks SET status = ?, updated_at = ? WHERE id = ?", (status, _now(), task_id)
        )
        conn.commit()
        return _detail(conn, task_id)
    finally:
        conn.close()
