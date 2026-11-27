"""大模型接入配置：从独立文件 config/llm.env 读取密钥与参数。

密钥只存在于后端进程中，不会出现在任何接口响应或前端资源里。
修改 llm.env 后重启服务即可生效。
"""
import os
from pathlib import Path

from dotenv import load_dotenv

# 配置文件路径：项目根目录 / config / llm.env
BASE_DIR = Path(__file__).resolve().parent.parent
LLM_ENV_PATH = BASE_DIR / "config" / "llm.env"

# 加载 .env 文件（文件不存在时静默跳过，此时自动走演示回答）
load_dotenv(LLM_ENV_PATH)


class LLMSettings:
    """DeepSeek 接入参数。"""

    api_key: str = os.getenv("DEEPSEEK_API_KEY", "").strip()
    base_url: str = os.getenv("DEEPSEEK_BASE_URL", "https://api.deepseek.com").rstrip("/")
    model: str = os.getenv("DEEPSEEK_MODEL", "deepseek-chat").strip()
    timeout: int = int(os.getenv("DEEPSEEK_TIMEOUT", "90"))

    @property
    def enabled(self) -> bool:
        """是否启用真实模型：需配置密钥且总开关为 true。"""
        return bool(self.api_key) and os.getenv("LLM_ENABLED", "true").lower() == "true"

    @property
    def masked_key(self) -> str:
        """脱敏后的密钥，仅用于日志排查。"""
        if not self.api_key:
            return "(未配置)"
        return f"{self.api_key[:6]}****{self.api_key[-4:]}"


settings = LLMSettings()

# 可选推理模型（配置页与对话输入区下拉共用）
AVAILABLE_MODELS = ["deepseek-chat", "deepseek-reasoner"]
