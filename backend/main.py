"""
MonkTrack Full-Stack API (FastAPI + SQLite WAL + Real Google OAuth 2.0/OIDC with PKCE)
"""

import os
import secrets
import uuid
from datetime import date
from pathlib import Path
from typing import List, Optional

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .analytics import compute_dashboard
from .db import Database, hash_password, verify_password
from .oauth import (
    OAUTH_STATE_COOKIE,
    SESSION_COOKIE,
    build_google_auth_url,
    exchange_google_code,
    generate_pkce_pair,
    is_google_oauth_configured,
    sign_token,
    verify_token,
)

FRONTEND_DIR = Path(__file__).resolve().parent.parent / "frontend"


class LocalAuthRequest(BaseModel):
    email: str
    password: str
    name: str = ""


class ActivityCreateInline(BaseModel):
    name: str
    mode: str = Field(default="TIME", pattern="^(TIME|COUNT)$")
    unit_label: str = "min"
    daily_target: float = Field(gt=0)
    total_target: float = Field(default=0, ge=0)


class GoalWithActivitiesCreate(BaseModel):
    title: str
    why: str = ""
    target_date: str = ""
    color: str = "#A94D28"
    activities: List[ActivityCreateInline] = Field(default_factory=list)


class ActivityCreate(BaseModel):
    goal_id: str
    name: str
    mode: str = Field(default="TIME", pattern="^(TIME|COUNT)$")
    unit_label: str = "min"
    daily_target: float = Field(gt=0)
    total_target: float = Field(default=0, ge=0)


class DailyLogCreate(BaseModel):
    activity_id: str
    log_date: str = ""
    value: float = Field(gt=0)
    note: str = ""


def create_app(db_path: Optional[str] = None) -> FastAPI:
    app = FastAPI(title="MonkTrack — Durable Time, Activity & Goal OS", version="2.0.0")
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    db = Database(db_path or os.environ.get("MONKTRACK_DB_PATH", "monktrack.db"))
    session_secret = os.environ.get("SESSION_SECRET", "monktrack-dev-secret-change-in-prod")
    app.state.db = db
    app.state.session_secret = session_secret

    def _set_session_cookie(resp: Response, user: dict):
        tok = sign_token({"sub": user["id"], "tv": user["token_version"]}, session_secret)
        is_https = os.environ.get("APP_BASE_URL", "").startswith("https://")
        resp.set_cookie(
            key=SESSION_COOKIE,
            value=tok,
            httponly=True,
            secure=is_https,
            samesite="lax",
            max_age=86400 * 7,
            path="/",
        )

    def get_current_user(request: Request) -> dict:
        tok = request.cookies.get(SESSION_COOKIE, "")
        payload = verify_token(tok, session_secret)
        if not payload:
            raise HTTPException(401, "Not authenticated")
        user = db.get_user(payload["sub"])
        if not user or user["token_version"] != payload.get("tv"):
            raise HTTPException(401, "Session revoked or expired")
        return user

    @app.get("/api/health")
    def health():
        return {
            "status": "ok",
            "storage": "postgresql" if db.is_postgres else "sqlite",
            "google_oauth_enabled": is_google_oauth_configured(),
        }

    # --- AUTH: LOCAL + REAL GOOGLE OAUTH 2.0 / OIDC WITH PKCE ---
    @app.post("/api/auth/register")
    def register_local(req: LocalAuthRequest, response: Response):
        email = req.email.strip().lower()
        if "@" not in email or len(req.password) < 6:
            raise HTTPException(400, "Valid email and password (6+ chars) required")
        with db.connect() as conn:
            if conn.execute("SELECT 1 FROM users WHERE email = ?", (email,)).fetchone():
                raise HTTPException(409, "Account already exists; please sign in")
            uid = f"u_{uuid.uuid4().hex[:12]}"
            name = req.name.strip() or email.split("@")[0].capitalize()
            conn.execute(
                "INSERT INTO users (id, email, name, auth_provider, password_hash, token_version, created_at) VALUES (?, ?, ?, 'local', ?, 1, ?)",
                (uid, email, name, hash_password(req.password), db.now_ms()),
            )
        user = db.get_user(uid)
        _set_session_cookie(response, user)
        return {"user": user}

    @app.post("/api/auth/login")
    def login_local(req: LocalAuthRequest, response: Response):
        email = req.email.strip().lower()
        with db.connect() as conn:
            row = conn.execute("SELECT * FROM users WHERE email = ?", (email,)).fetchone()
        if not row or not verify_password(req.password, row["password_hash"]):
            raise HTTPException(401, "Invalid email or password")
        user = db.get_user(row["id"])
        _set_session_cookie(response, user)
        return {"user": user}

    @app.get("/api/auth/google/login")
    def google_oauth_login(request: Request):
        client_id = os.environ.get("GOOGLE_CLIENT_ID", "").strip()
        if not client_id:
            raise HTTPException(503, "Set GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET in .env to enable Google OAuth")
        base_url = os.environ.get("APP_BASE_URL", str(request.base_url).rstrip("/"))
        redirect_uri = f"{base_url}/api/auth/google/callback"
        state = secrets.token_urlsafe(24)
        verifier, challenge = generate_pkce_pair()
        auth_url = build_google_auth_url(client_id, redirect_uri, state, challenge)

        resp = RedirectResponse(url=auth_url, status_code=302)
        state_tok = sign_token({"state": state, "verifier": verifier}, session_secret, ttl_seconds=600)
        resp.set_cookie(
            key=OAUTH_STATE_COOKIE,
            value=state_tok,
            httponly=True,
            secure=base_url.startswith("https://"),
            samesite="lax",
            max_age=600,
            path="/",
        )
        return resp

    @app.get("/api/auth/google/callback")
    async def google_oauth_callback(request: Request, code: str = Query(...), state: str = Query(...)):
        cookie_tok = request.cookies.get(OAUTH_STATE_COOKIE, "")
        saved = verify_token(cookie_tok, session_secret)
        if not saved or not secrets.compare_digest(saved.get("state", ""), state):
            raise HTTPException(400, "Invalid or expired OAuth CSRF state")

        client_id = os.environ.get("GOOGLE_CLIENT_ID", "").strip()
        client_secret = os.environ.get("GOOGLE_CLIENT_SECRET", "").strip()
        base_url = os.environ.get("APP_BASE_URL", str(request.base_url).rstrip("/"))
        redirect_uri = f"{base_url}/api/auth/google/callback"

        profile = await exchange_google_code(code, saved["verifier"], client_id, client_secret, redirect_uri)
        sub = profile["sub"]
        email = profile["email"].lower()
        name = profile.get("name") or email.split("@")[0]
        avatar = profile.get("picture", "")

        with db.connect() as conn:
            row = conn.execute("SELECT * FROM users WHERE google_sub = ? OR email = ?", (sub, email)).fetchone()
            if row:
                uid = row["id"]
                conn.execute(
                    "UPDATE users SET google_sub = ?, name = ?, avatar_url = ?, auth_provider = 'google' WHERE id = ?",
                    (sub, name, avatar, uid),
                )
            else:
                uid = f"u_{uuid.uuid4().hex[:12]}"
                conn.execute(
                    "INSERT INTO users (id, email, name, avatar_url, auth_provider, google_sub, token_version, created_at) VALUES (?, ?, ?, ?, 'google', ?, 1, ?)",
                    (uid, email, name, avatar, sub, db.now_ms()),
                )

        user = db.get_user(uid)
        resp = RedirectResponse(url="/#dashboard", status_code=302)
        resp.delete_cookie(OAUTH_STATE_COOKIE, path="/")
        _set_session_cookie(resp, user)
        return resp

    @app.post("/api/auth/logout")
    def logout(response: Response, user: dict = Depends(get_current_user)):
        # Bump token_version to revoke all active tokens immediately
        with db.connect() as conn:
            conn.execute("UPDATE users SET token_version = token_version + 1 WHERE id = ?", (user["id"],))
        response.delete_cookie(SESSION_COOKIE, path="/")
        return {"status": "logged_out"}

    @app.get("/api/auth/me")
    def me(user: dict = Depends(get_current_user)):
        return {"user": user, "google_oauth_enabled": is_google_oauth_configured()}

    # --- GOALS, ACTIVITIES & DAILY LOGS ---
    @app.get("/api/dashboard")
    def get_dashboard(today: str = Query(default=""), user: dict = Depends(get_current_user)):
        today_str = today.strip() or date.today().isoformat()
        with db.connect() as conn:
            goals = [dict(r) for r in conn.execute("SELECT * FROM goals WHERE user_id = ? ORDER BY created_at ASC", (user["id"],)).fetchall()]
            activities = [dict(r) for r in conn.execute("SELECT * FROM activities WHERE user_id = ? ORDER BY created_at ASC", (user["id"],)).fetchall()]
            logs = [dict(r) for r in conn.execute("SELECT * FROM daily_logs WHERE user_id = ? ORDER BY log_date DESC, created_at DESC", (user["id"],)).fetchall()]
        return compute_dashboard(goals, activities, logs, today_str)

    @app.post("/api/goals")
    def create_goal_with_activities(req: GoalWithActivitiesCreate, user: dict = Depends(get_current_user)):
        title = req.title.strip()
        if not title:
            raise HTTPException(400, "Goal title is required")
        gid = f"g_{uuid.uuid4().hex[:10]}"
        now = db.now_ms()
        with db.connect() as conn:
            conn.execute(
                "INSERT INTO goals (id, user_id, title, why, target_date, color, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (gid, user["id"], title, req.why.strip(), req.target_date.strip(), req.color, now),
            )
            created_acts = []
            for a in req.activities:
                aid = f"a_{uuid.uuid4().hex[:10]}"
                unit = a.unit_label.strip() or ("min" if a.mode == "TIME" else "units")
                conn.execute(
                    "INSERT INTO activities (id, user_id, goal_id, name, mode, unit_label, daily_target, total_target, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (aid, user["id"], gid, a.name.strip(), a.mode, unit, a.daily_target, a.total_target, now),
                )
                created_acts.append(aid)
        return {"id": gid, "activity_ids": created_acts}

    @app.delete("/api/goals/{goal_id}")
    def delete_goal(goal_id: str, user: dict = Depends(get_current_user)):
        with db.connect() as conn:
            cur = conn.execute("DELETE FROM goals WHERE id = ? AND user_id = ?", (goal_id, user["id"]))
            if cur.rowcount == 0:
                raise HTTPException(404, "Goal not found")
        return {"deleted": goal_id}

    @app.post("/api/activities")
    def create_activity(req: ActivityCreate, user: dict = Depends(get_current_user)):
        with db.connect() as conn:
            g = conn.execute("SELECT 1 FROM goals WHERE id = ? AND user_id = ?", (req.goal_id, user["id"])).fetchone()
            if not g:
                raise HTTPException(404, "Goal not found")
            aid = f"a_{uuid.uuid4().hex[:10]}"
            unit = req.unit_label.strip() or ("min" if req.mode == "TIME" else "units")
            conn.execute(
                "INSERT INTO activities (id, user_id, goal_id, name, mode, unit_label, daily_target, total_target, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (aid, user["id"], req.goal_id, req.name.strip(), req.mode, unit, req.daily_target, req.total_target, db.now_ms()),
            )
        return {"id": aid}

    @app.delete("/api/activities/{activity_id}")
    def delete_activity(activity_id: str, user: dict = Depends(get_current_user)):
        with db.connect() as conn:
            cur = conn.execute("DELETE FROM activities WHERE id = ? AND user_id = ?", (activity_id, user["id"]))
            if cur.rowcount == 0:
                raise HTTPException(404, "Activity not found")
        return {"deleted": activity_id}

    @app.post("/api/logs")
    def create_log(req: DailyLogCreate, user: dict = Depends(get_current_user)):
        log_date = req.log_date.strip() or date.today().isoformat()
        with db.connect() as conn:
            act = conn.execute("SELECT id, goal_id FROM activities WHERE id = ? AND user_id = ?", (req.activity_id, user["id"])).fetchone()
            if not act:
                raise HTTPException(404, "Activity not found")
            lid = f"l_{uuid.uuid4().hex[:10]}"
            conn.execute(
                "INSERT INTO daily_logs (id, user_id, goal_id, activity_id, log_date, value, note, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (lid, user["id"], act["goal_id"], act["id"], log_date, req.value, req.note.strip(), db.now_ms()),
            )
        return {"id": lid, "log_date": log_date}

    @app.get("/api/logs")
    def list_logs(limit: int = Query(default=100, le=500), user: dict = Depends(get_current_user)):
        with db.connect() as conn:
            rows = conn.execute(
                """
                SELECT l.*, a.name AS activity_name, a.mode, a.unit_label, g.title AS goal_title, g.color AS goal_color
                FROM daily_logs l
                JOIN activities a ON l.activity_id = a.id
                JOIN goals g ON l.goal_id = g.id
                WHERE l.user_id = ?
                ORDER BY l.log_date DESC, l.created_at DESC
                LIMIT ?
                """,
                (user["id"], limit),
            ).fetchall()
        return {"logs": [dict(r) for r in rows]}

    @app.delete("/api/logs/{log_id}")
    def delete_log(log_id: str, user: dict = Depends(get_current_user)):
        with db.connect() as conn:
            cur = conn.execute("DELETE FROM daily_logs WHERE id = ? AND user_id = ?", (log_id, user["id"]))
            if cur.rowcount == 0:
                raise HTTPException(404, "Log not found")
        return {"deleted": log_id}

    # --- DPDP DATA EXPORT & CASCADE ERASURE ---
    @app.get("/api/privacy/export")
    def export_user_data(user: dict = Depends(get_current_user)):
        with db.connect() as conn:
            goals = [dict(r) for r in conn.execute("SELECT * FROM goals WHERE user_id = ?", (user["id"],)).fetchall()]
            activities = [dict(r) for r in conn.execute("SELECT * FROM activities WHERE user_id = ?", (user["id"],)).fetchall()]
            logs = [dict(r) for r in conn.execute("SELECT * FROM daily_logs WHERE user_id = ?", (user["id"],)).fetchall()]
        return {"user": user, "goals": goals, "activities": activities, "daily_logs": logs}

    @app.delete("/api/privacy/account")
    def erase_account(response: Response, user: dict = Depends(get_current_user)):
        with db.connect() as conn:
            conn.execute("DELETE FROM users WHERE id = ?", (user["id"],))
        response.delete_cookie(SESSION_COOKIE, path="/")
        return {"status": "erased"}

    if FRONTEND_DIR.exists():
        app.mount("/static", StaticFiles(directory=str(FRONTEND_DIR)), name="static")

        @app.get("/")
        def serve_index():
            return FileResponse(str(FRONTEND_DIR / "index.html"))

    return app


app = create_app()
