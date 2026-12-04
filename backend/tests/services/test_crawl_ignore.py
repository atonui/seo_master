import pytest

from app.services.crawl_ignore import clean_ignore_paths, is_ignored, parse_stored, to_stored


def test_exact_path_matches_regardless_of_host_slash_and_query():
    entries = ["/forgot-password"]
    assert is_ignored("https://www.sparestracker.com/forgot-password", entries)
    assert is_ignored("https://sparestracker.com/forgot-password/", entries)
    assert is_ignored("https://sparestracker.com/forgot-password?next=/app", entries)
    assert not is_ignored("https://sparestracker.com/forgot-password-help", entries)
    assert not is_ignored("https://sparestracker.com/", entries)


def test_trailing_star_matches_the_section_and_everything_under_it():
    entries = ["/account/*"]
    assert is_ignored("https://sparestracker.com/account", entries)
    assert is_ignored("https://sparestracker.com/account/settings/billing", entries)
    assert not is_ignored("https://sparestracker.com/accounting", entries)


def test_root_entry_only_matches_the_home_page():
    assert is_ignored("https://sparestracker.com/", ["/"])
    assert not is_ignored("https://sparestracker.com/guides", ["/"])


def test_cleaning_trims_drops_blanks_and_duplicates():
    assert clean_ignore_paths([" /a ", "", "/a", "/b/*"]) == ["/a", "/b/*"]


@pytest.mark.parametrize("entry", ["forgot-password", "https://sparestracker.com/x", "/a b", "/a/*/b", "/" + "x" * 200])
def test_invalid_entries_are_rejected(entry):
    with pytest.raises(ValueError):
        clean_ignore_paths([entry])


def test_too_many_entries_are_rejected():
    with pytest.raises(ValueError, match="At most 50"):
        clean_ignore_paths([f"/p{i}" for i in range(51)])


def test_storage_round_trip():
    assert parse_stored(to_stored(["/a", "/b/*"])) == ["/a", "/b/*"]
    assert to_stored([]) is None and parse_stored(None) == []
