"""FastAPI application and local development entry point."""

import uvicorn
from fastapi import FastAPI

from app.config import DEFAULT_HOST, DEFAULT_PORT

app = FastAPI(openapi_url=None)


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


def main() -> None:
    uvicorn.run(app, host=DEFAULT_HOST, port=DEFAULT_PORT)


if __name__ == "__main__":
    main()
