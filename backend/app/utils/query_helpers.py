"""Shared SQL list-query helpers for the admin list endpoints.

Small, deliberately dependency-free utilities so the paged admin list
endpoints cannot drift apart on escaping/whitelisting rules (SQLAlchemy
binds parameters, but LIKE wildcards inside user input still need
escaping so `50%` does not turn into a full-table pattern scan).
"""


def ilike_pattern(term: str | None) -> str:
    """Escape a user search term into an SQL ILIKE pattern.

    Empty/whitespace-only terms produce "" (callers treat that as "no
    search filter"). ``%`` and ``_`` are escaped and consumed with an
    explicit ESCAPE character, so they match literally.
    """
    term = (term or "").strip()
    if not term:
        return ""
    return "%{}%".format(
        term.replace("\\", "\\\\").replace("%", r"\%").replace("_", r"\_")
    )
