"""Pages the owner has chosen to leave out of crawl checks, such as a forgot-password page.

An entry is a URL path. "/forgot-password" matches that path (with or without a trailing
slash); "/account/*" matches /account and every path under it. Hosts and query
strings are ignored, so the same entry works for www and non-www URLs.
"""
from urllib.parse import urlsplit

MAX_ENTRIES = 50
MAX_ENTRY_LENGTH = 200


def clean_ignore_paths(entries: list[str]) -> list[str]:
    cleaned: list[str] = []
    for raw in entries:
        entry = raw.strip()
        if not entry:
            continue
        if not entry.startswith("/"):
            raise ValueError(f"Ignored page “{entry[:60]}” must be a path starting with /, such as /forgot-password")
        if len(entry) > MAX_ENTRY_LENGTH or any(character.isspace() or ord(character) < 32 for character in entry):
            raise ValueError("Ignored pages must be single paths of at most 200 characters, without spaces")
        if "*" in entry[:-1]:
            raise ValueError("Use * only at the end of an ignored page, as in /account/*")
        if entry not in cleaned:
            cleaned.append(entry)
    if len(cleaned) > MAX_ENTRIES:
        raise ValueError(f"At most {MAX_ENTRIES} pages can be ignored")
    return cleaned


def parse_stored(value: str | None) -> list[str]:
    return [line for line in (value or "").splitlines() if line.strip()]


def to_stored(entries: list[str]) -> str | None:
    return "\n".join(entries) or None


def is_ignored(url: str, entries: list[str]) -> bool:
    path = _normalize(urlsplit(url).path)
    for entry in entries:
        if entry.endswith("*"):
            if path.startswith(entry[:-1]) or path == _normalize(entry[:-1]):
                return True
        elif path == _normalize(entry):
            return True
    return False


def _normalize(path: str) -> str:
    return path.rstrip("/") or "/"
