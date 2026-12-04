import os
from datetime import datetime, timedelta, timezone

import jwt
from dotenv import load_dotenv
from pwdlib import PasswordHash

from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from database import get_db
from models import User

# HTTPBearer reads the "Authorization: Bearer <token>" header for us.
# If the header is missing, FastAPI rejects the request before our code runs.
bearer_scheme = HTTPBearer()

load_dotenv()


# SECRET_KEY signs every JWT. Anyone who knows it can forge tokens, so it lives
# only in .env / the host's env vars, never in git. Production uses its own key.
SECRET_KEY = os.getenv("SECRET_KEY")

GOOGLE_CLIENT_ID = os.getenv("GOOGLE_CLIENT_ID")
GOOGLE_CLIENT_SECRET = os.getenv("GOOGLE_CLIENT_SECRET")

GITHUB_CLIENT_ID = os.getenv("GITHUB_CLIENT_ID")
GITHUB_CLIENT_SECRET = os.getenv("GITHUB_CLIENT_SECRET")

# HS256 = HMAC with SHA-256: one shared secret both signs and verifies.
ALGORITHM = "HS256"
TOKEN_EXPIRE_MINUTES = 60 * 24  # 1 day, so a demo or recording does not log out half way

# PasswordHash.recommended() = Argon2, the current recommended password hash.
# It is slow ON PURPOSE (and uses memory), which makes brute-forcing leaked
# hashes very expensive. It also adds a random salt per password, so two users
# with the same password get different hashes.
password_hash = PasswordHash.recommended()


def hash_password(password: str) -> str:
    # One-way: there is no "decrypt". Hashing != encryption.
    return password_hash.hash(password)


def verify_password(password: str, hashed: str) -> bool:
    # Hashes the attempt with the salt stored inside `hashed` and compares.
    return password_hash.verify(password, hashed)


def create_access_token(user_id: int) -> str:

    # The JWT payload ("claims"). It is only base64-encoded, NOT encrypted:
    # anyone can read it, so never put secrets in it. The signature only
    # guarantees nobody CHANGED it.
    payload = {
        "sub": str(user_id),  # "subject" = who the token is about (must be a string)
        "exp": datetime.now(timezone.utc) + timedelta(minutes=TOKEN_EXPIRE_MINUTES),  # expiry
    }
    return jwt.encode(payload, SECRET_KEY, algorithm=ALGORITHM)


# Dependency #1: "who is calling?" Used by /me and (through #2) every user route.
# Depends(...) means FastAPI runs bearer_scheme and get_db first and passes
# their results in. This is dependency injection.
def get_current_user(
    creds: HTTPAuthorizationCredentials = Depends(bearer_scheme),
    db: Session = Depends(get_db),
) -> User:
    try:
        # decode() checks the signature AND the "exp" claim; an expired or
        # tampered token raises a PyJWTError. algorithms=[...] pins the
        # algorithm so an attacker can't switch it (e.g. to "none").
        payload = jwt.decode(creds.credentials, SECRET_KEY, algorithms=[ALGORITHM])
        user_id = int(payload["sub"])

    except (jwt.PyJWTError, KeyError, ValueError):

        # 401 Unauthorized = "I don't know who you are" (bad/expired token).
        raise HTTPException(
            status_code=401,
            detail="Invalid or expired token",
        )

    # db.get = look up by primary key. The token could belong to a deleted user.
    user = db.get(User, user_id)

    if user is None:
        raise HTTPException(status_code=401, detail="Invalid or expired token")

    return user


# Dependency #2: "is this YOUR data?" Used by every /users/{user_id}/... route.
# FastAPI fills `user_id` from the URL path and `current_user` from dependency #1.
def get_authorised_user(
    user_id: int, current_user: User = Depends(get_current_user)
) -> User:

    # 403 Forbidden = "I know who you are, but this isn't yours".
    # Without this check, user 5 could read user 6's data by changing the URL.
    if current_user.id != user_id:
        raise HTTPException(status_code=403, detail="Not allowed to access this user")

    return current_user
