"""Agent 服务：流式调用 DeepSeek，并为相同提问提供毫秒级缓存命中。

- 流式：首个数据块在网络到达后立即推送，不必等整段生成完。
- 缓存：同一提问 + 同一模型/温度/提示词 直接返回缓存，响应在毫秒级。
"""
import hashlib
import http.client
import json
import logging
from urllib.parse import urlparse

from server.llm_config import settings

logger = logging.getLogger("agent")

# 回答缓存：key 为提问参数指纹，最多保留 100 条
_CACHE: dict[str, str] = {}
_CACHE_MAX = 100


def resolve_model(config: dict, model: str | None) -> str:
    """模型优先级：请求指定 > 配置页选择 > llm.env 默认。"""
    return (model or config.get("model") or settings.model).strip()


def _cache_key(text: str, config: dict, model: str) -> str:
    """生成缓存键：提问 + 模型 + 温度 + 最大 Tokens + 最终系统提示词。

    系统提示词由名称/职责/工具开关/自定义提示词共同组成，
    任一配置变化都会导致缓存失效，避免返回旧配置下的回答。
    """
    raw = json.dumps(
        [model, config.get("temperature"), config.get("max_tokens"), build_system_prompt(config), text],
        ensure_ascii=False,
        sort_keys=True,
    )
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def get_cached(text: str, config: dict, model: str) -> str | None:
    """命中缓存则返回完整回答（毫秒级），否则返回 None。"""
    return _CACHE.get(_cache_key(text, config, model))


def put_cache(text: str, config: dict, model: str, answer: str) -> None:
    """写入缓存，超过上限时整体清空（简单 LRU 策略）。"""
    if len(_CACHE) >= _CACHE_MAX:
        _CACHE.clear()
    _CACHE[_cache_key(text, config, model)] = answer


# 工具标识 → 对模型的能力描述（配置页开关实际生效于此）
TOOL_LABELS = {
    "doc_parse": "文档向量化解析（可解析并引用文档内容）",
    "rag": "企业知识库 RAG 检索（可引用企业知识库资料）",
    "sql_tool": "SQL 数据查询工具（可编写并解释 SQL 查询）",
}


def build_system_prompt(config: dict) -> str:
    """把配置页的「名称 / 职责 / 工具开关 / 系统提示词」组装成真实生效的系统提示词。"""
    parts = []
    name = (config.get("name") or "").strip()
    if name:
        parts.append(f"你是「{name}」。")

    duty = (config.get("duty") or "").strip()
    if duty:
        parts.append(f"你的职责：{duty}")

    tools = config.get("tools") or {}
    enabled = [label for key, label in TOOL_LABELS.items() if tools.get(key)]
    disabled = [label for key, label in TOOL_LABELS.items() if not tools.get(key)]
    if enabled:
        parts.append("你已启用以下能力：" + "；".join(enabled) + "。")
    if disabled:
        parts.append("未启用的能力：" + "；".join(disabled) + "，请勿声称使用了这些能力。")

    prompt = (config.get("system_prompt") or "").strip()
    if prompt:
        parts.append(prompt)

    return "\n".join(parts) or "你是一名专业的企业级 SaaS 智能助手，请用简洁中文直接回答。"


def _build_messages(text: str, config: dict) -> list[dict]:
    """构造请求消息：系统提示词（含配置项）+ 用户提问。"""
    return [
        {"role": "system", "content": build_system_prompt(config)},
        {"role": "user", "content": text},
    ]


def _endpoint() -> tuple[str, int, str, bool]:
    """解析 base_url，返回 (host, port, path, 是否 https)。"""
    parsed = urlparse(settings.base_url)
    https = parsed.scheme != "http"
    host = parsed.hostname or "api.deepseek.com"
    port = parsed.port or (443 if https else 80)
    path = f"{parsed.path.rstrip('/')}/chat/completions"
    return host, port, path, https


def stream_answer(text: str, config: dict, model: str):
    """流式生成回答，逐块 yield 文本增量。

    使用 http.client 直连，不读取系统代理设置：
    走系统代理时建连耗时可达十几秒，直连通常只有几十毫秒。
    """
    if not settings.enabled:
        raise RuntimeError("未配置 DeepSeek 密钥，请检查 config/llm.env")

    payload = {
        "model": model,
        "messages": _build_messages(text, config),
        "temperature": float(config.get("temperature", 0.3)),
        "max_tokens": int(config.get("max_tokens", 4096)),
        "stream": True,
    }
    host, port, path, https = _endpoint()
    conn_cls = http.client.HTTPSConnection if https else http.client.HTTPConnection
    conn = conn_cls(host, port, timeout=settings.timeout)

    try:
        conn.request(
            "POST",
            path,
            body=json.dumps(payload).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {settings.api_key}",
                "Accept": "text/event-stream",
            },
        )
        resp = conn.getresponse()
        if resp.status != 200:
            detail = resp.read().decode("utf-8", "ignore")[:200]
            logger.warning("DeepSeek HTTP %s: %s", resp.status, detail)
            raise RuntimeError(f"模型接口返回 {resp.status}，请检查密钥或额度")

        # 按行读取 SSE：形如 data: {...}
        for raw in resp:
            line = raw.decode("utf-8", "ignore").strip()
            if not line.startswith("data:"):
                continue
            data = line[5:].strip()
            if data == "[DONE]":
                break
            try:
                chunk = json.loads(data)
            except json.JSONDecodeError:
                continue
            choices = chunk.get("choices") or []
            if not choices:
                continue
            delta = (choices[0].get("delta") or {}).get("content")
            if delta:
                yield delta
    except RuntimeError:
        raise
    except Exception as exc:
        logger.warning("DeepSeek 调用失败：%s", exc)
        raise RuntimeError(f"模型调用失败：{exc}") from exc
    finally:
        conn.close()
