from fastapi import FastAPI, Request
from fastapi import Depends, HTTPException
from sqlalchemy.orm import Session
from database import get_db
from models import User, Profile
from schemas import UserCreate, ProfileCreate
from platforms import fetch_codeforces, fetch_leetcode, fetch_codeforces_solved, validate_handle, fetch_atcoder, fetch_codeforces_all, fetch_github
from cache import cached_fetch
from sqlalchemy import func
from schemas import UserCreate, UserOut, UserLogin, TokenOut
from auth import (
    hash_password,
    verify_password,
    create_access_token,
    get_current_user,
    get_authorised_user,
)
from fastapi.middleware.cors import CORSMiddleware

import secrets
from urllib.parse import urlencode
from fastapi.responses import RedirectResponse
from auth import (
    GITHUB_CLIENT_ID,
    GITHUB_CLIENT_SECRET,
    GOOGLE_CLIENT_ID,
    GOOGLE_CLIENT_SECRET,
)
from collections import Counter
from datetime import datetime, timedelta, timezone
from activity import compute_streaks
from topics import merge_topics
from config import FRONTEND_URL, GITHUB_REDIRECT_URI, GOOGLE_REDIRECT_URI, COOKIE_SECURE


app = FastAPI()

app.add_middleware(
    CORSMiddleware,
    allow_origins=[FRONTEND_URL],
    allow_methods=["GET", "POST", "DELETE"],
    allow_headers=["Authorization", "Content-Type"],
)
import httpx


@app.get("/")
def read_root():
    return {"message": "DevPulse is alive"}


@app.post("/signup", response_model=UserOut, status_code=201)
def signup(user: UserCreate, db: Session = Depends(get_db)):

    normalised_email = user.email.strip().lower()

    existing_user = db.query(User.username).filter_by(username=user.username).first()

    if existing_user:
        raise HTTPException(
            status_code=409, detail=f"The user already exists,please sign in"
        )

    existing_email = db.query(User.id).filter_by(email=normalised_email).first()

    if existing_email:
        raise HTTPException(
            status_code=409, detail="The email already exists.Please sign in."
        )

    new_user = User(
        username=user.username,
        hashed_password=hash_password(user.password),
        email=normalised_email,
    )

    db.add(new_user)
    db.commit()
    db.refresh(new_user)

    return new_user


@app.post("/login", response_model=TokenOut)
def login(creds: UserLogin, db: Session = Depends(get_db)):

    normalised_email = creds.email.strip().lower()
    user = db.query(User).filter_by(email=normalised_email).first()

    if (
        not user
        or not user.hashed_password
        or not verify_password(creds.password, user.hashed_password)
    ):
        raise HTTPException(status_code=401, detail="Invalid email or password")

    token = create_access_token(user.id)
    return TokenOut(access_token=token)


@app.get("/me", response_model=UserOut)
def me(current_user: User = Depends(get_current_user)):
    return current_user


@app.get("/users/{user_id}/profiles")
def get_user_profiles(user: User = Depends(get_authorised_user)):

    return user.profiles


@app.post("/users/{user_id}/profiles")
def create_user_profile(
    profile: ProfileCreate,
    user: User = Depends(get_authorised_user),
    db: Session = Depends(get_db),
):

    existing = (
        db.query(Profile)
        .filter(
            Profile.user_id == user.id,
            Profile.platform == profile.platform,
            func.lower(Profile.handle) == profile.handle.lower(),
        )
        .first()
    )

    if existing:

        raise HTTPException(
            status_code=409,
            detail=f"{profile.platform} handle {profile.handle} is already linked to this user",
        )
    error=validate_handle(profile.platform, profile.handle)

    if error=="not_found":

        raise HTTPException(
            status_code=404,
            detail=f"{profile.platform} handle {profile.handle} not found",
        )

    if error is not None:
        raise HTTPException(
            status_code = 503,
            detail= f"Could not verify handle right now ({error}), please try again"
        )

    new_profile = Profile(
        user_id=user.id, platform=profile.platform, handle=profile.handle
    )

    db.add(new_profile)
    db.commit()
    db.refresh(new_profile)

    return new_profile


@app.delete("/users/{user_id}/profiles/{profile_id}", status_code=204)
def delete_user_profile(
    profile_id: int,
    user: User = Depends(get_authorised_user),
    db: Session = Depends(get_db),
):
    profile = db.get(Profile, profile_id)

    if profile is None or profile.user_id != user.id:
        raise HTTPException(status_code=404, detail="Profile not found")

    db.delete(profile)
    db.commit()


@app.delete("/users/{user_id}", status_code=204)
def delete_user(
    user: User = Depends(get_authorised_user),
    confirm: bool = False,
    db: Session = Depends(get_db),
):

    if user.profiles and not confirm:
        raise HTTPException(
            status_code=409,
            detail=f"cannot delete user: {len(user.profiles)} profile(s) still exist. Pass confirm=true to proceed",
        )
    db.delete(user)
    db.commit()


@app.get("/users/{user_id}/stats")
def get_user_stats(user: User = Depends(get_authorised_user), refresh: bool = False):

    results = []

    for p in user.profiles:
        platform = p.platform.lower()
        if platform == "codeforces":
            stats, error = cached_fetch("codeforces", p.handle, fetch_codeforces_all, force=refresh)
        elif platform == "leetcode":
            stats, error = cached_fetch("leetcode", p.handle, fetch_leetcode, force=refresh)

        elif platform == "atcoder":
            stats, error = cached_fetch("atcoder", p.handle, fetch_atcoder, force=refresh)
        elif platform == "github":
            stats, error = cached_fetch("github", p.handle, fetch_github, force=refresh)
        else:
            stats = None
            error = "unsupported_platform"

        results.append({"platform": p.platform, "handle": p.handle, "stats": stats,"error": error})

    cf_ratings = [
        r["stats"]["rating"]
        for r in results
        if r["platform"].lower() == "codeforces"
        and r["stats"]
        and r["stats"]["rating"] is not None
    ]

    lc_solved = [
        r["stats"]["all"]
        for r in results
        if r["platform"].lower() == "leetcode" and r["stats"]
    ]

    at_ratings = [
        r["stats"]["rating"]
        for r in results
        if r["platform"].lower() =="atcoder" and r["stats"] and r["stats"]["rating"] is not None
    ]

    total_solved = sum(
        (r["stats"].get("all") or 0) for r in results if r["stats"]
    )

    cutoff=(datetime.now(timezone.utc).date() - timedelta(days=365)).isoformat()

    total_activity=Counter()

    for r in results:
        stats=r["stats"]

        if stats and stats.get("activity"):
            total_activity.update(stats["activity"])    

    total_activity={day: n for day,n in total_activity.items() if day>=cutoff}

    topic_lists = [
        r["stats"]["topics"]
        for r in results
        if r["stats"] and r["stats"].get("topics")
    ]

    current_streak,max_streak=compute_streaks(total_activity)
    
    summary = {
        "profiles_linked": len(results),
        "profiles_resolved": sum(1 for r in results if r["stats"]),
        "best_codeforces_rating": max(cf_ratings, default=None),
        "leetcode_total_solved": sum(lc_solved),
        "best_atcoder_rating": max(at_ratings, default = None),
        "total_solved": total_solved,
        "activity": total_activity,
        "active_days": len(total_activity),
        "submissions":sum(total_activity.values()),
        "current_streak": current_streak,
        "max_streak": max_streak,
        "topics": merge_topics(topic_lists),
    }

    return {"username": user.username, "summary": summary, "profiles": results}


@app.get("/auth/github/login")
def github_login():

    state = secrets.token_urlsafe(32)
    scope = "read:user user:email"

    params = {
        "client_id": GITHUB_CLIENT_ID,
                "redirect_uri": GITHUB_REDIRECT_URI,
        "scope": scope,
        "state": state,
    }

    url = "https://github.com/login/oauth/authorize?" + urlencode(params)

    response = RedirectResponse(url)

    response.set_cookie(
        key="oauth_state",
        value=state,
        httponly=True,
        secure=COOKIE_SECURE,
        max_age=300,
        samesite="lax",
    )

    return response


@app.get("/auth/github/callback")
def github_callback(
    request: Request, code: str, state: str, db: Session = Depends(get_db)
):

    github_cookie = request.cookies.get("oauth_state")

    
    if not github_cookie or not secrets.compare_digest(github_cookie, state):
        raise HTTPException(status_code=400, detail="Invalid Oauth state")

    token_response = httpx.post(
        "https://github.com/login/oauth/access_token",
        data={
            "client_id": GITHUB_CLIENT_ID,
            "client_secret": GITHUB_CLIENT_SECRET,
            "code": code,
            "redirect_uri": GITHUB_REDIRECT_URI,
        },
        headers={"Accept": "application/json"},
    )

    if token_response.status_code != 200:

        raise HTTPException(
            status_code=400, detail="Failed to fetch access token from Github"
        )

    token_data = token_response.json()
    access_token = token_data.get("access_token")

    if not access_token:
        error_detail = token_data.get(
            "error_description", "Github did not return an access token"
        )

        raise HTTPException(status_code=400, detail=error_detail)

    profile_response = httpx.get(
        "https://api.github.com/user",
        headers={
            "Authorization": f"Bearer {access_token}",
            "Accept": "application/vnd.github+json",
        },
    )

    if profile_response.status_code != 200:
        raise HTTPException(
            status_code=400, detail="Failed to fetch user profile from Github"
        )

    profile_data = profile_response.json()
    github_id = profile_data["id"]
    github_username = profile_data["login"]

    emails_response = httpx.get(
        "https://api.github.com/user/emails",
        headers={
            "Authorization": f"Bearer {access_token}",
            "Accept": "application/vnd.github+json",
        },
    )

    if emails_response.status_code != 200:
        raise HTTPException(
            status_code=400, detail="Failed to fetch emails from Github"
        )

    email_data = emails_response.json()
    primary_email_entry = next(
        (item for item in email_data if item.get("primary") and item.get("verified")),
        None,
    )

    if not primary_email_entry:
        raise HTTPException(
            status_code=400,
            detail="No verified primary email found on GitHub account.",
        )

    email = primary_email_entry["email"].strip().lower()

    user = db.query(User).filter_by(github_id=github_id).first()

    if not user:
        user = db.query(User).filter_by(email=email).first()

        if user:
            user.github_id = github_id
            db.commit()

    if not user:

        base_username = github_username
        username = base_username

        while db.query(User).filter_by(username=username).first():
            username = f"{base_username}_{secrets.token_hex(2)}"

        new_user = User(
            username=username,
            email=email,
            github_id=github_id,
        )

        db.add(new_user)
        db.commit()
        db.refresh(new_user)

        user = new_user

    github_access_token = create_access_token(user.id)

    response = RedirectResponse(
        url=f"{FRONTEND_URL}/auth/callback#token={github_access_token}",
        status_code=307,
    )

    response.delete_cookie("oauth_state")
    return response


@app.get("/auth/google/login")
def google_login():

    state = secrets.token_hex(16)

    params = {
        "client_id": GOOGLE_CLIENT_ID,
        "redirect_uri": GOOGLE_REDIRECT_URI,
        "response_type": "code",
        "scope": "openid email profile",
        "state": state,
    }

    auth_url = f"https://accounts.google.com/o/oauth2/v2/auth?{urlencode(params)}"

    response = RedirectResponse(url=auth_url, status_code=307)

    response.set_cookie(
        key="google_auth_state",
        value=state,
        httponly=True,
        secure=COOKIE_SECURE,
        max_age=300,
        samesite="lax",
    )

    return response


@app.get("/auth/google/callback")
def google_callback(
    request: Request, code: str, state: str, db: Session = Depends(get_db)
):

    google_cookie = request.cookies.get("google_auth_state")

    if not google_cookie or not secrets.compare_digest(google_cookie, state):
        raise HTTPException(status_code=400, detail="Invalid Oauth State")

    data = {
        "code": code,
        "client_id": GOOGLE_CLIENT_ID,
        "client_secret": GOOGLE_CLIENT_SECRET,
                "redirect_uri": GOOGLE_REDIRECT_URI,
        "grant_type": "authorization_code",
    }

    response = httpx.post("https://oauth2.googleapis.com/token", data=data)

    if response.status_code != 200:
        raise HTTPException(status_code=400, detail="Google token exchange failed")
    tokens = response.json()

    access_token = tokens.get("access_token")
    if not access_token:
        raise HTTPException(status_code=400, detail="Google did not return an access token")

    userinfo_response = httpx.get(
        "https://openidconnect.googleapis.com/v1/userinfo",
        headers={"Authorization": f"Bearer {access_token}"},
    )

    if userinfo_response.status_code != 200:
        raise HTTPException(
            status_code=400, detail="Failed to fetch user info from Google"
        )

    user_info = userinfo_response.json()

    sub = user_info.get("sub")
    email = user_info.get("email")
    email_verified = user_info.get("email_verified")

    if not email_verified:
        raise HTTPException(status_code=400, detail="Email not verified by Google")

    email = email.strip().lower()

    user = db.query(User).filter_by(google_id=sub).first()

    if not user:
        user = db.query(User).filter_by(email=email).first()
        if user:
            user.google_id = sub
            db.commit()

    if not user:

        base_username = email.split("@")[0]
        username = base_username
        while db.query(User).filter_by(username=username).first():
            username = f"{base_username}_{secrets.token_hex(2)}"

        new_user = User(
            username=username,
            email=email,
            google_id=sub,
        )

        db.add(new_user)
        db.commit()
        db.refresh(new_user)

        user = new_user

    access_token = create_access_token(user.id)

    response = RedirectResponse(
                url=f"{FRONTEND_URL}/auth/callback#token={access_token}", status_code=307
    )

    response.delete_cookie("google_auth_state")
    return response
