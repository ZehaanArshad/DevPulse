from datetime import date, datetime, timedelta, timezone

# activity = {"2026-11-20": 3, "2026-11-21": 5, ...}  (ISO day -> submissions)
# Returns (current_streak, longest_streak) in days.
def compute_streaks(activity: dict) -> tuple[int,int]:

    # Turn the ISO strings into date objects and sort them, so we can subtract
    # neighbouring days. Time: O(n log n) for the sort, then O(n).
    days=sorted(date.fromisoformat(d) for d in activity)

    if not days:

        return 0,0

    # Longest streak: walk the sorted days once. If today's day is exactly one
    # after the previous one, the run grows; otherwise a new run starts at 1.
    longest=run=1

    for prev, cur in zip(days, days[1:]):  # zip pairs each day with the next one

        if (cur-prev).days == 1:
            run +=1

        else:
            run=1

        longest=max(longest,run)

    today=datetime.now(timezone.utc).date()

    # Current streak is still "alive" if the last active day was today or
    # yesterday (you may not have solved anything YET today). Older -> 0.
    if days[-1] <today-timedelta(days=1):
        return 0, longest

    # Count backwards from the last day while the days stay consecutive.
    current=1

    n=len(days)

    for i in range(n-1,0,-1):

        if (days[i]-days[i-1]).days==1:
            current+=1

        else:
            break

    return current,longest






