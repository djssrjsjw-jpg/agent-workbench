"""FastAPI 应用入口：注册 API 路由并托管前端静态文件。

访问 http://127.0.0.1:8000/ 即为前端页面，/api/* 为后端接口，
前后端同源部署，无需跨域配置。接口文档见 /docs（Swagger UI）。
"""
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from server.database import init_db
from server.routers import chat, config, projects, tasks

# 前端资源目录（项目根目录）
BASE_DIR = Path(__file__).resolve().parent.parent

app = FastAPI(title="企业运营分析智能体", version="1.0.0")


@app.on_event("startup")
def startup():
    """服务启动时初始化数据库（建表 + 种子数据）。"""
    init_db()


# ---------- API 路由（先注册，优先于静态文件匹配） ----------
app.include_router(config.router)
app.include_router(chat.router)
app.include_router(projects.router)
app.include_router(tasks.router)

# ---------- 前端静态资源托管 ----------
app.mount("/css", StaticFiles(directory=BASE_DIR / "css"), name="css")
app.mount("/js", StaticFiles(directory=BASE_DIR / "js"), name="js")


@app.get("/", include_in_schema=False)
def index():
    """根路径返回前端入口页面。

    显式禁用缓存：前端改动后刷新即可生效，避免浏览器沿用旧 HTML 与旧 JS。
    """
    return FileResponse(
        BASE_DIR / "index.html",
        headers={"Cache-Control": "no-store, must-revalidate"},
    )
