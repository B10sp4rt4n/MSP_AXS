"""ECC audit-only control path. No business route or security guard is changed."""
from starlette.datastructures import Headers
from starlette.responses import JSONResponse
from backend.services.ecc_demand import (DemandHintMiddleware, DemandRunner, IdleWatchdog,
    WAKE_PATH, WakeVerifier, policy, signed_headers)

class ControlMiddleware:
    def __init__(self, app, *, watchdog, secret):
        self.app=app
        self.watchdog=watchdog
        self.verifier=WakeVerifier(secret)

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["path"] != WAKE_PATH or scope["method"] != "POST":
            return await self.app(scope, receive, send)
        headers=Headers(scope=scope)
        critical=("x-axs-ecc-timestamp", "x-axs-ecc-nonce", "x-axs-ecc-signature")
        if any(len(headers.getlist(key)) != 1 for key in critical) or not self.verifier.verify(headers):
            return await JSONResponse({"detail":"Invalid reconciliation capability"},
                status_code=401)(scope,receive,send)
        if headers.get("content-length","0") != "0" or headers.get("transfer-encoding"):
            return await JSONResponse({"detail":"No request body expected"},
                status_code=400)(scope,receive,send)
        # Only the existing, recovery-gated durable audit cycle can run here.
        result=await self.watchdog.notify()
        return await JSONResponse(result.as_dict(),status_code=503 if result.degraded else 200)(scope,receive,send)

def wire_web(app, core_factory, event_factory, *, cycle=None):
    p=policy()
    if not p.active or p.role != "web":
        return False
    if cycle is None:
        from backend.services.event_outbox import enviar_ciclo
        def cycle(obs):
            enviar_ciclo(core_factory,event_factory,observation=obs)
    runner=DemandRunner(cycle)
    watchdog=IdleWatchdog(runner)
    app.state.ecc_watchdog=watchdog
    app.add_middleware(DemandHintMiddleware,notify=watchdog.notify)
    app.add_middleware(ControlMiddleware,watchdog=watchdog,secret=p.secret)
    return True

def wire_gateway(app, *, send_wake=None):
    p=policy()
    if not p.active or p.role != "gateway":
        return False
    async def notify():
        if send_wake is not None:
            await send_wake(p.wake_url,signed_headers(p.secret))
            return
        import httpx
        # Only one attempt; the web watchdog retries from the durable CORE outbox.
        async with httpx.AsyncClient(timeout=httpx.Timeout(12.0,connect=5.0),follow_redirects=False) as client:
            response=await client.post(p.wake_url,headers=signed_headers(p.secret))
            response.raise_for_status()
            if response.json().get("degraded") is True:
                raise RuntimeError("Web reconciliation incomplete")
    app.add_middleware(DemandHintMiddleware,notify=notify)
    return True
