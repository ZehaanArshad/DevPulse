from collections import Counter

# Codeforces and LeetCode name the same topic differently. Each Codeforces tag
# (lowercase) maps to the shared name, so merged counts add up correctly.
# Example: Codeforces "dp" 18 + LeetCode "Dynamic Programming" 30 -> 48.
ALIASES = {
    "dp": "dynamic programming",
    "sortings": "sorting",
    "strings": "string",
    "dfs and similar": "depth-first search",
    "bitmasks": "bit manipulation",
    "brute force": "enumeration",
    "trees": "tree",
    "graphs": "graph",
    "dsu": "union-find",
    "games": "game theory",
    "matrices": "matrix",
    "shortest paths": "shortest path",
}


def normalize(name: str) -> str:
    # Lowercase first so "Math" and "math" match, then apply the alias if there
    # is one. dict.get(key, default): returns key itself when it has no alias.
    key = name.lower()
    return ALIASES.get(key, key)


def merge_topics(topic_lists: list[list[dict]], limit: int | None = None) -> list[dict]:
    # topic_lists = one list per platform, each item {"name": ..., "count": ...}.

    # Counter = a dict that defaults missing keys to 0, so += just works.
    totals=Counter()

    for topics in topic_lists:
        for t in topics:
            totals[normalize(t["name"])]+=t["count"]

    # most_common(limit): sorted by count, highest first. limit=None -> all topics.
    # .title() turns "dynamic programming" back into "Dynamic Programming" for display.
    return [
        {"name": name.title(), "count": count}
        for name, count in totals.most_common(limit)
    ]
