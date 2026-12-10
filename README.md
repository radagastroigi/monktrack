# MonkTrack — Durable Time, Activity & Goal OS (with Google OAuth 2.0 + PKCE)

## What It Does
- **Guided Goal Setup**: Create a Goal -> attach both **Time** activities (`60m/day` toward `6000m`) and **Counter** activities (`1 app/day` toward `1000 apps`).
- **Real Closeness & ETA**: Calculates exact `% close to goal`, daily averages, and projected completion date based on real logged effort.
- **Durable Storage**: SQLite WAL mode with ACID transactions, foreign-key cascade, JSON export, and DPDP hard-delete erasure.
- **Real Google OAuth 2.0 + OIDC + PKCE (`backend/oauth.py`)**: Uses `state` (CSRF), `S256` PKCE, `HttpOnly; SameSite=Lax` signed session cookies, and DB `token_version` revocation on logout.

## Run Locally (Windows PowerShell)
```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
uvicorn backend.main:app --reload --port 8000
```
Open `http://localhost:8000`.

## Enable Real Google OAuth 2.0 (5 Minutes)
1. Go to Google Cloud Console -> **APIs & Services -> Credentials -> Create Credentials -> OAuth client ID (Web application)**.
2. Add Authorized Redirect URI:
   - Local: `http://localhost:8000/api/auth/google/callback`
   - Live (Render): `https://<your-app>.onrender.com/api/auth/google/callback`
3. Copy `.env.example` to `.env` and set `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, `APP_BASE_URL`, and `SESSION_SECRET`.

## Run E2E Tests
```powershell
python -m unittest tests/test_monktrack_e2e.py -v
```
