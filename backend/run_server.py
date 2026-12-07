import os

import uvicorn

from app.main import app


if __name__ == "__main__":
    uvicorn.run(
        app,
        host=os.getenv("WMS_HOST", "127.0.0.1"),
        port=int(os.environ["WMS_PORT"]),
        log_level="info",
    )
