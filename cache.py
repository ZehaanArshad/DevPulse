import time
from typing import Callable, Optional

TTL_SECONDS = 300  # 5 minutes

# (platform, handle) -> (time stored, stats dict)
# A plain module-level dict: lives in this server process's memory. Simple and
# fast, but it is lost on restart and not shared between several server
# processes. Scaling up would mean moving this to Redis.
_store: dict[tuple[str, str], tuple[float, dict]] = {}


def cached_fetch(
    platform: str,
    handle: str,
    fetch: Callable[[str], tuple[Optional[dict], Optional[str]]],
    force: bool = False,
) -> tuple[Optional[dict], Optional[str]]:
    """Return (stats, error), reusing a result fetched less than TTL_SECONDS ago.
    Only clean successes are cached, so a failed or partial fetch is retried next time."""
    # .lower(): "Tourist" and "tourist" are the same account on these sites,
    # so they share one cache entry.
    key = (platform, handle.lower())

    # force=True comes from GET /stats?refresh=true: skip the cache, fetch fresh.
    if not force:
        hit = _store.get(key)
        # time.monotonic() only moves forward (unlike time.time(), which jumps if
        # the system clock is changed), so the age calculation is always correct.
        if hit and time.monotonic() - hit[0] < TTL_SECONDS:
            return hit[1], None

    # `fetch` is passed in (fetch_codeforces_all, fetch_leetcode, ...), so this one
    # function caches every platform. Functions are values in Python.
    stats, error = fetch(handle)

    # Errors (rate limit, site down) are temporary: caching them would show
    # "no data" for 5 minutes after the site recovered. So only cache successes.
    if stats is not None and error is None:
        _store[key] = (time.monotonic(), stats)

    return stats, error
