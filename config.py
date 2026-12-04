import os

from dotenv import load_dotenv

# Reads the .env file (locally) into environment variables. On Render there is
# no .env file: the same variables are set in the dashboard, and load_dotenv()
# simply finds nothing to load. Same code, two environments: that's the point.
load_dotenv()

# --- URLs (env on the host, localhost defaults for local dev) ---
# rstrip("/") so "https://x.com/" and "https://x.com" both work when we build
# URLs like f"{FRONTEND_URL}/auth/callback" (no accidental double slash).
FRONTEND_URL = os.getenv("FRONTEND_URL", "http://localhost:5173").rstrip("/")
BACKEND_URL = os.getenv("BACKEND_URL", "http://localhost:8000").rstrip("/")

# Must be identical in the /login and /callback routes, and registered
# exactly like this in the GitHub / Google OAuth consoles.
GITHUB_REDIRECT_URI = f"{BACKEND_URL}/auth/github/callback"
GOOGLE_REDIRECT_URI = f"{BACKEND_URL}/auth/google/callback"

# Cookies are only marked Secure when the backend is served over https
# (a Secure cookie is never sent over plain http, which would break localhost).
COOKIE_SECURE = BACKEND_URL.startswith("https://")

# Optional personal access token (no scopes needed) for GitHub *stats*.
# Without it GitHub allows only 60 API requests/hour per IP, with it 5000.
GITHUB_TOKEN = os.getenv("GITHUB_TOKEN")

# --- Database (D2) ---
DATABASE_URL = os.getenv("DATABASE_URL", "")

# Hosts hand out postgres:// or postgresql://; SQLAlchemy needs to be told to use psycopg v3
# ("postgresql+psycopg://" = dialect + driver). Without this, SQLAlchemy would
# look for the old psycopg2 driver, which we don't install.
for _prefix in ("postgres://", "postgresql://"):
    if DATABASE_URL.startswith(_prefix):
        DATABASE_URL = "postgresql+psycopg://" + DATABASE_URL[len(_prefix):]
        break
