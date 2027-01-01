"""Run67 merge holdouts (unseen): merging prod24 with the
suite60 dedupe must keep every sensitive token exactly
once, keep the new prod24 families, and keep the whole
tree locale-IO clean including the new prod24 tests."""
import ast
import collections
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_merged_sensitive_tokens_present_once():
    from friday.safety.web_fetch import (
        _SENSITIVE_HEADER_TOKENS, _is_sensitive_header)
    # Suite60 deduped these; prod24 added the rest.  The
    # merge must keep both sides, never drop a family.
    for token in ("messenger", "signal", "whatsapp",
                  "telegram", "discord", "slack", "zoom",
                  "teams", "webex", "keybase", "session",
                  "maidenname", "mentalhealth",
                  "homeaddress", "castecertificate",
                  "line", "kakaotalk", "googlechat",
                  "rocketchat", "mattermost", "zulip",
                  "irc", "xmpp", "mail", "emailaddress",
                  "phonenumber", "mobilenumber"):
        assert token in _SENSITIVE_HEADER_TOKENS, token
    for name in ("X-Messenger-Id", "X-KakaoTalk-Handle",
                 "X-Mail-Account", "X-Line-User",
                 "X-MentalHealth-Flag"):
        assert _is_sensitive_header(name), name
    for name in ("User-Agent", "Accept-Language",
                 "X-Request-Id", "Content-Type"):
        assert not _is_sensitive_header(name), name


def test_no_duplicate_set_literals_merged_tree():
    offenders = []
    for base in ("friday", "scripts"):
        for path in sorted((ROOT / base).rglob("*.py")):
            tree = ast.parse(path.read_text(
                encoding="utf-8", errors="ignore"))
            for node in ast.walk(tree):
                elts = None
                if isinstance(node, ast.Set):
                    elts = node.elts
                elif isinstance(node, ast.Call) and getattr(
                        node.func, "id", "") in (
                        "set", "frozenset") and node.args \
                        and isinstance(node.args[0],
                                       (ast.Tuple, ast.List)):
                    elts = node.args[0].elts
                if elts is None:
                    continue
                vals = [e.value for e in elts
                        if isinstance(e, ast.Constant)]
                for val, count in collections.Counter(
                        map(repr, vals)).items():
                    if count > 1:
                        offenders.append(
                            f"{path.relative_to(ROOT)}:"
                            f"{node.lineno} {val}")
    assert offenders == [], offenders


def test_installer_top_dirs_keep_deduped_families():
    source = (ROOT / "scripts" / "build_installer.py"
              ).read_text(encoding="utf-8")
    for name in ('".minisign"', '".dat-wallet"',
                 '".keytab"', '".ccache"', '".kdbx"'):
        assert name in source, name


def test_locale_io_scanner_clean_merged_tree():
    from tests.friday.test_overlay62_encoding_holdouts import (
        _violations)
    assert _violations() == []


def test_utf8_keep_file_round_trip_unseen(tmp_path):
    keep = tmp_path / "keep.txt"
    keep.write_text("keepme-मराठी", encoding="utf-8")
    assert keep.read_text(
        encoding="utf-8") == "keepme-मराठी"
