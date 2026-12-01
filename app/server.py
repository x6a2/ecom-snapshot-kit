"""本地服务入口。

    cd ecom-snapshot-kit
    .venv\\Scripts\\python.exe -m app.server
"""
from __future__ import annotations

import uvicorn

from .api import app
from .config import load_settings


def main() -> None:
    server = load_settings().get("server", {})
    host = server.get("host", "127.0.0.1")
    port = int(server.get("port", 8787))
    print(f"ecom-snapshot-kit 服务: http://{host}:{port}")
    uvicorn.run(app, host=host, port=port, log_level="info")


if __name__ == "__main__":
    main()
