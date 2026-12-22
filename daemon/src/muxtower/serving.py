"""How the app answers over HTTP: across which origins (CORS, and a tailnet's private addresses), errors
as statuses, its routes, and the web app itself."""

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from muxtower.agents.account_login.routes import router as account_login_router
from muxtower.asr.routes import router as asr_router
from muxtower.attachments.models import FILENAME_HEADER
from muxtower.attachments.routes import router as attachments_router
from muxtower.auth.deps import DAEMON_AUTH_HEADER
from muxtower.auth.request_routes import router as pair_requests_router
from muxtower.auth.routes import router as auth_router
from muxtower.chips.routes import router as chips_router
from muxtower.config import Settings
from muxtower.connection.routes import router as connection_router
from muxtower.continuing.routes import router as continue_router
from muxtower.diagnostics.routes import router as diagnostics_router
from muxtower.errors import STATUSES, Conflict, Forbidden, TooManyRequests, Unauthorized
from muxtower.hooks.routes import router as hooks_router
from muxtower.inbox.routes import router as inbox_router
from muxtower.infra.tmux import TmuxError
from muxtower.lan.hosts import LanHostCheck
from muxtower.listen.routes import router as listen_router
from muxtower.mcp.routes import router as mcp_router
from muxtower.nodes.direct import PrivateNetworkAccess
from muxtower.nodes.routes import router as nodes_router
from muxtower.notify.routes import router as push_router
from muxtower.playbook.routes import router as playbook_router
from muxtower.recovery.routes import router as recovery_router
from muxtower.runtimes.routes import router as runtimes_router
from muxtower.search.routes import router as search_router
from muxtower.security.address import UntrustedProxies, client_locator
from muxtower.security.middleware import FailureCounter, mark
from muxtower.security.routes import router as security_router
from muxtower.sessions.file_routes import router as file_router
from muxtower.sessions.media_routes import router as media_router
from muxtower.sessions.routes import router as sessions_router
from muxtower.settings.routes import router as settings_router
from muxtower.shared.routes import router as shared_router
from muxtower.side_chat.routes import router as side_chat_router
from muxtower.slash.routes import router as slash_router
from muxtower.subscriptions.routes import router as plan_usage_router
from muxtower.summaries.routes import router as summaries_router
from muxtower.system.routes import router as system_router
from muxtower.teams.routes import router as teams_router
from muxtower.teamtrust.routes import router as team_trust_router
from muxtower.terminal.stream import router as stream_router
from muxtower.tokens.routes import router as tokens_router
from muxtower.triggers.routes import router as triggers_router
from muxtower.tts.routes import router as tts_router
from muxtower.updates.routes import router as update_router
from muxtower.usage.routes import router as usage_router
from muxtower.web import mount_ui


def serve(app: FastAPI, settings: Settings, allowed_origins: list[str], daemon_name: str) -> None:
    if allowed_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=allowed_origins,
            allow_credentials=False,  # bearer tokens only; the stream cookie is same-origin
            allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
            allow_headers=["Authorization", "Content-Type", FILENAME_HEADER, *settings.cors.extra_headers],
            expose_headers=[*DAEMON_AUTH_HEADER, "Retry-After"],  # a 429's wait, readable from another origin
            max_age=600,
        )
        app.add_middleware(PrivateNetworkAccess)  # outside CORS: it adds to the preflight's answer
    app.add_middleware(LanHostCheck, lan=app.state.lan)  # LAN mode's listeners check Host first
    # Outermost: every 401/403 the daemon answers, after the exception handlers and LAN's check (`security/`).
    incidents = app.state.incidents
    app.add_middleware(
        FailureCounter, tracker=incidents.tracker, locate=client_locator(app.state.client_address), wake=incidents.wake,
        failed=app.state.failed_tokens, look=UntrustedProxies(app.state.client_address).look,
    )  # fmt: skip

    handled: tuple[tuple[type[Exception], int], ...] = (*STATUSES, (TmuxError, 503))
    for error, status in handled:

        def handler(request: Request, exc: Exception, status: int = status) -> JSONResponse:
            if isinstance(exc, Unauthorized | Forbidden) and exc.mark is not None:
                mark(request.scope, exc.mark)  # what the refusal means to the incident count
            headers = DAEMON_AUTH_HEADER if status == 401 else None
            if isinstance(exc, TooManyRequests) and exc.retry_after is not None:
                headers = {"Retry-After": str(exc.retry_after)}
            body = (
                exc.response.model_dump(mode="json", exclude_unset=True)
                if isinstance(exc, Conflict)
                else {"detail": str(exc)}
            )
            return JSONResponse(body, status_code=status, headers=headers)

        app.add_exception_handler(error, handler)

    routers = (system_router, auth_router, pair_requests_router, sessions_router, summaries_router, asr_router,
               mcp_router, stream_router,
               push_router, hooks_router, nodes_router, teams_router, usage_router, recovery_router,
               settings_router, chips_router, diagnostics_router, playbook_router, team_trust_router, search_router,
               listen_router, tts_router, triggers_router, attachments_router, continue_router,
               inbox_router, shared_router, side_chat_router, plan_usage_router, media_router, file_router,
               update_router, account_login_router, slash_router, tokens_router, runtimes_router, security_router,
               connection_router)  # fmt: skip
    for router in routers:
        app.include_router(router)

    if settings.serve_ui:
        mount_ui(app, settings.public_url, daemon_name)
