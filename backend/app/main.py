"""FastAPI application and local development entry point."""

import argparse
import sys
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager

import uvicorn
from fastapi import FastAPI

from app.config import ConfigurationError, Settings, load_settings


def create_app(settings: Settings | None = None) -> FastAPI:
    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        startup_settings = settings if settings is not None else load_settings()
        try:
            startup_settings.data_dir.mkdir(parents=True, exist_ok=True)
        except OSError:
            raise ConfigurationError("Could not create the AURA data directory.") from None
        application.state.settings = startup_settings
        yield

    application = FastAPI(openapi_url=None, lifespan=lifespan)

    @application.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    return application


app = create_app()


def main(argv: Sequence[str] = ()) -> None:
    parser = argparse.ArgumentParser(description="Start the AURA backend.", allow_abbrev=False)
    parser.add_argument(
        "--allow-non-loopback",
        action="store_true",
        help="Permit a configured non-loopback IP address for this run.",
    )
    args = parser.parse_args(argv)
    try:
        settings = load_settings(allow_non_loopback=args.allow_non_loopback)
    except ConfigurationError as error:
        parser.error(str(error))
    uvicorn.run(create_app(settings), host=settings.host, port=settings.port)


if __name__ == "__main__":
    main(sys.argv[1:])
