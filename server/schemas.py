"""请求参数模型：使用 Pydantic 做入参校验，保证接口边界数据合法。"""
from pydantic import BaseModel, Field


class ConfigIn(BaseModel):
    """智能体配置（保存配置接口入参）。"""
    name: str = Field(min_length=1, max_length=50)          # 智能体名称
    model: str                                               # 默认推理模型
    duty: str = ""                                           # 职责说明
    temperature: float = Field(0.3, ge=0, le=1)              # 温度系数，限制 0~1
    max_tokens: int = Field(4096, gt=0, le=128000)           # 最大输出 Tokens
    system_prompt: str = ""                                  # 系统提示词
    tools: dict[str, bool] = {}                              # 工具开关 {key: 是否启用}


class ChatIn(BaseModel):
    """发送消息入参。conversation_id 为空时自动创建新会话。"""
    message: str = Field(min_length=1)                       # 用户输入内容
    conversation_id: int | None = None                       # 目标会话，可空
    project_id: int | None = None                            # 关联项目，可空
    model: str | None = None                                 # 本次请求使用的模型，可空（取配置）


class ConversationIn(BaseModel):
    """新建会话入参。"""
    title: str = "新对话"
    project_id: int | None = None


class ResolveIn(BaseModel):
    """定位会话入参：按项目或任务找到（或创建）对应会话。"""
    project_id: int | None = None
    task_id: int | None = None


class ProjectIn(BaseModel):
    """创建项目入参。"""
    name: str = Field(min_length=1, max_length=50)


class RollbackIn(BaseModel):
    """检查点回溯入参：回溯到指定消息，其后消息全部归档。"""
    message_id: int = Field(gt=0)


class BranchIn(BaseModel):
    """对话分支入参：以指定消息为起点创建独立分支。"""
    message_id: int = Field(gt=0)                            # 来源会话中的分叉消息 id
    title: str | None = Field(default=None, max_length=50)   # 分支标题，可空（自动命名）


class TaskIn(BaseModel):
    """新建任务入参。"""
    name: str = Field(min_length=1, max_length=100)
    priority: str = "中"                                     # 高 / 中 / 低
    project: str = "默认工作区"


class StepRollbackIn(BaseModel):
    """任务步骤回溯入参：保留该步骤及之前结果，重置其后步骤。"""
    step_id: int = Field(gt=0)
