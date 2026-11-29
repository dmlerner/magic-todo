"""todo reh8: code run from a parallel-job share (share.py) still finds life/ through the main copy."""

from magictodo import pebble
from magictodo.store import MAIN_ROOT, PROJECT_ROOT, _main_root


def test_a_share_resolves_to_its_main_copy(tmp_path):
    main = tmp_path / "life" / "personal" / "magic-todo"
    (main / ".sl").mkdir(parents=True)
    share = tmp_path / "shares" / "personal-magic-todo" / "abcd"
    (share / ".sl").mkdir(parents=True)
    (share / ".sl" / "sharedpath").write_text(f"{main / '.sl'}\n")
    assert _main_root(share) == main
    assert _main_root(main) == main          # the main copy (no sharedpath) is its own root
    assert _main_root(tmp_path / "none") == tmp_path / "none"


def test_life_lookups_use_the_main_copy(monkeypatch):
    monkeypatch.delenv("MAGICTODO_LIFE")
    assert pebble.life_root() == MAIN_ROOT.parents[1]
    assert (MAIN_ROOT / ".sl").is_dir() and (MAIN_ROOT == PROJECT_ROOT) == (not (PROJECT_ROOT / ".sl/sharedpath").exists())
