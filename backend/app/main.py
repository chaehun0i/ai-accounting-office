from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from time import monotonic
from uuid import UUID, uuid4

from anyio import to_thread
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.accounting.api.router import router as accounting_router
from app.accounting.control_accounts.api.approval_router import router as control_approval_router
from app.accounting.control_accounts.api.router import router as control_core_router
from app.accounting.dimensions.api.router import router as dimension_router
from app.accounting.journals.api.router import router as journal_router
from app.accounting.ledger.api.router import router as ledger_router
from app.accounting.opening_balances.api.router import router as opening_router
from app.accounting.transactions.api.router import router as transaction_router
from app.agents.api.router import router as agent_router
from app.assets.api.router import router as asset_router
from app.closing.api.router import router as closing_router
from app.companies.api.router import router as companies_router
from app.composition import create_services
from app.core.config import Settings, load_settings
from app.core.database.readiness import DatabaseReadiness, migration_heads
from app.core.errors import internal_error_response, register_error_handlers
from app.core.logging import configure_logging
from app.core.operations import Operations, observe_request
from app.finance.banking.api.router import router as banking_router
from app.finance.invoices.api.router import router as document_router
from app.finance.settlements.api.router import router as finance_router
from app.health import router as health_router
from app.identity.auth.api.router import router as auth_router
from app.identity.invitations.api.router import router as invitations_router
from app.intake.api.router import router as intake_router
from app.inventory.router import router as inventory_router
from app.onboarding.api.router import router as onboarding_router
from app.reporting.cash_flow.api import router as cash_flow_router
from app.reporting.center.api import router as report_center_router
from app.reporting.comparatives.api import router as comparative_statements_router
from app.reporting.disclosures.api import router as disclosure_router
from app.reporting.equity.api import router as equity_router
from app.reporting.financial_metrics.api import router as metric_router
from app.reporting.financial_statements.api.router import router as statement_router
from app.reporting.periods.api import router as report_period_router
from app.reporting.pilot_api import router as pilot_router
from app.reporting.statement_sets.api import router as statement_sets_router
from app.tax.api import router as tax_router


class RequestIdMiddleware:
    def __init__(self, app: ASGIApp, operations: Operations | None = None) -> None:
        self.app = app
        self.operations = operations

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        request_id = str(uuid4())
        scope.setdefault("state", {})["request_id"] = request_id

        correlation_id = request_id
        for key, value in scope.get("headers", ()):
            if key == b"x-correlation-id" and len(value) == 36:
                try:
                    correlation_id = str(UUID(value.decode("ascii")))
                except ValueError:
                    pass
                break
        started = monotonic()
        status = 500
        response_started = False

        async def send_with_id(message: Message) -> None:
            nonlocal response_started, status
            if message["type"] == "http.response.start":
                response_started = True
                status = message["status"]
                message["headers"] = [
                    (key, value)
                    for key, value in message.get("headers", [])
                    if key.lower() not in {b"x-request-id", b"x-correlation-id", b"cache-control"}
                ]
                message["headers"].append((b"x-request-id", request_id.encode()))
                message["headers"].append((b"x-correlation-id", correlation_id.encode()))
                message["headers"].append((b"cache-control", b"no-store"))
            await send(message)

        try:
            await self.app(scope, receive, send_with_id)
        except Exception:
            # ASGI 서버가 민감정보를 포함할 수 있는 예외 원문을 로그에 남기지 않도록 합니다.
            if response_started:
                status = 500
                raise RuntimeError("응답 전송이 중단되었습니다.") from None
            response = internal_error_response(Request(scope))
            await response(scope, receive, send_with_id)
        finally:
            if self.operations is not None:
                route = getattr(scope.get("route"), "path", None) or "<unmatched>"
                await to_thread.run_sync(
                    observe_request,
                    self.operations,
                    route,
                    status,
                    int((monotonic() - started) * 1000),
                    request_id,
                    correlation_id,
                    scope["state"].get("operations_command_failed") is True,
                )


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings if settings is not None else load_settings()
    configure_logging()
    engine, container = create_services(settings)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        try:
            yield
        finally:
            engine.dispose()

    app = FastAPI(title="AI Accounting Office", version="0.1.0", debug=False, lifespan=lifespan)
    app.state.services = container
    app.state.database_readiness = DatabaseReadiness(engine, migration_heads())
    app.state.frontend_origin = str(settings.frontend_origin).rstrip("/")
    app.state.secure_cookies = settings.app_environment in ("staging", "production")
    app.state.refresh_cookie_name = (
        "__Host-aao-refresh" if app.state.secure_cookies else "aao-refresh"
    )
    app.state.refresh_seconds = settings.refresh_token_ttl_seconds
    app.state.environment = settings.app_environment
    operations = Operations(Path(settings.operations_db)) if settings.operations_db else None
    app.add_middleware(RequestIdMiddleware, operations=operations)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[str(settings.frontend_origin).rstrip("/")],
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
        allow_headers=[
            "Authorization",
            "Content-Type",
            "X-CSRF-Protection",
            "X-Company-ID",
            "Idempotency-Key",
            "X-Correlation-ID",
        ],
        expose_headers=["X-Request-ID", "X-Correlation-ID"],
        allow_credentials=True,
    )
    app.include_router(onboarding_router)
    app.include_router(agent_router)
    app.include_router(intake_router)
    app.include_router(accounting_router)
    app.include_router(control_core_router)
    app.include_router(control_approval_router)
    app.include_router(dimension_router)
    app.include_router(transaction_router)
    app.include_router(journal_router)
    app.include_router(opening_router)
    app.include_router(ledger_router)
    app.include_router(finance_router)
    app.include_router(document_router)
    app.include_router(banking_router)
    app.include_router(closing_router)
    app.include_router(statement_router)
    app.include_router(comparative_statements_router)
    app.include_router(report_period_router)
    app.include_router(report_center_router)
    app.include_router(cash_flow_router)
    app.include_router(equity_router)
    app.include_router(statement_sets_router)
    app.include_router(pilot_router)
    app.include_router(disclosure_router)
    app.include_router(metric_router)
    app.include_router(asset_router)
    app.include_router(inventory_router)
    app.include_router(tax_router)
    app.include_router(health_router)
    app.include_router(auth_router)
    app.include_router(companies_router)
    app.include_router(invitations_router)
    register_error_handlers(app)
    return app
