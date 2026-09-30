"""Rank visible MCP tool descriptions for discovery."""

import re


def tokens(text):
    # Word boundaries prevent follow from matching unfollow. Conservative noun
    # plural normalization makes an artist schema discoverable for artists.
    words = re.findall(r"[^\W_]+", text.casefold(), flags=re.UNICODE)
    stop = {
        "a",
        "an",
        "the",
        "all",
        "on",
        "in",
        "of",
        "to",
        "and",
        "or",
        "that",
        "have",
        "has",
        "with",
        "at",
        "least",
        "please",
    }
    return {
        w[:-1] if len(w) > 3 and w.endswith("s") and not w.endswith("ss") else w
        for w in words
        if w not in stop
    }


def rank_tools(tools, query, strategy):
    if isinstance(strategy, dict):
        bounds = {"name_weight": (1, 8), "description_weight": (0, 4)}
        if set(strategy) != set(bounds) or any(
            type(strategy[key]) is not int or not low <= strategy[key] <= high
            for key, (low, high) in bounds.items()
        ):
            raise ValueError("Invalid catalogue weights")
    elif strategy not in {"exact", "weighted"}:
        raise ValueError("Unknown catalogue ranking strategy")
    wanted = tokens(query)
    ranked = []
    for tool in tools:
        name = tokens(tool["name"])
        description = tokens(tool.get("description", ""))
        overlap = wanted & (name | description)
        if wanted and not overlap:
            continue
        if isinstance(strategy, dict):
            score = strategy["name_weight"] * len(wanted & name) + strategy[
                "description_weight"
            ] * len(wanted & description)
        else:
            score = (
                len(overlap)
                if strategy == "exact"
                else 4 * len(wanted & name) + len(wanted & description)
            )
        ranked.append((-score, tool["name"], tool))
    return [t for _, _, t in sorted(ranked)]
