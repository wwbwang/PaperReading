"""Classify notices and editorial material separately from research papers."""

PR_NOTICE_STATUSES = {
    "corrigendum to ": "Correction Notice",
    "erratum to ": "Correction Notice",
    "removal notice to ": "Removal Notice",
    "removed:": "Publication Removed",
}
PUBLISHER_NOTICE_TYPES = {
    "Correction": "Correction Notice",
    "Guest Editorial": "Guest Editorial",
    "Editor's Note": "Editor's Note",
    "Editorial": "Editorial",
    "Retracted article": "Retracted",
}
PUBLICATION_NOTICE_STATUSES = frozenset((*PR_NOTICE_STATUSES.values(), *PUBLISHER_NOTICE_TYPES.values()))


def publication_notice_status(venue, title):
    """Recognize the notice titles used by each publisher."""
    title = title.strip().casefold()
    if venue == "tcsvt":
        return "Correction Notice" if title.startswith("corrections to ") else ""
    if venue == "tpami":
        return "Editorial" if title.startswith("editorial:") else ""
    if venue != "pr":
        return ""
    return next((status for prefix, status in PR_NOTICE_STATUSES.items() if title.startswith(prefix)), "")
