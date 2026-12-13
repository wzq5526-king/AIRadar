"""FastAPI 应用入口。"""

from __future__ import annotations

import time
from collections import defaultdict, deque
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from airadar.api import (
    admin_tracking_routes,
    auth_routes,
    feed_routes,
    internal_search_routes,
    learning_routes,
    model_config_routes,
    my_artifacts_routes,
    research_routes,
    search_routes,
    security_routes,
    tracking_routes,
)
from airadar.core.config import get_settings
from airadar.core.errors import AiradarError
from airadar.core.logging import configure_logging, get_logger

logger = get_logger("api")


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    configure_logging("INFO")
    logger.info(
        "api.start",
        env=settings.app_env,
        public_base_url=settings.public_base_url,
        llm_configured=bool(settings.llm_base_url and settings.llm_api_key),
    )
    yield
    logger.info("api.stop")


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(
        title="AIRadar API",
        version="0.1.0",
        description="AI 资讯学习与深度研究平台",
        lifespan=lifespan,
    )
    app.state.challenge_rate_buckets = defaultdict(deque)

    @app.middleware("http")
    async def request_context(request: Request, call_next):  # noqa: ANN001, ANN201
        started = time.monotonic()
        response = await call_next(request)
        elapsed = round(time.monotonic() - started, 3)
        response.headers["X-Process-Time"] = str(elapsed)
        logger.info(
            "http.request",
            method=request.method,
            path=request.url.path,
            status=response.status_code,
            elapsed_seconds=elapsed,
        )
        return response

    @app.exception_handler(AiradarError)
    async def airadar_error_handler(_request: Request, exc: AiradarError) -> JSONResponse:
        return exc.to_response()

    @app.exception_handler(RequestValidationError)
    async def validation_error_handler(
        _request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        return JSONResponse(
            status_code=422,
            content={
                "code": "VALIDATION_ERROR",
                "message": "请求参数不合法",
                "detail": exc.errors(),
            },
        )

    @app.get("/api/health", tags=["ops"])
    def health() -> dict:
        settings = get_settings()
        return {
            "status": "ok",
            "app": settings.app_name,
            "env": settings.app_env,
            "time": time.time(),
        }

    @app.get("/api/healthz", tags=["ops"])
    def healthz() -> dict:
        return {"status": "ok"}

    prefix = settings.api_prefix
    app.include_router(auth_routes.router, prefix=prefix)
    app.include_router(security_routes.router, prefix=prefix)
    app.include_router(auth_routes.admin_router, prefix=prefix)
    app.include_router(model_config_routes.router, prefix=prefix)
    app.include_router(admin_tracking_routes.router, prefix=prefix)
    app.include_router(feed_routes.router, prefix=prefix)
    app.include_router(tracking_routes.router, prefix=prefix)
    app.include_router(tracking_routes.discovery_router, prefix=prefix)
    app.include_router(learning_routes.router, prefix=prefix)
    app.include_router(research_routes.router, prefix=prefix)
    app.include_router(search_routes.router, prefix=prefix)
    app.include_router(my_artifacts_routes.router, prefix=prefix)
    # 内部检索端点不带业务前缀：上游深研引擎按固定路径调用。
    app.include_router(internal_search_routes.router)
    return app


app = create_app()
