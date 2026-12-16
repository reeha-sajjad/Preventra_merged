import hashlib
import logging
import time
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Request, Response
from fastapi.security import HTTPAuthorizationCredentials
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware

from core.config import settings
from core import activity_log, loader, mongo
from core.model import init_startup_caches
from core.security import current_user
from routers import summary, patients, segments, survival, cost, budget, shap, info, consequence, chatbot, hospital, notifications, followups, emergency, pharmacy, patient_home, insurance, mood


@asynccontextmanager
async def lifespan(app: FastAPI):
    mongo.get_client()
    await mongo.ping()
    print(f"🔌  Connected to MongoDB: {settings.mongodb_db_name}")
    loader.load_binary_artifacts()
    await init_startup_caches()
    await mongo.ensure_indexes()
    yield
    mongo.close_client()


# This service does NOT issue tokens. The Readmissions API is the single issuer
# for both products (its /auth/* endpoints, backed by `shared_identity.users`).
# Here we only VERIFY, in core/security.py, with the same SHARED_SECRET_KEY.
# A second issuer is what produced two accounts systems with differing
# `app_access` rules, so do not re-add one.
app = FastAPI(
    title="GLP-1 Analytics API",
    description="Backend for the GLP-1 Adherence & Cost Intelligence Platform",
    version="1.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["GET", "POST", "DELETE", "OPTIONS"],
    allow_headers=["*"],
)
# The patient list and the analytics answers are large JSON; compressed they are
# about a tenth of the size, which is most of the wait on a slow connection.
app.add_middleware(GZipMiddleware, minimum_size=1000)

_timing = logging.getLogger("timing")
SLOW_SECONDS = 1.0


# The analytics screens (overview, segments, survival, cost, ROI...) answer the
# same thing to the same person for minutes at a time, but each answer costs many
# Atlas round trips. Their answers are kept for ANSWER_SECONDS per sign-in token
# and hospital picker - like Readmissions' 60-second cache (Readmissions/api/main.py,
# CACHE_TTL_SECONDS). The account is still checked on every request, kept or not.
ANSWER_SECONDS = 60
_KEPT_PATHS = ("/api/summary", "/api/segments", "/api/survival", "/api/shap/global",
               "/api/cost-effectiveness", "/api/downstream-cost", "/api/rebound-risk",
               "/api/payer-scenarios", "/api/payer-roi", "/api/model/info")
_ANSWERS: dict = {}


@app.middleware("http")
async def keep_analytics_answers(request: Request, call_next):
    path = request.url.path
    token = request.headers.get("authorization", "")
    if (request.method != "GET" or not token.lower().startswith("bearer ")
            or not (path in _KEPT_PATHS or path.startswith("/api/segments/"))):
        return await call_next(request)
    key = (path, request.url.query, hashlib.sha256(token.encode()).hexdigest(),
           request.headers.get("x-hospital-id", ""), request.headers.get("origin", ""),
           "gzip" in request.headers.get("accept-encoding", ""))
    kept = _ANSWERS.get(key)
    if kept and time.monotonic() - kept[0] < ANSWER_SECONDS:
        try:
            await current_user(HTTPAuthorizationCredentials(scheme="Bearer", credentials=token[7:]))
        except Exception:
            _ANSWERS.pop(key, None)
            return await call_next(request)      # the normal route gives the 401/403
        return Response(content=kept[1], status_code=200, headers={**kept[2], "X-Kept-Answer": "1"})
    response = await call_next(request)
    if response.status_code != 200:
        return response
    body = b"".join([chunk async for chunk in response.body_iterator])
    if len(_ANSWERS) > 2000:
        _ANSWERS.clear()
    headers = {k: v for k, v in response.headers.items() if k.lower() != "content-length"}
    _ANSWERS[key] = (time.monotonic(), body, headers)
    return Response(content=body, status_code=200, headers=headers)


@app.middleware("http")
async def record_activity(request: Request, call_next):
    """Put what staff do in the shared audit trail (core/activity_log.py ROUTES):
    who they are is the account the request was checked against, after it worked."""
    response = await call_next(request)
    user = getattr(request.state, "user", None)          # set by core/security.current_user
    if user:
        await activity_log.from_request(user, request.method, request.url.path, response.status_code,
                                        request.headers.get("x-hospital-id"))
    return response


@app.middleware("http")
async def log_slow_requests(request: Request, call_next):
    """Name every request slower than SLOW_SECONDS in the log ("SLOW GET /api/... 2.4s"),
    so the deployment's logs show which screens are slow and why."""
    started = time.monotonic()
    response = await call_next(request)
    took = time.monotonic() - started
    response.headers["Server-Timing"] = f"app;dur={took * 1000:.0f}"
    if took > SLOW_SECONDS:
        _timing.warning("SLOW %s %s %.1fs", request.method, request.url.path, took)
    return response

# Every /api route needs an active, signed-in user - read from the database per
# request (core/security.py). Attached here, once, rather than per route, so a
# route added later cannot forget it. /health stays open for the platform.
_signed_in = [Depends(current_user)]

app.include_router(summary.router,  prefix="/api", dependencies=_signed_in)
app.include_router(patients.router, prefix="/api", dependencies=_signed_in)
app.include_router(segments.router, prefix="/api", dependencies=_signed_in)
app.include_router(survival.router, prefix="/api", dependencies=_signed_in)
app.include_router(cost.router,     prefix="/api", dependencies=_signed_in)
app.include_router(budget.router,   prefix="/api", dependencies=_signed_in)
app.include_router(shap.router,     prefix="/api", dependencies=_signed_in)
app.include_router(info.router,     prefix="/api", dependencies=_signed_in)
app.include_router(consequence.router, prefix="/api", dependencies=_signed_in)
app.include_router(chatbot.router, prefix="/api", dependencies=_signed_in)
app.include_router(hospital.router, prefix="/api", dependencies=_signed_in)
app.include_router(notifications.router, prefix="/api", dependencies=_signed_in)
app.include_router(followups.router, prefix="/api", dependencies=_signed_in)
app.include_router(emergency.router, prefix="/api", dependencies=_signed_in)
app.include_router(pharmacy.router, prefix="/api", dependencies=_signed_in)
app.include_router(patient_home.router, prefix="/api", dependencies=_signed_in)
app.include_router(insurance.router, prefix="/api", dependencies=_signed_in)
app.include_router(mood.router, prefix="/api", dependencies=_signed_in)

@app.get("/health")
def health():
    return {"status": "ok", "version": "1.0.0"}