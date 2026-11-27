"""配置相关接口：读取配置、保存配置、恢复默认、模型列表、配置调试。"""
import json
import time

from fastapi import APIRouter, HTTPException

from server.database import DEFAULT_CONFIG, get_db, row_to_dict
from server.llm_config import AVAILABLE_MODELS
from server.schemas import ConfigIn
from server.services import agent

router = APIRouter(prefix="/api", tags=["配置"])

# 可选推理模型列表（来自 llm_config，与真实模型名保持一致）
MODELS = AVAILABLE_MODELS


def _read_config(conn):
    """从数据库读取单行配置，并把 tools 字段从 JSON 文本解析为 dict。"""
    row = conn.execute("SELECT * FROM config WHERE id = 1").fetchone()
    cfg = row_to_dict(row)
    cfg["tools"] = json.loads(cfg["tools"])
    return cfg


@router.get("/config")
def get_config():
    """获取当前智能体配置。"""
    conn = get_db()
    try:
        return _read_config(conn)
    finally:
        conn.close()


@router.put("/config")
def save_config(data: ConfigIn):
    """保存配置（整单更新），返回保存后的最新配置。"""
    conn = get_db()
    try:
        conn.execute(
            "UPDATE config SET name=?, model=?, duty=?, temperature=?, max_tokens=?, system_prompt=?, tools=? WHERE id=1",
            (data.name, data.model, data.duty, data.temperature,
             data.max_tokens, data.system_prompt, json.dumps(data.tools, ensure_ascii=False)),
        )
        conn.commit()
        return _read_config(conn)
    finally:
        conn.close()


@router.post("/config/reset")
def reset_config():
    """恢复默认配置，返回恢复后的配置内容。"""
    conn = get_db()
    try:
        conn.execute(
            "UPDATE config SET name=?, model=?, duty=?, temperature=?, max_tokens=?, system_prompt=?, tools=? WHERE id=1",
            (*[DEFAULT_CONFIG[k] for k in
               ("name", "model", "duty", "temperature", "max_tokens", "system_prompt")],
             json.dumps(DEFAULT_CONFIG["tools"], ensure_ascii=False)),
        )
        conn.commit()
        return _read_config(conn)
    finally:
        conn.close()


@router.get("/models")
def list_models():
    """返回可选推理模型列表。"""
    return {"models": MODELS}


@router.post("/config/test")
def test_config(data: ConfigIn):
    """调试配置：用表单里的参数真实调用一次模型，返回回答与耗时。

    用于验证「模型 / 温度 / 最大 Tokens / 职责 / 工具开关 / 系统提示词」
    是否按预期生效，无需保存即可试跑。
    """
    config = data.model_dump()
    prompt = "请用两句话说明你是谁、当前启用了哪些能力，以及你会如何回答用户问题。"
    started = time.time()
    try:
        reply = "".join(agent.stream_answer(prompt, config, agent.resolve_model(config, None)))
    except RuntimeError as exc:
        raise HTTPException(502, str(exc)) from exc

    return {
        "reply": reply.strip(),
        "ms": int((time.time() - started) * 1000),
        "model": config["model"],
        "temperature": config["temperature"],
        "max_tokens": config["max_tokens"],
        "tools": [k for k, v in (config.get("tools") or {}).items() if v],
    }
