import httpx,json
from urllib.parse import quote
from typing import Optional
from collections import Counter
from datetime import datetime, timezone, timedelta

from config import GITHUB_TOKEN

# Every fetcher in this file follows ONE contract:
#     returns (stats, error)
#     success      -> ({...}, None)
#     failure      -> (None, "not_found" | "rate_limited" | "unavailable")
# so main.py can treat all platforms the same way, and a failing platform
# shows a reason instead of crashing the whole /stats response.
# Every external call has a timeout, so a slow site can't hang our server.

# ---------------------------------------------------------------------------
# Codeforces (public REST API, JSON; asks for ~1 request per 2 seconds)
# ---------------------------------------------------------------------------

CF_URL = "https://codeforces.com/api/user.info"


def fetch_codeforces(handle: str) -> tuple[Optional[dict], Optional[str]]:
    # Rating and rank. Also used by validate_handle to check the handle exists.
    try:
        # params= builds the query string (?handles=...) with proper escaping.
        resp = httpx.get(CF_URL, params={"handles": handle}, timeout=10)
        data = resp.json()

    # HTTPError: network problem / timeout. ValueError: response wasn't JSON
    # (e.g. Codeforces' HTML error page during maintenance).
    except (httpx.HTTPError, ValueError):
        return None, "unavailable"

    # Codeforces wraps everything as {"status": "OK"|"FAILED", "comment": ...};
    # the comment text tells us WHY it failed.
    if data.get("status") != "OK":
        comment=data.get("comment", "")

        if "not found" in comment:
            return None, "not_found"

        if "limit" in comment.lower():
            return None, "rate_limited"

        return None, "unavailable"

    info = data["result"][0]

    # .get(): unrated users have no "rating" key -> None instead of a KeyError.
    return {
        "rating": info.get("rating"),
        "max_rating": info.get("maxRating"),
        "rank": info.get("rank"),
        "max_rank": info.get("maxRank"),
    }, None


# ---------------------------------------------------------------------------
# LeetCode (GraphQL: one POST, and the query says exactly which fields we want)
# ---------------------------------------------------------------------------

LC_URL = "https://leetcode.com/graphql"
# $username is a GraphQL variable, filled from "variables" in the request
# (safer than pasting the handle into the query string).
# submitStats: solved counts per difficulty. submissionCalendar: per-day counts.
# tagProblemCounts: solved count per topic tag.
LC_QUERY = """query($username: String!) {
    matchedUser(username: $username) {
        submitStats: submitStatsGlobal {
            acSubmissionNum {difficulty count}
        }
        submissionCalendar
        tagProblemCounts {
            fundamental { tagName problemsSolved }
            intermediate { tagName problemsSolved }
            advanced { tagName problemsSolved }
        }
    }
}"""

def fetch_leetcode(handle: str) -> tuple[Optional[dict], Optional[str]]:
    try:
        resp = httpx.post(
            LC_URL,
            json={"query": LC_QUERY, "variables": {"username": handle}},
            # LeetCode tends to reject requests without a browser-like
            # User-Agent and a Referer, so we send both.
            headers={
                "Referer": "https://leetcode.com",
                "User-Agent": "Mozilla/5.0 (compatible; DevPulse/1.0)",
            },
            timeout=10,
        )
    except httpx.HTTPError:
        return None, "unavailable"

    # 429 Too Many Requests = rate limited.
    if resp.status_code == 429:
        return None, "rate_limited"

    try:
        data = resp.json()
    except ValueError:
        return None, "unavailable"

    payload = data.get("data")
    if payload is None:
        return None, "unavailable"

    # GraphQL returns 200 with matchedUser = null for a user that doesn't exist.
    user = payload.get("matchedUser")
    if not user:
        return None, "not_found"

    # Dict comprehension: [{"difficulty": "All", "count": 120}, ...]
    #   -> {"all": 120, "easy": 70, "medium": 40, "hard": 10}
    solved = {
        row["difficulty"].lower(): row["count"]
        for row in user["submitStats"]["acSubmissionNum"]
    }

    # submissionCalendar is a JSON *string* inside the JSON, so it is parsed again.
    # Keys are Unix timestamps (seconds) -> convert each to an ISO day "2026-11-20".
    calendar=json.loads(user.get("submissionCalendar") or "{}")

    activity={}

    for ts,count in calendar.items():
        day=datetime.fromtimestamp(int(ts), tz=timezone.utc).date().isoformat()
        activity[day]=count

    solved["activity"]=activity

    groups=user.get("tagProblemCounts") or {}

    # Flatten the three tag groups into one list (extend = append every item).
    tags=[]

    for level in ("fundamental", "intermediate", "advanced"):

        tags.extend(groups.get(level) or [])

    # Generator expression filtered to solved > 0, then sorted by count,
    # highest first. key=lambda tells sorted() WHAT to compare.
    topics =sorted(
        (
        {"name": t["tagName"], "count": t["problemsSolved"]}
        for t in tags
        if t["problemsSolved"]>0
    ),
    key=lambda t: t["count"],
    reverse=True,
    )[:]

    solved["topics"]=topics

    return solved, None

# ---------------------------------------------------------------------------
# Codeforces solved problems (from the user's full submission history)
# ---------------------------------------------------------------------------

CF_STATUS_URL= "https://codeforces.com/api/user.status"

# Our own difficulty buckets so Codeforces matches LeetCode's easy/medium/hard.
def bucket_from_rating(rating : int) ->str:

    if rating<=1200:
        return "easy"

    elif rating<=1800:
        return "medium"

    return "hard"


# Fallback when a problem has no rating (very new problems): problem letter
# A/B are usually easy, C medium, D and later hard.
def bucket_from_index(index : str) -> str:

    letter=index[0]

    if letter in "AB":
        return "easy"
    elif letter in "C":
        return "medium"

    return "hard"


def fetch_codeforces_solved(handle:str) -> tuple[Optional[dict], Optional[str]]:

    try:
        resp=httpx.get(CF_STATUS_URL, params={"handle":handle }, timeout=10)
        data=resp.json()

    except (httpx.HTTPError, ValueError):

        return None, "unavailable"

    if data.get("status") != "OK":
        comment = data.get("comment", "")
        if "not found" in comment:
            return None, "not_found"
        if "limit" in comment.lower():
            return None, "rate_limited"
        return None, "unavailable"


    # solved: (contestId, index) -> problem rating. A dict KEY is unique, so a
    # problem accepted 3 times is still counted once (de-duplication for free).
    solved= {}
    tags_by_problem={}
    # activity counts EVERY submission per day (accepted or not): it measures
    # effort/consistency for the heatmap, not just successes.
    activity=Counter()

    for sub in data["result"]:
        day=datetime.fromtimestamp(sub["creationTimeSeconds"], tz=timezone.utc).date().isoformat()
        activity[day]+=1

        if sub.get("verdict")!="OK":  # "OK" = Accepted on Codeforces
            continue

        problem=sub["problem"]

        # A problem is identified by contest id + letter, e.g. (1850, "C").
        key= (problem.get("contestId"), problem["index"])

        solved[key]=problem.get("rating")
        tags_by_problem[key]=problem.get("tags",[])

    counts={"easy":0,"medium":0,"hard":0}

    # Topic counts: each solved problem adds 1 to each of its tags.
    topic_counts=Counter()

    for tags in tags_by_problem.values():
        topic_counts.update(tags)

    topics=[
        {"name":name,"count":count}
        for name,count in topic_counts.most_common()
    ]




    # Tuple unpacking in the for-loop: each key is (contest_id, index).
    for (contest_id, index), rating in solved.items():

        if rating is not None:

            counts[bucket_from_rating(rating)]+=1

        else:
            counts[bucket_from_index(index)]+=1

    # **counts unpacks {"easy":.., "medium":.., "hard":..} into this dict, so the
    # keys match LeetCode's and the frontend can add them up directly.
    return {"all": sum(counts.values()), **counts, "topics": topics,"activity":dict(activity)},None

# ---------------------------------------------------------------------------
# Link-time validation: does this handle exist on the platform?
# ---------------------------------------------------------------------------

def validate_handle(platform: str, handle:str) -> Optional[str]:

    """Return None if the handle exists, otherwise a reason string."""

    # Reuse the fetchers: if the fetch succeeds, the handle exists.
    # "_" = we don't need the stats here, only the error.
    if platform=="codeforces":
        _,error = fetch_codeforces(handle)


        return error

    if platform == "leetcode":
        _, error = fetch_leetcode(handle)
        return error

    if platform == "atcoder":
        return atcoder_exists(handle)

    if platform == "github":
        return github_exists(handle)

    return "unsupported_platform"

# ---------------------------------------------------------------------------
# AtCoder (no official API: the profile page, its history JSON, and kenkoooo's
# community API "AtCoder Problems" for solved counts and submissions)
# ---------------------------------------------------------------------------

AT_USER_URL = "https://atcoder.jp/users/"
KENKO_URL = "https://kenkoooo.com/atcoder/atcoder-api/v3/user"
AT_HEADERS = {"User-Agent": "DevPulse/1.0"}


def atcoder_rank(rating: Optional[int]) -> Optional[str]:
    """AtCoder's colour tiers: gray <400, brown <800, ... red 2800+."""
    if rating is None:
        return None

    # Tuple of (upper limit, colour), checked in order: the first limit the
    # rating is below wins.
    tiers = (
        (400, "gray"),
        (800, "brown"),
        (1200, "green"),
        (1600, "cyan"),
        (2000, "blue"),
        (2400, "yellow"),
        (2800, "orange"),
    )
    for limit, colour in tiers:
        if rating < limit:
            return colour

    return "red"


def atcoder_exists(handle: str) -> Optional[str]:
    """None if the user page exists, otherwise a reason string."""
    # We check the PROFILE PAGE, not the history JSON: the history endpoint
    # returns 200 with [] even for users that don't exist, so it can't tell
    # "new user" from "fake user". The profile page gives a real 404.
    try:
        resp = httpx.get(
            # quote(..., safe=""): escape the handle so "/" or "?" can't change the URL.
            AT_USER_URL + quote(handle, safe=""),
            headers=AT_HEADERS,
            timeout=10,
            follow_redirects=True,
        )
    except httpx.HTTPError:
        return "unavailable"

    if resp.status_code == 404:
        return "not_found"
    if resp.status_code == 429:
        return "rate_limited"
    if resp.status_code != 200:
        return "unavailable"

    return None


def fetch_atcoder_extras(handle: str) -> tuple[Optional[int], dict]:
    """Solved count and last-365-days activity from kenkoooo.
    Returns (None, {}) if kenkoooo is down, so rating still works."""
    try:
        resp = httpx.get(
            f"{KENKO_URL}/ac_rank",
            params={"user": handle},
            headers=AT_HEADERS,
            timeout=10,
        )
        solved = resp.json().get("count", 0) if resp.status_code == 200 else 0

        activity = Counter()
        # Start one year ago, as a Unix timestamp (seconds).
        cursor = int((datetime.now(timezone.utc) - timedelta(days=365)).timestamp())

        # Pagination: kenkoooo returns submissions in pages starting at
        # from_second. After each page, move the cursor past the last
        # submission and ask again, until a page comes back empty.
        for _ in range(10):  # hard cap on pages
            resp = httpx.get(
                f"{KENKO_URL}/submissions",
                params={"user": handle, "from_second": cursor},
                headers=AT_HEADERS,
                timeout=15,
            )
            if resp.status_code != 200:
                break

            page = resp.json()
            if not page:
                break

            for sub in page:
                day = (
                    datetime.fromtimestamp(sub["epoch_second"], tz=timezone.utc)
                    .date()
                    .isoformat()
                )
                activity[day] += 1

            cursor = page[-1]["epoch_second"] + 1

    except (httpx.HTTPError, ValueError, KeyError):
        return None, {}

    return solved, dict(activity)


def fetch_atcoder(handle: str) -> tuple[Optional[dict], Optional[str]]:
    try:
        resp = httpx.get(
            f"{AT_USER_URL}{quote(handle, safe='')}/history/json",
            headers=AT_HEADERS,
            timeout=10,
            follow_redirects=True,
        )
        history = resp.json()
    except (httpx.HTTPError, ValueError):
        return None, "unavailable"

    if resp.status_code == 429:
        return None, "rate_limited"
    if resp.status_code != 200 or not isinstance(history, list):
        return None, "unavailable"

    # history = one entry per contest. Only rated contests change the rating.
    # Current rating = the latest NewRating; max = the highest one.
    rated = [c for c in history if c.get("IsRated")]
    ratings = [c["NewRating"] for c in rated]

    rating = ratings[-1] if ratings else None
    max_rating = max(ratings) if ratings else None

    # Optional extras: if kenkoooo is down we still return the rating.
    solved, activity = fetch_atcoder_extras(handle)

    return {
        "rating": rating,
        "max_rating": max_rating,
        "rank": atcoder_rank(rating),
        "max_rank": atcoder_rank(max_rating),
        "contests": len(rated),
        "all": solved,
        "activity": activity,
    }, None


# ---------------------------------------------------------------------------
# GitHub (REST API v3)
# ---------------------------------------------------------------------------

GH_API = "https://api.github.com"


def gh_headers() -> dict:
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "DevPulse/1.0",  # GitHub rejects requests with no User-Agent
    }
    # Optional token: raises the limit from 60 to 5000 requests/hour.
    if GITHUB_TOKEN:
        headers["Authorization"] = f"Bearer {GITHUB_TOKEN}"
    return headers


def gh_error(resp) -> str:
    """Map a failed GitHub response to one of our reason strings."""
    if resp.status_code == 404:
        return "not_found"
    if resp.status_code in (403, 429):  # GitHub uses 403 for rate limits too
        return "rate_limited"
    return "unavailable"


def github_exists(handle: str) -> Optional[str]:
    """None if the GitHub user exists, otherwise a reason string."""
    try:
        resp = httpx.get(
            f"{GH_API}/users/{quote(handle, safe='')}",
            headers=gh_headers(),
            timeout=10,
        )
    except httpx.HTTPError:
        return "unavailable"

    if resp.status_code == 200:
        return None

    return gh_error(resp)


# GraphQL because the REST API has no endpoint for the profile's green graph.
GH_CONTRIBUTIONS_QUERY = """
query($login: String!) {
  user(login: $login) {
    contributionsCollection {
      contributionCalendar {
        weeks { contributionDays { date contributionCount } }
      }
    }
  }
}
"""


def fetch_github_contributions(handle: str) -> tuple[Optional[dict], Optional[str]]:
    """Last year's contribution calendar as {"2026-11-22": 4, ...}. Needs a token."""
    try:
        resp = httpx.post(
            f"{GH_API}/graphql",
            # The handle goes in `variables`, never pasted into the query text.
            json={"query": GH_CONTRIBUTIONS_QUERY, "variables": {"login": handle}},
            headers=gh_headers(),
            timeout=10,
        )
        if resp.status_code != 200:
            return None, gh_error(resp)
        user = resp.json()["data"]["user"]
        weeks = user["contributionsCollection"]["contributionCalendar"]["weeks"]
        # Keep only days with something on them.
        return {
            day["date"]: day["contributionCount"]
            for week in weeks
            for day in week["contributionDays"]
            if day["contributionCount"] > 0
        }, None
    # TypeError: GraphQL reports errors as 200 with "user": null.
    except (httpx.HTTPError, ValueError, KeyError, TypeError):
        return None, "unavailable"


def fetch_github(handle: str) -> tuple[Optional[dict], Optional[str]]:
    safe = quote(handle, safe="")
    headers = gh_headers()

    # 1) the profile itself: required
    try:
        resp = httpx.get(f"{GH_API}/users/{safe}", headers=headers, timeout=10)
        if resp.status_code != 200:
            return None, gh_error(resp)
        user = resp.json()
    except (httpx.HTTPError, ValueError):
        return None, "unavailable"

    # Start with safe defaults; parts 2 and 3 fill them in if they succeed.
    stats = {
        "name": user.get("name"),
        "avatar_url": user.get("avatar_url"),
        "public_repos": user.get("public_repos", 0),
        "followers": user.get("followers", 0),
        "following": user.get("following", 0),
        "stars": 0,
        "forks": 0,
        "languages": [],
        "top_repos": [],
        "events": {},
        "contributions": None,  # None = not available, frontend uses "events"
    }

    # If an optional part fails we still return the profile numbers, but with
    # the reason in `partial`, so cached_fetch will not cache the incomplete result.
    partial = None

    # 2) own (non-fork) repos: stars, forks, languages, top repos
    try:
        resp = httpx.get(
            f"{GH_API}/users/{safe}/repos",
            params={"per_page": 100, "sort": "pushed", "type": "owner"},
            headers=headers,
            timeout=10,
        )
        if resp.status_code == 200:
            # Forks are skipped: their stars belong to the original project.
            repos = [r for r in resp.json() if not r.get("fork")]

            stats["stars"] = sum(r.get("stargazers_count", 0) for r in repos)
            stats["forks"] = sum(r.get("forks_count", 0) for r in repos)

            # Count repos per main language (repos with no language are skipped).
            language_counts = Counter(r["language"] for r in repos if r.get("language"))
            stats["languages"] = [
                {"name": name, "count": count}
                for name, count in language_counts.most_common()
            ]

            # Top 5 repos by stars.
            top = sorted(repos, key=lambda r: r.get("stargazers_count", 0), reverse=True)[:5]
            stats["top_repos"] = [
                {
                    "name": r["name"],
                    "stars": r.get("stargazers_count", 0),
                    "language": r.get("language"),
                    "url": r.get("html_url"),
                    "description": r.get("description"),
                }
                for r in top
            ]
        else:
            partial = gh_error(resp)
    except (httpx.HTTPError, ValueError, KeyError):
        partial = "unavailable"

    # 3) public events: roughly the last 90 days, one count per event per day
    #    (GitHub only keeps ~90 days / 300 events of public activity).
    try:
        events = Counter()
        for page in (1, 2, 3):
            resp = httpx.get(
                f"{GH_API}/users/{safe}/events/public",
                params={"per_page": 100, "page": page},
                headers=headers,
                timeout=10,
            )
            if resp.status_code != 200:
                # `partial or ...` keeps the FIRST reason if one was already set.
                partial = partial or gh_error(resp)
                break

            batch = resp.json()
            if not batch:
                break

            for event in batch:
                events[event["created_at"][:10]] += 1  # "2026-11-22T22:18:46Z" -> day

            if len(batch) < 100:  # a short page means this was the last one
                break

        stats["events"] = dict(events)
    except (httpx.HTTPError, ValueError, KeyError):
        partial = partial or "unavailable"

    # 4) the real contribution calendar: GraphQL rejects anonymous requests
    if GITHUB_TOKEN:
        stats["contributions"], error = fetch_github_contributions(handle)
        partial = partial or error

    return stats, partial

# ---------------------------------------------------------------------------
# Codeforces, both calls combined (this is what /stats uses)
# ---------------------------------------------------------------------------

def fetch_codeforces_all(handle: str) -> tuple[Optional[dict], Optional[str]]:

    stats, error = fetch_codeforces(handle)

    # No rating means the handle is wrong or Codeforces is down: give up.
    if stats is None:
        return None, error

    solved, solved_error = fetch_codeforces_solved(handle)

    # Rating worked but the submissions call failed: return the rating anyway,
    # plus the reason. Because error is not None, cached_fetch won't cache it.
    if solved is None:
        return stats, solved_error  # partial: rating only, not cached

    # {**a, **b} merges two dicts into one: rating info + solved counts.
    return {**stats, **solved}, None
