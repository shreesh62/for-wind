"""crazy54 files round 2 holdouts.

Base gap probed on 11769b26: no archive-extract, duplicate
finder, bulk-rename, file search, recent-files or disk-space
lane exists at all (grep: no zipfile/tarfile/disk_usage in
friday/), so a planner asked to unzip/find duplicates/search
contents/report free space has no confined, verified mechanism
and would improvise through GUI/terminal. These holdouts pin
the general mechanism: member-traversal refusal before any
write, duplicate identity (content hash, hardlink alias,
symlink/secret exclusion), bulk rename preview-then-gated
apply with stale-plan refusal, name-vs-content search
identity, recent ordering identity, disk-space honesty.
Tmp dirs/fakes only.
"""
from __future__ import annotations

import io
import os
import tarfile
import time
import zipfile
from unittest import mock

import pytest

from friday.human import file_ops
from friday.human.file_ops import (
    FileOpsError, apply_bulk_rename, disk_space,
    extract_archive, find_duplicates, preview_bulk_rename,
    recent_files, search_files)


@pytest.fixture()
def home(tmp_path):
    h = tmp_path / "home"
    (h / "Documents").mkdir(parents=True)
    (h / "Downloads").mkdir()
    return h


def doc(home, name, content="x"):
    p = home / "Documents" / name
    p.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(content, bytes):
        p.write_bytes(content)
    else:
        p.write_text(content, encoding="utf-8")
    return p


def make_zip(home, members, name="a.zip"):
    p = home / "Downloads" / name
    with zipfile.ZipFile(p, "w") as z:
        for arc, data in members:
            z.writestr(arc, data)
    return p


def make_tar(home, members, name="a.tar", mode="w"):
    p = home / "Downloads" / name
    with tarfile.open(p, mode) as t:
        for arc, data in members:
            if isinstance(data, tarfile.TarInfo):
                t.addfile(data)
            else:
                info = tarfile.TarInfo(arc)
                info.size = len(data)
                t.addfile(info, io.BytesIO(data))
    return p


# -- (1) archive extraction ------------------------------------------

def test_zip_extract_happy_verified(home):
    make_zip(home, [("notes/a.txt", "hello"), ("b.txt", "world")])
    out = extract_archive("Downloads/a.zip", "Documents/out",
                          home=home)
    assert out["verified"] is True and out["files"] == 2
    assert (home / "Documents/out/notes/a.txt").read_text(encoding="utf-8") == "hello"
    assert (home / "Documents/out/b.txt").read_text(encoding="utf-8") == "world"
    assert out["bytes"] == 10


def test_tar_gz_extract_happy(home):
    make_tar(home, [("x/y.txt", b"data")], "a.tar.gz", "w:gz")
    out = extract_archive("Downloads/a.tar.gz", "Documents/out",
                          home=home)
    assert out["files"] == 1
    assert (home / "Documents/out/x/y.txt").read_bytes() == b"data"


@pytest.mark.parametrize("member", [
    "../evil.txt", "sub/../../evil.txt", "/abs/evil.txt",
    "C:/evil.txt", "C:\\evil.txt", "..\\evil.txt",
    "sub\\..\\..\\evil.txt", "//host/share/evil.txt",
    "a.txt:stream", "CON.txt", "notes.txt.", "notes.txt ",
    ".env", "sub/.env", "credentials.json", "id_rsa",
    "sub/secret-key.txt", ".ssh/authorized_keys",
    "PASSWO~1.txt", "what?.txt",
])
def test_zip_traversal_and_secret_members_refused_nothing_written(
        home, member):
    make_zip(home, [("good.txt", "ok"), (member, "evil")])
    with pytest.raises(FileOpsError):
        extract_archive("Downloads/a.zip", "Documents/out",
                        home=home)
    # Validate-all-before-write: even the good member is absent.
    assert not (home / "Documents/out").exists()
    assert not (home / "evil.txt").exists()


@pytest.mark.parametrize("member", [
    "../evil.txt", "/abs.txt", "..\\evil.txt", ".env",
])
def test_tar_traversal_members_refused(home, member):
    make_tar(home, [(member, b"evil")])
    with pytest.raises(FileOpsError):
        extract_archive("Downloads/a.tar", "Documents/out",
                        home=home)
    assert not (home / "Documents/out").exists()


def test_tar_symlink_and_hardlink_members_refused(home):
    for kind in (tarfile.SYMTYPE, tarfile.LNKTYPE):
        info = tarfile.TarInfo("link.txt")
        info.type = kind
        info.linkname = "/etc/passwd"
        make_tar(home, [("good.txt", b"ok"), ("link.txt", info)],
                 name=f"{kind}.tar")
        with pytest.raises(FileOpsError):
            extract_archive(f"Downloads/{kind}.tar",
                            "Documents/out", home=home)
        assert not (home / "Documents/out").exists()


def test_tar_device_member_refused(home):
    info = tarfile.TarInfo("dev0")
    info.type = tarfile.CHRTYPE
    info.devmajor, info.devminor = 1, 3
    make_tar(home, [("dev0", info)])
    with pytest.raises(FileOpsError):
        extract_archive("Downloads/a.tar", "Documents/out",
                        home=home)
    assert not (home / "Documents/out").exists()


def test_zip_symlink_member_refused(home):
    p = home / "Downloads/a.zip"
    with zipfile.ZipFile(p, "w") as z:
        info = zipfile.ZipInfo("link.txt")
        info.create_system = 3
        info.external_attr = 0o120777 << 16
        z.writestr(info, "/etc/passwd")
    with pytest.raises(FileOpsError):
        extract_archive("Downloads/a.zip", "Documents/out",
                        home=home)
    assert not (home / "Documents/out").exists()


def test_zip_duplicate_and_twin_members_refused(home):
    make_zip(home, [("a.txt", "1"), ("a.txt", "2")])
    with pytest.raises(FileOpsError):
        extract_archive("Downloads/a.zip", "Documents/out",
                        home=home)
    make_zip(home, [("Report.txt", "1"), ("report.txt", "2")],
             "b.zip")
    with pytest.raises(FileOpsError):
        extract_archive("Downloads/b.zip", "Documents/out",
                        home=home)
    assert not (home / "Documents/out").exists()


def test_zip_file_dir_conflict_refused(home):
    make_zip(home, [("a", "file"), ("a/b.txt", "nested")])
    with pytest.raises(FileOpsError):
        extract_archive("Downloads/a.zip", "Documents/out",
                        home=home)
    assert not (home / "Documents/out").exists()


def test_extract_dest_exists_never_overwrites(home):
    doc(home, "out/keep.txt", "keep")
    make_zip(home, [("keep.txt", "clobber")])
    with pytest.raises(FileOpsError):
        extract_archive("Downloads/a.zip", "Documents/out",
                        home=home)
    assert (home / "Documents/out/keep.txt").read_text(encoding="utf-8") == "keep"


def test_extract_caps_members_and_bytes(home):
    make_zip(home, [("a.txt", "12345"), ("b.txt", "12345")])
    with pytest.raises(FileOpsError):
        extract_archive("Downloads/a.zip", "Documents/out",
                        home=home, max_total_bytes=9)
    with pytest.raises(FileOpsError):
        extract_archive("Downloads/a.zip", "Documents/out",
                        home=home, max_members=1)
    with pytest.raises(FileOpsError):
        extract_archive("Downloads/a.zip", "Documents/out",
                        home=home, max_file_bytes=4)
    assert not (home / "Documents/out").exists()
    for bad in (0, -1, True, 1.5, "10"):
        with pytest.raises(FileOpsError):
            extract_archive("Downloads/a.zip", "Documents/out",
                            home=home, max_members=bad)


def test_extract_corrupt_and_mismatched_and_empty_honest(home):
    (home / "Downloads/bad.zip").write_bytes(b"not a zip")
    with pytest.raises(FileOpsError):
        extract_archive("Downloads/bad.zip", "Documents/out",
                        home=home)
    make_zip(home, [("a.txt", "x")], "named.tar")
    with pytest.raises(FileOpsError):
        extract_archive("Downloads/named.tar", "Documents/out",
                        home=home)
    make_zip(home, [], "empty.zip")
    with pytest.raises(FileOpsError):
        extract_archive("Downloads/empty.zip", "Documents/out",
                        home=home)
    doc(home, "plain.txt", "x")
    with pytest.raises(FileOpsError):
        extract_archive("Documents/plain.txt", "Documents/out",
                        home=home)
    assert not (home / "Documents/out").exists()


def test_extract_outside_home_and_symlink_source_refused(
        home, tmp_path):
    outside = tmp_path / "outside.zip"
    with zipfile.ZipFile(outside, "w") as z:
        z.writestr("a.txt", "x")
    with pytest.raises(FileOpsError):
        extract_archive(str(outside), "Documents/out", home=home)
    os.symlink(outside, home / "Downloads/link.zip")
    with pytest.raises(FileOpsError):
        extract_archive("Downloads/link.zip", "Documents/out",
                        home=home)
    assert not (home / "Documents/out").exists()


def test_extract_member_modes_not_applied(home):
    p = home / "Downloads/a.zip"
    with zipfile.ZipFile(p, "w") as z:
        info = zipfile.ZipInfo("run.sh")
        info.create_system = 3
        info.external_attr = 0o104777 << 16  # setuid + rwxrwxrwx
        z.writestr(info, "echo hi")
    extract_archive("Downloads/a.zip", "Documents/out", home=home)
    mode = (home / "Documents/out/run.sh").stat().st_mode
    assert not mode & 0o4000  # setuid stripped
    assert not mode & 0o111  # not made executable


# -- (2) duplicate finder ---------------------------------------------

def test_duplicates_by_content_not_name(home):
    doc(home, "a.txt", "same-content")
    doc(home, "sub/b.md", "same-content")
    doc(home, "c.txt", "different!")
    doc(home, "a-copy.txt", "same-content")  # name lies, content wins
    out = find_duplicates("Documents", home=home)
    assert out["complete"] is True
    assert len(out["groups"]) == 1
    paths = out["groups"][0]["paths"]
    assert len(paths) == 3
    assert out["groups"][0]["size"] == len("same-content")
    assert len(out["groups"][0]["sha256"]) == 64


def test_duplicates_same_size_different_content_not_grouped(home):
    doc(home, "a.txt", "aaaa")
    doc(home, "b.txt", "bbbb")
    out = find_duplicates("Documents", home=home)
    assert out["groups"] == [] and out["complete"] is True


def test_duplicates_hardlink_alias_is_not_a_duplicate(home):
    a = doc(home, "a.txt", "linked")
    os.link(a, home / "Documents/b.txt")
    out = find_duplicates("Documents", home=home)
    assert out["groups"] == []
    assert out["hardlink_aliases"] == 1
    doc(home, "c.txt", "linked")  # real second copy
    out = find_duplicates("Documents", home=home)
    assert len(out["groups"]) == 1
    assert len(out["groups"][0]["paths"]) == 2


def test_duplicates_symlink_and_secret_never_hashed(home, tmp_path):
    doc(home, "a.txt", "shared")
    outside = tmp_path / "outside.txt"
    outside.write_text("shared", encoding="utf-8")
    os.symlink(outside, home / "Documents/link.txt")
    doc(home, ".env", "shared")
    doc(home, "sub/secret-key.txt", "shared")
    out = find_duplicates("Documents", home=home)
    assert out["groups"] == []  # only one real candidate
    assert out["skipped"]["symlink"] >= 1
    assert out["skipped"]["secret"] >= 2


def test_duplicates_empty_files_only_when_asked(home):
    doc(home, "a.txt", "")
    doc(home, "b.txt", "")
    assert find_duplicates("Documents", home=home)["groups"] == []
    out = find_duplicates("Documents", home=home, min_size=0)
    assert len(out["groups"]) == 1
    for bad in (-1, True, "0"):
        with pytest.raises(FileOpsError):
            find_duplicates("Documents", home=home, min_size=bad)


def test_duplicates_unreadable_and_cap_are_incomplete(home):
    doc(home, "a.txt", "same")
    doc(home, "b.txt", "same")
    real = file_ops._sha256_file

    def flaky(path):
        if path.name == "b.txt":
            raise OSError("gone")
        return real(path)
    with mock.patch.object(file_ops, "_sha256_file", flaky):
        out = find_duplicates("Documents", home=home)
    assert out["complete"] is False
    assert out["skipped"]["unreadable"] == 1
    out = find_duplicates("Documents", home=home, max_entries=1)
    assert out["complete"] is False and out["truncated"] is True


def test_duplicates_root_outside_home_refused(home, tmp_path):
    with pytest.raises(FileOpsError):
        find_duplicates(str(tmp_path), home=home)
    with pytest.raises(FileOpsError):
        find_duplicates("Documents/nope", home=home)


# -- (3) bulk rename ---------------------------------------------------

def test_bulk_preview_changes_nothing(home):
    doc(home, "img1.jpg", "1")
    doc(home, "img2.jpg", "2")
    plan = preview_bulk_rename("Documents", home=home,
                               prefix="trip-")
    assert [(e.src.name, e.dst.name) for e in plan.entries] == [
        ("img1.jpg", "trip-img1.jpg"),
        ("img2.jpg", "trip-img2.jpg")]
    assert sorted(p.name for p in
                  (home / "Documents").iterdir()) == [
        "img1.jpg", "img2.jpg"]
    assert plan.token


def test_bulk_apply_needs_exact_confirmation(home):
    doc(home, "a.txt", "1")
    plan = preview_bulk_rename("Documents", home=home, prefix="x-")
    for bad in (False, None, 1, "yes"):
        with pytest.raises(FileOpsError):
            apply_bulk_rename(plan, confirmed=bad)
    assert (home / "Documents/a.txt").exists()
    out = apply_bulk_rename(plan, confirmed=True)
    assert out["verified"] is True and out["renamed"] == 1
    assert (home / "Documents/x-a.txt").read_text(encoding="utf-8") == "1"


def test_bulk_template_numbering_deterministic(home):
    for name in ("b.txt", "A.txt", "c.txt"):
        doc(home, name, name)
    plan = preview_bulk_rename(
        "Documents", home=home,
        template="photo-{n:03d}{ext}", start=7)
    assert [e.dst.name for e in plan.entries] == [
        "photo-007.txt", "photo-008.txt", "photo-009.txt"]
    assert [e.src.name for e in plan.entries] == [
        "A.txt", "b.txt", "c.txt"]


def test_bulk_find_replace_suffix_and_extension_filter(home):
    doc(home, "IMG_1.jpg", "1")
    doc(home, "IMG_2.png", "2")
    doc(home, "notes.txt", "3")
    plan = preview_bulk_rename(
        "Documents", home=home, find="IMG_", replace="trip-",
        suffix="-final", extensions=["jpg", ".png"])
    assert [e.dst.name for e in plan.entries] == [
        "trip-1-final.jpg", "trip-2-final.png"]
    assert plan.unchanged == 0


def test_bulk_noop_entries_counted_not_renamed(home):
    doc(home, "a.txt", "1")
    plan = preview_bulk_rename("Documents", home=home,
                               find="zzz", replace="yyy")
    assert plan.entries == () and plan.unchanged == 1
    with pytest.raises(FileOpsError):
        apply_bulk_rename(plan, confirmed=True)


def test_bulk_collision_with_existing_and_duplicate_targets(home):
    doc(home, "a.txt", "1")
    (home / "Documents/x-a.txt").mkdir()  # dir: not a participant
    with pytest.raises(FileOpsError):
        preview_bulk_rename("Documents", home=home, prefix="x-")
    assert (home / "Documents/x-a.txt").is_dir()
    doc(home, "b.txt", "2")
    with pytest.raises(FileOpsError):
        preview_bulk_rename("Documents", home=home,
                            template="same{ext}")


def test_bulk_case_twin_target_refused(home):
    doc(home, "a.txt", "1")
    doc(home, "REPORT.txt", "victim")
    with pytest.raises(FileOpsError):
        preview_bulk_rename("Documents", home=home,
                            find="a", replace="report")


def test_bulk_invalid_pattern_refused(home):
    doc(home, "a.txt", "1")
    for kw in ({"template": "CON{ext}"}, {"suffix": ":evil"},
               {"template": "{bogus}{ext}"},
               {"template": "x{ext}", "prefix": "y"},
               {"find": "", "replace": "x"},
               {"template": "run.exe"},
               {"start": 0}, {"start": True}):
        with pytest.raises(FileOpsError):
            preview_bulk_rename("Documents", home=home, **kw)


def test_bulk_swap_cycle_and_case_only_apply(home):
    # Swap arises when each target is another participant's
    # source; the staging lane must not clobber either file.
    a = doc(home, "a.txt", "AAA")
    b = doc(home, "b.txt", "BBB")
    entries = tuple(
        file_ops.BulkRenameEntry(
            src=src, dst=dst,
            identity=(src.stat().st_dev, src.stat().st_ino),
            size=src.stat().st_size,
            mtime_ns=src.stat().st_mtime_ns)
        for src, dst in ((a, b), (b, a)))
    plan = file_ops.BulkRenamePlan(
        root=a.parent, entries=entries,
        token=file_ops._plan_token(entries))
    out = apply_bulk_rename(plan, confirmed=True)
    assert out["renamed"] == 2
    assert a.read_text(encoding="utf-8") == "BBB" and b.read_text(encoding="utf-8") == "AAA"
    # Case-only rename of the same file is allowed.
    plan = preview_bulk_rename("Documents", home=home,
                               find="a", replace="A",
                               extensions=["txt"])
    out = apply_bulk_rename(plan, confirmed=True)
    assert out["renamed"] == 1
    assert (home / "Documents/A.txt").read_text(encoding="utf-8") == "BBB"


def test_bulk_stale_plan_refused_victim_kept(home):
    doc(home, "a.txt", "1")
    plan = preview_bulk_rename("Documents", home=home, prefix="x-")
    doc(home, "x-a.txt", "VICTIM")  # target appeared post-preview
    with pytest.raises(FileOpsError):
        apply_bulk_rename(plan, confirmed=True)
    assert (home / "Documents/x-a.txt").read_text(encoding="utf-8") == "VICTIM"
    assert (home / "Documents/a.txt").read_text(encoding="utf-8") == "1"


def test_bulk_source_changed_since_preview_refused(home):
    a = doc(home, "a.txt", "1")
    plan = preview_bulk_rename("Documents", home=home, prefix="x-")
    a.write_text("changed-content", encoding="utf-8")
    with pytest.raises(FileOpsError):
        apply_bulk_rename(plan, confirmed=True)
    assert a.read_text(encoding="utf-8") == "changed-content"


def test_bulk_tampered_plan_token_refused(home):
    from dataclasses import replace as dc_replace
    doc(home, "a.txt", "1")
    doc(home, "b.txt", "2")
    plan = preview_bulk_rename("Documents", home=home, prefix="x-")
    forged = dc_replace(plan, entries=plan.entries[:1])
    with pytest.raises(FileOpsError):
        apply_bulk_rename(forged, confirmed=True)
    assert (home / "Documents/a.txt").exists()


def test_bulk_partial_failure_rolls_back(home):
    doc(home, "a.txt", "1")
    doc(home, "b.txt", "2")
    plan = preview_bulk_rename("Documents", home=home, prefix="x-")
    real = file_ops._rename_noreplace
    calls = {"n": 0}

    def flaky(src, dst):
        calls["n"] += 1
        if calls["n"] == 2:
            raise OSError("disk gone")
        return real(src, dst)
    with mock.patch.object(file_ops, "_rename_noreplace", flaky):
        with pytest.raises(FileOpsError):
            apply_bulk_rename(plan, confirmed=True)
    names = sorted(p.name for p in (home / "Documents").iterdir())
    assert names == ["a.txt", "b.txt"]  # no temp leftovers


def test_bulk_skips_secret_symlink_and_dirs(home, tmp_path):
    doc(home, "a.txt", "1")
    doc(home, ".env", "2")
    (home / "Documents/folder").mkdir()
    outside = tmp_path / "o.txt"
    outside.write_text("3", encoding="utf-8")
    os.symlink(outside, home / "Documents/link.txt")
    plan = preview_bulk_rename("Documents", home=home, prefix="x-")
    assert [e.src.name for e in plan.entries] == ["a.txt"]
    assert plan.skipped["secret"] == 1
    assert plan.skipped["symlink"] == 1


def test_bulk_recursive_opt_in(home):
    doc(home, "a.txt", "1")
    doc(home, "sub/b.txt", "2")
    plan = preview_bulk_rename("Documents", home=home, prefix="x-")
    assert len(plan.entries) == 1
    plan = preview_bulk_rename("Documents", home=home, prefix="x-",
                               recursive=True)
    assert len(plan.entries) == 2


# -- (4) file search ---------------------------------------------------

def test_search_name_vs_content_identity(home):
    doc(home, "budget-notes.txt", "nothing here")
    doc(home, "random.txt", "the budget is tight")
    doc(home, "both-budget.txt", "budget again")
    by_name = search_files("Documents", "budget", home=home,
                           mode="name")
    assert [m["path"].rsplit("/", 1)[-1]
            for m in by_name["matches"]] == [
        "both-budget.txt", "budget-notes.txt"]
    by_content = search_files("Documents", "budget", home=home,
                              mode="content")
    assert [m["path"].rsplit("/", 1)[-1]
            for m in by_content["matches"]] == [
        "both-budget.txt", "random.txt"]
    both = search_files("Documents", "budget", home=home,
                        mode="both")
    kinds = {m["path"].rsplit("/", 1)[-1]: m["matched"]
             for m in both["matches"]}
    assert kinds == {"budget-notes.txt": "name",
                     "random.txt": "content",
                     "both-budget.txt": "both"}


def test_search_name_matches_name_not_parent_path(home):
    doc(home, "budget/inner.txt", "x")
    out = search_files("Documents", "budget", home=home,
                       mode="name")
    assert out["matches"] == []


def test_search_content_line_numbers_case_and_literal(home):
    doc(home, "a.txt", "first\nBudget line\nthird a.c\nabc\n")
    out = search_files("Documents", "budget", home=home,
                       mode="content")
    assert out["matches"][0]["lines"] == [2]
    out = search_files("Documents", "a.c", home=home,
                       mode="content")
    assert out["matches"][0]["lines"] == [3]  # literal, not regex


def test_search_secret_and_symlink_content_never_read(home, tmp_path):
    doc(home, ".env", "needle")
    doc(home, "secret-key.txt", "needle")
    outside = tmp_path / "o.txt"
    outside.write_text("needle", encoding="utf-8")
    os.symlink(outside, home / "Documents/link.txt")
    out = search_files("Documents", "needle", home=home,
                       mode="both")
    assert out["matches"] == []
    assert out["skipped"]["secret"] == 2
    assert out["skipped"]["symlink"] == 1
    # Name search must not leak secret filenames either.
    out = search_files("Documents", "env", home=home, mode="name")
    assert out["matches"] == []


def test_search_binary_large_undecodable_honest(home):
    doc(home, "bin.dat", b"\x00\x01needle\x00")
    doc(home, "big.txt", "needle " + "x" * 5000)
    doc(home, "bad.txt", b"\xff\xfe needle")
    out = search_files("Documents", "needle", home=home,
                       mode="content", max_content_bytes=1000)
    assert out["matches"] == []
    assert out["complete"] is False
    assert out["skipped"]["binary"] == 1
    assert out["skipped"]["too_large"] == 1
    assert out["skipped"]["undecodable"] == 1


def test_search_validation_and_truncation(home):
    doc(home, "a-needle.txt", "x")
    doc(home, "b-needle.txt", "x")
    for query, kw in (("", {}), ("   ", {}),
                      ("x", {"mode": "regex"}),
                      ("x", {"limit": 0}), ("x", {"limit": True})):
        with pytest.raises(FileOpsError):
            search_files("Documents", query, home=home, **kw)
    out = search_files("Documents", "needle", home=home,
                       mode="name", limit=1)
    assert len(out["matches"]) == 1
    assert out["truncated"] is True and out["complete"] is False


# -- (5) recent files --------------------------------------------------

def test_recent_order_ties_and_identity(home):
    now = time.time()
    a = doc(home, "a.txt", "1")
    b = doc(home, "b.txt", "2")
    c = doc(home, "sub/c.txt", "3")
    os.utime(a, (now - 100, now - 100))
    os.utime(b, (now - 50, now - 50))
    os.utime(c, (now - 50, now - 50))  # tie with b
    out = recent_files("Documents", home=home, now=now)
    names = [f["path"].rsplit("/", 1)[-1] for f in out["files"]]
    assert names == ["b.txt", "c.txt", "a.txt"]  # tie: path order
    assert all(f["future"] is False for f in out["files"])
    assert out["complete"] is True


def test_recent_future_flagged_not_hidden(home):
    now = time.time()
    a = doc(home, "future.txt", "1")
    os.utime(a, (now + 86400, now + 86400))
    out = recent_files("Documents", home=home, now=now)
    assert out["files"][0]["future"] is True


def test_recent_excludes_dirs_symlinks_secrets(home, tmp_path):
    doc(home, "a.txt", "1")
    doc(home, ".env", "2")
    (home / "Documents/folder").mkdir()
    outside = tmp_path / "o.txt"
    outside.write_text("3", encoding="utf-8")
    os.symlink(outside, home / "Documents/link.txt")
    out = recent_files("Documents", home=home)
    assert [f["path"].rsplit("/", 1)[-1]
            for f in out["files"]] == ["a.txt"]
    assert out["skipped"]["secret"] == 1
    assert out["skipped"]["symlink"] == 1


def test_recent_limit_validation_and_empty(home):
    out = recent_files("Documents", home=home)
    assert out["files"] == [] and out["complete"] is True
    for bad in (0, -1, True, 100000, "5"):
        with pytest.raises(FileOpsError):
            recent_files("Documents", home=home, limit=bad)
    doc(home, "a.txt", "1")
    doc(home, "b.txt", "2")
    out = recent_files("Documents", home=home, limit=1)
    assert len(out["files"]) == 1


# -- (6) disk space ----------------------------------------------------

def test_disk_space_honest_figures(home):
    out = disk_space("Documents", home=home,
                     usage=lambda p: (1000, 400, 600))
    assert out["total"] == 1000 and out["used"] == 400
    assert out["free"] == 600 and out["reserved"] == 0
    assert out["percent_used"] == 40.0


def test_disk_space_reserved_gap_reported_not_fudged(home):
    # used+free < total (filesystem reserve): say so.
    out = disk_space("Documents", home=home,
                     usage=lambda p: (1000, 400, 500))
    assert out["reserved"] == 100
    assert out["percent_used"] == 40.0


@pytest.mark.parametrize("usage", [
    (1000, 400, 2000),   # free > total
    (1000, 1400, 0),     # used > total
    (-1, 0, 0), (1000, -5, 600), (0, 0, 0),
    (1000.5, 400, 600), (True, 0, 0), ("1000", 400, 600),
    None, (1000, 400),
])
def test_disk_space_inconsistent_usage_refused(home, usage):
    with pytest.raises(FileOpsError):
        disk_space("Documents", home=home, usage=lambda p: usage)


def test_disk_space_backend_failure_honest_not_zero(home):
    def boom(p):
        raise OSError("no volume")
    with pytest.raises(FileOpsError):
        disk_space("Documents", home=home, usage=boom)


def test_disk_space_real_and_path_confinement(home, tmp_path):
    out = disk_space("Documents", home=home)
    assert out["total"] > 0 and out["free"] >= 0
    assert out["used"] + out["free"] + out["reserved"] \
        == out["total"]
    with pytest.raises(FileOpsError):
        disk_space(str(tmp_path), home=home)
    with pytest.raises(FileOpsError):
        disk_space("Documents/nope", home=home)


def test_disk_space_human_units_keep_exact_bytes(home):
    out = disk_space("Documents", home=home,
                     usage=lambda p: (1536, 512, 1024))
    assert out["total"] == 1536
    assert out["human"]["total"] == "1.5 KiB"
    assert out["human"]["free"] == "1.0 KiB"


# -- batch 2: races, nested secrets, wiring ---------------------------

def test_zip_backslash_subdir_member_extracts_inside(home):
    make_zip(home, [("sub\\a.txt", "win"), ("./b.txt", "dot")])
    out = extract_archive("Downloads/a.zip", "Documents/out",
                          home=home)
    assert out["files"] == 2
    assert (home / "Documents/out/sub/a.txt").read_text(encoding="utf-8") == "win"
    assert (home / "Documents/out/b.txt").read_text(encoding="utf-8") == "dot"


def test_extract_truncated_tar_cleans_partial_dest(home):
    make_tar(home, [("a.txt", b"x" * 5000), ("b.txt", b"y" * 5000)])
    data = (home / "Downloads/a.tar").read_bytes()
    (home / "Downloads/a.tar").write_bytes(data[:3000])
    with pytest.raises(FileOpsError):
        extract_archive("Downloads/a.tar", "Documents/out",
                        home=home)
    assert not (home / "Documents/out").exists()


def test_duplicates_nested_secret_dir_never_descended(home):
    doc(home, "a.txt", "shared")
    doc(home, ".ssh/b.txt", "shared")
    doc(home, "credentials/c.txt", "shared")
    out = find_duplicates("Documents", home=home)
    assert out["groups"] == []
    assert out["skipped"]["secret"] >= 1


def test_duplicates_file_changing_during_hash_incomplete(home):
    a = doc(home, "a.txt", "same")
    doc(home, "b.txt", "same")
    real = file_ops._sha256_file

    def racy(path):
        digest = real(path)
        if path.name == "a.txt":
            a.write_text("changed-longer", encoding="utf-8")
        return digest
    with mock.patch.object(file_ops, "_sha256_file", racy):
        out = find_duplicates("Documents", home=home)
    assert out["complete"] is False
    assert out["groups"] == []


def test_search_root_link_refused_and_known_folder_case(home):
    doc(home, "needle.txt", "x")
    os.symlink(home / "Documents", home / "doclink")
    with pytest.raises(FileOpsError):
        search_files("doclink", "needle", home=home)
    out = search_files("documents", "needle", home=home)
    assert len(out["matches"]) == 1


def test_recent_exact_now_not_future(home):
    now = time.time()
    a = doc(home, "a.txt", "1")
    os.utime(a, (now, now))
    out = recent_files("Documents", home=home, now=now)
    assert out["files"][0]["future"] is False


def test_disk_space_file_path_and_namedtuple(home):
    import shutil as _shutil
    doc(home, "a.txt", "1")
    usage = _shutil.disk_usage(home)
    out = disk_space("Documents/a.txt", home=home,
                     usage=lambda p: usage)
    assert out["total"] == usage.total
    out = disk_space("home", home=home,
                     usage=lambda p: (3, 1, 2))
    assert out["percent_used"] == 33.3


def test_bulk_preview_root_must_be_folder(home):
    doc(home, "a.txt", "1")
    with pytest.raises(FileOpsError):
        preview_bulk_rename("Documents/a.txt", home=home,
                            prefix="x-")


def test_surface_file_operation_dispatch(home):
    from friday.human.surfaces import DesktopSurface
    surface = DesktopSurface.__new__(DesktopSurface)
    doc(home, "a.txt", "needle")
    out = surface.file_operation(
        "search_files", root="Documents", query="needle",
        mode="content",
        home=home)
    assert len(out["matches"]) == 1
    out = surface.file_operation("disk_space",
                               path="Documents", home=home)
    assert out["total"] > 0
    with pytest.raises(Exception):
        surface.file_operation("rm_rf", root="Documents")
