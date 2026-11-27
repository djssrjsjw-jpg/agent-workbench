"""服务启动脚本：python run.py 即可启动，默认监听 8000 端口。"""
import asyncio

import uvicorn

from server.database import init_db


async def main():
    """同一应用同时监听 IPv4 与 IPv6 两个地址。

    0.0.0.0 覆盖 IPv4（127.0.0.1），:: 覆盖 IPv6（::1），
    保证浏览器访问 127.0.0.1 / localhost / [::1] 均可连通。
    """
    servers = [
        uvicorn.Server(uvicorn.Config("server.main:app", host=host, port=8000, reload=False))
        for host in ("0.0.0.0", "::")
    ]
    await asyncio.gather(*(server.serve() for server in servers))


if __name__ == "__main__":
    # 先初始化数据库（幂等），避免两个服务实例启动时重复写入种子数据
    init_db()
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass  # Ctrl+C 正常退出
