import asyncio
from contextlib import asynccontextmanager, suppress

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.config import get_settings
from app.db import close_db_pool, get_db_session_factory, init_db_pool
from app.discord_alerts import report_unhandled_error
from app.routes.exchanges import router as exchanges_router
from app.routes.invites import router as invites_router
from app.routes.push import router as push_router
from app.web_push import dispatch_exchange_date_reminders


async def _run_date_reminder_loop() -> None:
    while True:
        try:
            await asyncio.to_thread(
                dispatch_exchange_date_reminders,
                get_db_session_factory(),
            )
        except Exception:
            pass
        await asyncio.sleep(900)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db_pool()
    settings = get_settings()
    reminder_task: asyncio.Task[None] | None = None
    if settings.web_push_enabled and settings.database_url.strip():
        reminder_task = asyncio.create_task(_run_date_reminder_loop())
    try:
        yield
    finally:
        if reminder_task is not None:
            reminder_task.cancel()
            with suppress(asyncio.CancelledError):
                await reminder_task
        close_db_pool()


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(
        title="Àjọfún API",
        version="0.1.0",
        description="Blind Anonymous Gifter matching and invite API backed by Neon PostgreSQL.",
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type"],
    )

    @app.exception_handler(Exception)
    async def handle_unhandled_exception(request: Request, exc: Exception) -> JSONResponse:
        webhook_url = get_settings().discord_webhook_url.strip()
        if webhook_url:
            route = request.scope.get("route")
            route_path = getattr(route, "path", None) or "unknown"
            try:
                await asyncio.to_thread(
                    report_unhandled_error,
                    webhook_url,
                    method=request.method,
                    route_path=route_path,
                    exc_name=type(exc).__name__,
                )
            except Exception:
                pass
        return JSONResponse(status_code=500, content={"detail": "Internal server error."})

    @app.get("/api/health", tags=["system"])
    def health() -> dict[str, str]:
        return {"status": "ok"}

    app.include_router(invites_router)
    app.include_router(exchanges_router)
    app.include_router(push_router)
    return app


app = create_app()
