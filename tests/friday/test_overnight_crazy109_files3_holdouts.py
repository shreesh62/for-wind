"""crazy109 files/RustyFiles round 3 holdouts.

Unseen neighbours of files25/crazy54/fileops55/crazy75/crazy92.
Probed red at base 24c154c0: archive parent-component twins
(Proj/x + proj/y) extract as two folders; empty folders are
named by compress but neither stored nor recreated on extract;
a recomputed-token bulk-rename plan can rename onto .env/.exe/
CON/ADS/outside-root and an empty-cleanup plan can recycle a
folder outside its preview root; search/recent/duplicates call
a scan complete while secret/symlink entries were excluded,
content line lists truncate silently, ".tar.gz" matches
".tar.gz.bak", hidden-folder files report hidden=False; bulk
rename/extract wrap KeyboardInterrupt as a plain failure;
hidden-file search goes to Google, size/date search becomes a
literal name search, keep-both/overwrite/skip tails become
folder names, "move to recycle bin" moves into a folder so
named, default-app open invents an app, two named apps become
one invented app, explicit RustyFiles/Explorer folder identity
is dropped, properties of .env targets "of .env", list-by-size
invents a folder named "Downloads by size", a Hindi
extension bulk rename plans Spotify. Tmp/fakes only; recycle
is a fake; nothing permanent, no PC, no sends.
"""
from __future__ import annotations

import errno
import json
import os
import tarfile
import zipfile
from dataclasses import replace
from unittest import mock

import pytest

from friday.brain.planner import GoalPlanner
from friday.human import file_mutation, file_ops
from friday.human.file_mutation import FileMutationError, mutate_file
from friday.human.file_ops import FileOpsError


@pytest.fixture()
def home(tmp_path):
    h = tmp_path / "home"
    for name in ("Desktop", "Documents", "Downloads",
                 "Pictures", "Music", "Videos"):
        (h / name).mkdir(parents=True)
    return h


def doc(home, name, content="x"):
    p = home / "Documents" / name
    p.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(content, bytes):
        p.write_bytes(content)
    else:
        p.write_text(content, encoding="utf-8")
    return p


def make_zip(home, members, name="Downloads/a.zip"):
    archive = home / name
    with zipfile.ZipFile(archive, "w") as z:
        for member, content in members:
            z.writestr(member, content)
    return archive


def plan(text):
    return GoalPlanner().heuristic_plan(text)


def actions(text):
    p = plan(text)
    return [s.action for s in p.steps] if p else []


def assert_honest_no_plan(text):
    """No steps at all, and never a web/app substitute: either
    no plan or the explicit decline (source none, no steps)."""
    p = plan(text)
    assert p is None or p.steps == [], (text, p)
    if p is not None:
        assert p.source == "none", (text, p)


# -- archive: component twins, empty folders, corruption -----------

def test_extract_parent_component_twin_refused_nothing_written(home):
    make_zip(home, [("Proj/x.txt", "1"), ("proj/y.txt", "2")])
    with pytest.raises(FileOpsError):
        file_ops.extract_archive(
            "Downloads/a.zip", "Documents/out", home=home)
    assert not (home / "Documents/out").exists()


def test_extract_dir_entry_twin_of_file_parent_refused(home):
    make_zip(home, [("Proj/x.txt", "1"), ("proj/", "")])
    with pytest.raises(FileOpsError):
        file_ops.extract_archive(
            "Downloads/a.zip", "Documents/out", home=home)
    assert not (home / "Documents/out").exists()


def test_extract_file_then_dir_under_it_refused(home):
    make_zip(home, [("a", "1"), ("a/b/", "")])
    with pytest.raises(FileOpsError):
        file_ops.extract_archive(
            "Downloads/a.zip", "Documents/out", home=home)
    assert not (home / "Documents/out").exists()


def test_extract_empty_dir_entries_created_and_named(home):
    make_zip(home, [("hollow/", ""), ("nest/empty/", ""),
                    ("f.txt", "x")])
    out = file_ops.extract_archive(
        "Downloads/a.zip", "Documents/out", home=home)
    assert out["verified"] is True and out["files"] == 1
    assert (home / "Documents/out/hollow").is_dir()
    assert (home / "Documents/out/nest/empty").is_dir()
    assert sorted(out["directories"]) == ["hollow", "nest/empty"]


def test_extract_only_empty_dirs_is_honest_refusal(home):
    make_zip(home, [("hollow/", "")])
    with pytest.raises(FileOpsError):
        file_ops.extract_archive(
            "Downloads/a.zip", "Documents/out", home=home)
    assert not (home / "Documents/out").exists()


def test_compress_extract_roundtrip_keeps_empty_folders(home):
    doc(home, "Proj/a.txt", "aa")
    (home / "Documents/Proj/hollow").mkdir()
    (home / "Documents/Proj/nest/empty").mkdir(parents=True)
    out = file_ops.compress_archive(
        "Documents/Proj", "Downloads/p.zip", home=home)
    assert out["verified"] is True
    with zipfile.ZipFile(home / "Downloads/p.zip") as z:
        names = z.namelist()
    assert "Proj/hollow/" in names
    assert "Proj/nest/empty/" in names
    back = file_ops.extract_archive(
        "Downloads/p.zip", "Documents/back", home=home)
    assert back["verified"] is True
    assert (home / "Documents/back/Proj/hollow").is_dir()
    assert (home / "Documents/back/Proj/nest/empty").is_dir()
    assert (home / "Documents/back/Proj/a.txt").read_text(
        encoding="utf-8") == "aa"


def test_compress_parent_component_twin_refused(home):
    doc(home, "Proj/Upper/x.txt", "1")
    doc(home, "Proj/upper/y.txt", "2")
    if len(list((home / "Documents/Proj").iterdir())) < 2:
        pytest.skip("case-insensitive filesystem cannot "
                    "hold parent-component twins")
    with pytest.raises(FileOpsError):
        file_ops.compress_archive(
            "Documents/Proj", "Downloads/p.zip", home=home)
    assert not (home / "Downloads/p.zip").exists()


def test_tar_empty_dir_entry_roundtrip(home):
    archive = home / "Downloads/a.tar"
    with tarfile.open(archive, "w") as t:
        info = tarfile.TarInfo("hollow/")
        info.type = tarfile.DIRTYPE
        t.addfile(info)
        data = b"hello"
        info = tarfile.TarInfo("f.txt")
        info.size = len(data)
        import io
        t.addfile(info, io.BytesIO(data))
    out = file_ops.extract_archive(
        "Downloads/a.tar", "Documents/out", home=home)
    assert (home / "Documents/out/hollow").is_dir()
    assert out["directories"] == ["hollow"]


def test_extract_corrupt_crc_removes_partial_dest(home):
    archive = make_zip(home, [("a.txt", "A" * 200),
                              ("b.txt", "B" * 200)])
    raw = bytearray(archive.read_bytes())
    # Corrupt stored/deflated payload of the first member: flip
    # bytes after the first local header name.
    at = raw.find(b"a.txt") + len(b"a.txt")
    for i in range(at, at + 20):
        raw[i] ^= 0xFF
    archive.write_bytes(bytes(raw))
    with pytest.raises(FileOpsError):
        file_ops.extract_archive(
            "Downloads/a.zip", "Documents/out", home=home)
    assert not (home / "Documents/out").exists()


def test_extract_cancel_propagates_and_cleans(home):
    make_zip(home, [("a.txt", "x")])
    real_open = zipfile.ZipFile.open

    def boom(self, *a, **k):
        raise KeyboardInterrupt

    with mock.patch.object(zipfile.ZipFile, "open", boom):
        with pytest.raises(KeyboardInterrupt):
            file_ops.extract_archive(
                "Downloads/a.zip", "Documents/out", home=home)
    assert not (home / "Documents/out").exists()
    assert real_open is not None


def test_compress_source_changed_same_size_refused(home):
    src = doc(home, "Proj/a.txt", "aaaa")
    real_open = type(src).open
    state = {"done": False}

    def flaky(self, *a, **k):
        handle = real_open(self, *a, **k)
        if self == src and a and a[0] == "rb" \
                and not state["done"]:
            state["done"] = True
            # Same size, new content and mtime mid-compress.
            src.write_text("bbbb", encoding="utf-8")
            os.utime(src, (1_700_000_000, 1_700_000_000))
        return handle

    with mock.patch.object(type(src), "open", flaky):
        with pytest.raises(FileOpsError):
            file_ops.compress_archive(
                "Documents/Proj", "Downloads/p.zip", home=home)
    assert not (home / "Downloads/p.zip").exists()


# -- search / recent / duplicates honesty ---------------------------

def test_search_complete_false_when_secret_or_link_excluded(
        home, tmp_path):
    doc(home, ".env", "needle")
    doc(home, "plain.txt", "needle")
    outside = tmp_path / "o.txt"
    outside.write_text("needle", encoding="utf-8")
    os.symlink(outside, home / "Documents/link.txt")
    out = file_ops.search_files(
        "Documents", "needle", home=home, mode="content")
    assert [m["path"] for m in out["matches"]] == [
        "~/Documents/plain.txt"]
    assert out["skipped"]["secret"] == 1
    assert out["skipped"]["symlink"] == 1
    assert out["complete"] is False


def test_search_secret_name_query_never_claims_absent(home):
    doc(home, ".env", "x")
    out = file_ops.search_files(
        "Documents", ".env", home=home, mode="name")
    assert out["matches"] == []  # name itself never leaked
    assert out["complete"] is False


def test_search_content_lines_truncation_named(home):
    doc(home, "a.txt", "\n".join(
        f"needle {i}" for i in range(30)))
    out = file_ops.search_files(
        "Documents", "needle", home=home, mode="content")
    match = out["matches"][0]
    assert match["lines"] == list(range(1, 21))
    assert match["lines_truncated"] is True
    assert out["complete"] is False


def test_search_compound_extension_is_suffix_identity(home):
    doc(home, "a.tar.gz", "x")
    doc(home, "a.tar.gz.bak", "x")
    doc(home, "tar.gz.txt", "x")
    out = file_ops.search_files(
        "Documents", ".tar.gz", home=home, mode="name")
    assert [m["path"] for m in out["matches"]] == [
        "~/Documents/a.tar.gz"]


def test_search_hidden_folder_file_flagged_hidden(home):
    doc(home, ".hiddenDir/f.txt", "x")
    doc(home, "visible.txt", "x")
    out = file_ops.search_files(
        "Documents", "f.txt", home=home, mode="name")
    assert out["matches"][0]["hidden"] is True
    out = file_ops.search_files(
        "Documents", "visible", home=home, mode="name")
    assert out["matches"][0]["hidden"] is False


def test_recent_hidden_folder_and_complete_honesty(home):
    doc(home, ".hiddenDir/f.txt", "x")
    doc(home, ".env", "x")
    out = file_ops.recent_files("Documents", home=home)
    assert out["files"][0]["hidden"] is True
    assert out["skipped"]["secret"] == 1
    assert out["complete"] is False


def test_duplicates_complete_false_when_exclusions_exist(
        home, tmp_path):
    doc(home, "a.txt", "same")
    doc(home, "b.txt", "same")
    doc(home, ".env", "same")
    outside = tmp_path / "o.txt"
    outside.write_text("same", encoding="utf-8")
    os.symlink(outside, home / "Documents/link.txt")
    out = file_ops.find_duplicates("Documents", home=home)
    assert len(out["groups"]) == 1
    assert len(out["groups"][0]["paths"]) == 2
    assert out["complete"] is False


def test_search_content_growth_past_cap_not_read_wholly(home):
    # A file that grows between stat and read must not be read
    # unbounded: the lane reads at most cap+1 bytes.
    doc(home, "a.txt", "needle")
    real_open = type(home).open
    reads = []

    class Counting:
        def __init__(self, handle):
            self._h = handle

        def read(self, n=-1):
            reads.append(n)
            return self._h.read(n)

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return self._h.__exit__(*a)

    def counting(self, *a, **k):
        return Counting(real_open(self, *a, **k))

    with mock.patch.object(type(home), "open", counting):
        out = file_ops.search_files(
            "Documents", "needle", home=home, mode="content",
            max_content_bytes=100)
    assert out["matches"]
    assert reads and all(0 < n <= 101 for n in reads)


# -- bulk rename / empty cleanup: plan revalidation ------------------

@pytest.mark.parametrize("dst_name", [
    ".env", "evil.exe", "CON.txt", "x.txt:stream",
    "trailing.txt ", "a/b.txt",
])
def test_bulk_apply_revalidates_destination_identity(
        home, dst_name):
    (home / "Downloads/a.txt").write_text("x", encoding="utf-8")
    plan_obj = file_ops.preview_bulk_rename(
        "Downloads", home=home, prefix="b-")
    entry = replace(plan_obj.entries[0],
                    dst=home / "Downloads" / dst_name)
    forged = replace(plan_obj, entries=(entry,),
                     token=file_ops._plan_token((entry,)))
    with pytest.raises(FileOpsError):
        file_ops.apply_bulk_rename(forged, confirmed=True)
    assert (home / "Downloads/a.txt").exists()


def test_bulk_apply_refuses_destination_outside_root(home):
    (home / "Downloads/a.txt").write_text("x", encoding="utf-8")
    plan_obj = file_ops.preview_bulk_rename(
        "Downloads", home=home, prefix="b-")
    entry = replace(plan_obj.entries[0],
                    dst=home / "escape.txt")
    forged = replace(plan_obj, entries=(entry,),
                     token=file_ops._plan_token((entry,)))
    with pytest.raises(FileOpsError):
        file_ops.apply_bulk_rename(forged, confirmed=True)
    assert (home / "Downloads/a.txt").exists()
    assert not (home / "escape.txt").exists()


def test_bulk_apply_refuses_case_twin_of_nonparticipant(home):
    (home / "Downloads/a.txt").write_text("x", encoding="utf-8")
    plan_obj = file_ops.preview_bulk_rename(
        "Downloads", home=home, prefix="b-")
    (home / "Downloads/B-A.TXT").write_text(
        "victim", encoding="utf-8")
    with pytest.raises(FileOpsError):
        file_ops.apply_bulk_rename(plan_obj, confirmed=True)
    assert (home / "Downloads/a.txt").exists()
    assert (home / "Downloads/B-A.TXT").read_text(
        encoding="utf-8") == "victim"


def test_bulk_cancel_rolls_back_and_propagates(home):
    for name in ("a.txt", "b.txt"):
        (home / "Downloads" / name).write_text(
            name, encoding="utf-8")
    plan_obj = file_ops.preview_bulk_rename(
        "Downloads", home=home, prefix="x-")
    real = file_mutation._rename_noreplace
    calls = {"n": 0}

    def flaky(src, dst):
        calls["n"] += 1
        if calls["n"] == 2:
            raise KeyboardInterrupt
        return real(src, dst)

    with mock.patch.object(
            file_ops, "_rename_noreplace", flaky):
        with pytest.raises(KeyboardInterrupt):
            file_ops.apply_bulk_rename(plan_obj, confirmed=True)
    assert sorted(p.name for p in
                  (home / "Downloads").iterdir()) == [
        "a.txt", "b.txt"]


def test_bulk_partial_failure_reports_exact_counts(home):
    for name in ("a.txt", "b.txt", "c.txt"):
        (home / "Downloads" / name).write_text(
            name, encoding="utf-8")
    plan_obj = file_ops.preview_bulk_rename(
        "Downloads", home=home, prefix="x-")
    real = file_mutation._rename_noreplace
    calls = {"n": 0}

    def flaky(src, dst):
        calls["n"] += 1
        # 3 staging renames succeed, second commit fails.
        if calls["n"] == 5:
            raise OSError(errno.EACCES, "locked")
        return real(src, dst)

    with mock.patch.object(
            file_ops, "_rename_noreplace", flaky):
        with pytest.raises(FileOpsError) as caught:
            file_ops.apply_bulk_rename(plan_obj, confirmed=True)
    message = str(caught.value)
    assert "1 of 3" in message
    assert sorted(p.name for p in
                  (home / "Downloads").iterdir()) == [
        "a.txt", "b.txt", "c.txt"]


def test_empty_cleanup_apply_refuses_outside_root(home):
    (home / "Downloads/a").mkdir()
    (home / "Documents/precious").mkdir()
    plan_obj = file_ops.preview_empty_folders(
        "Downloads", home=home)
    st = (home / "Documents/precious").stat()
    entry = replace(
        plan_obj.entries[0], path=home / "Documents/precious",
        display="~/Documents/precious",
        identity=(st.st_dev, st.st_ino), mtime_ns=st.st_mtime_ns)
    forged = replace(plan_obj, entries=(entry,),
                     token=file_ops._empty_token((entry,)))
    recycled = []
    with pytest.raises(FileOpsError):
        file_ops.apply_empty_cleanup(
            forged, confirmed=True,
            recycle=lambda p: recycled.append(p))
    assert recycled == []
    assert (home / "Documents/precious").is_dir()


def test_empty_cleanup_apply_refuses_root_itself(home):
    (home / "Downloads/a").mkdir()
    plan_obj = file_ops.preview_empty_folders(
        "Downloads", home=home)
    st = (home / "Downloads").stat()
    entry = replace(
        plan_obj.entries[0], path=home / "Downloads",
        display="~/Downloads",
        identity=(st.st_dev, st.st_ino), mtime_ns=st.st_mtime_ns)
    forged = replace(plan_obj, entries=(entry,),
                     token=file_ops._empty_token((entry,)))
    with pytest.raises(FileOpsError):
        file_ops.apply_empty_cleanup(
            forged, confirmed=True, recycle=lambda p: None)
    assert (home / "Downloads/a").is_dir()


def test_surface_failed_preview_invalidates_old_stash(
        home, monkeypatch):
    from friday.human import surfaces
    (home / "Downloads/a.txt").write_text("x", encoding="utf-8")
    monkeypatch.setattr(
        "friday.human.file_ops.Path.home",
        classmethod(lambda cls: home))
    surface = surfaces.DesktopSurface.__new__(
        surfaces.DesktopSurface)
    surface._cancel_check = None
    surface.file_operation(
        "preview_bulk_rename", root="Downloads", prefix="x-")
    # A second, failing preview replaces the user's intent;
    # confirming afterwards must not apply the stale first plan.
    with pytest.raises(Exception):
        surface.file_operation(
            "preview_bulk_rename", root="Downloads",
            template="{bogus}")
    with pytest.raises(Exception):
        surface.file_operation(
            "apply_bulk_rename", plan=None, confirmed=True)
    assert (home / "Downloads/a.txt").exists()
    assert not (home / "Downloads/x-a.txt").exists()


def test_surface_failed_empty_preview_invalidates_stash(
        home, monkeypatch):
    from friday.human import surfaces
    (home / "Downloads/a").mkdir()
    monkeypatch.setattr(
        "friday.human.file_ops.Path.home",
        classmethod(lambda cls: home))
    surface = surfaces.DesktopSurface.__new__(
        surfaces.DesktopSurface)
    surface._cancel_check = None
    surface.file_operation(
        "preview_empty_folders", root="Downloads")
    with pytest.raises(Exception):
        surface.file_operation(
            "preview_empty_folders", root="Documents/nope")
    with pytest.raises(Exception):
        surface.file_operation(
            "apply_empty_cleanup", plan=None, confirmed=True)
    assert (home / "Downloads/a").is_dir()


# -- mutation: Windows shapes, secrets, recursion --------------------

@pytest.mark.parametrize("dest", [
    "CON.txt", "con .txt", "COM\u00b9.txt", "LPT9",
    "report.txt:stream", "report.txt ", "report.txt.",
    " report.txt", "..\\escape.txt", "\\\\server\\share\\x.txt",
    "x" * 256 + ".txt", "bad<name>.txt", "bad|name.txt",
    "REPORT~1.TXT", "\u202eevil.txt", "...", "a\\CON\\b.txt",
])
def test_mutation_windows_dest_shapes_refused(home, dest):
    doc(home, "report.pdf", "x")
    with pytest.raises(FileMutationError):
        mutate_file("rename", "Documents/report.pdf", dest,
                    home=home)
    assert (home / "Documents/report.pdf").exists()


@pytest.mark.parametrize("op,dest", [
    ("delete", ""), ("rename", "backup.txt"),
    ("move", "Downloads"), ("copy", "Downloads"),
])
def test_secret_file_never_mutated_even_confirmed(home, op, dest):
    secret = doc(home, ".env", "TOKEN=do-not-leak-109")
    with pytest.raises(FileMutationError) as caught:
        mutate_file(op, "Documents/.env", dest, home=home,
                    confirmed=True,
                    recycle=lambda p: p.unlink())
    assert secret.exists()
    assert "do-not-leak-109" not in str(caught.value)


def test_secret_content_not_in_search_or_properties_errors(home):
    doc(home, ".env", "TOKEN=do-not-leak-109")
    with pytest.raises(FileOpsError) as caught:
        file_ops.file_properties("Documents/.env", home=home)
    assert "do-not-leak-109" not in str(caught.value)
    out = file_ops.search_files(
        "Documents", "do-not-leak", home=home, mode="content")
    assert out["matches"] == []
    assert "do-not-leak-109" not in json.dumps(out)


def test_copy_folder_into_own_descendant_refused(home):
    doc(home, "Proj/sub/a.txt", "x")
    with pytest.raises(FileMutationError):
        mutate_file("copy", "Documents/Proj",
                    "Documents/Proj/sub/copy", home=home)
    assert not (home / "Documents/Proj/sub/copy").exists()


def test_move_dest_case_twin_victim_kept(home):
    doc(home, "report.txt", "new")
    victim = doc(home, "REPORT.txt", "victim")
    # Same folder case twin already exists at preview of the
    # destination name; the victim must survive untouched.
    (home / "Downloads").mkdir(exist_ok=True)
    twins = [p.name for p in (home / "Documents").iterdir()
             if p.name.lower() == "report.txt"]
    if len(twins) < 2:
        # Case-insensitive filesystem (Windows default): the
        # twin cannot exist, source and victim are one file,
        # and renaming it to Report.txt is the explicitly
        # allowed case-only rename. Its content must survive
        # under exactly the new spelling.
        mutate_file("rename", "Documents/report.txt",
                    "Report.txt", home=home)
        assert [p.name for p in
                (home / "Documents").iterdir()] == ["Report.txt"]
        assert (home / "Documents" / "Report.txt").read_text(
            encoding="utf-8") == "victim"
        return
    with pytest.raises(FileMutationError):
        mutate_file("rename", "Documents/report.txt",
                    "Report.txt", home=home)
    assert victim.read_text(encoding="utf-8") == "victim"


def test_dest_parent_symlink_escape_refused(home, tmp_path):
    doc(home, "report.txt", "x")
    outside = tmp_path / "outside"
    outside.mkdir()
    os.symlink(outside, home / "Documents/escape",
               target_is_directory=True)
    with pytest.raises(FileMutationError):
        mutate_file("copy", "Documents/report.txt",
                    "Documents/escape/report.txt", home=home)
    assert list(outside.iterdir()) == []


def test_properties_folder_exact_counts_with_empty(home):
    doc(home, "Proj/a.txt", "12345")
    doc(home, "Proj/sub/b.txt", "123")
    (home / "Documents/Proj/hollow").mkdir()
    out = file_ops.file_properties("Documents/Proj", home=home)
    assert out["size"] == 8 and out["files"] == 2
    assert out["folders"] == 2 and out["complete"] is True


# -- disk space: used+free>total is refused, never fudged ------------

@pytest.mark.parametrize("usage", [
    (1000, 600, 600),      # each <= total, sum over
    (1000, 999, 2),        # one byte over is still over
    (1000, 1000, 1),
])
def test_disk_used_plus_free_over_total_refused(home, usage):
    with pytest.raises(FileOpsError):
        file_ops.disk_space(
            "Documents", home=home, usage=lambda p: usage)


def test_disk_exact_boundary_and_reserved(home):
    out = file_ops.disk_space(
        "Documents", home=home, usage=lambda p: (1000, 1000, 0))
    assert out["reserved"] == 0 and out["percent_free"] == 0.0
    out = file_ops.disk_space(
        "Documents", home=home, usage=lambda p: (1000, 0, 1000))
    assert out["reserved"] == 0 and out["percent_used"] == 0.0


# -- planner: local questions never web, tails never swallowed -------

@pytest.mark.parametrize("text", [
    "Search for hidden files in Downloads",
    "Find system files in Documents",
    "Downloads madhe hidden files shodha",
    "Find files larger than 100 MB in Downloads",
    "Find files bigger than 10 MB in Downloads",
    "Downloads me 100 MB se badi files dhundo",
    "Find files modified yesterday in Downloads",
    "Find files from last week in Documents",
    "Show the largest files in Downloads",
    "Which file is biggest in Downloads",
    "Downloads madhe saglyat mothya files dakhav",
    "Organise Downloads by file type",
    "Organize my Downloads folder",
    "Delete duplicate files in Downloads",
    "Remove the duplicates in Documents",
    "Reveal Documents/report.pdf in RustyFiles",
    "Show Documents/report.pdf in explorer",
    "Undo the last rename",
    "Restore report.pdf from recycle bin",
    "Restore the last deleted file",
    "Delete report.pdf permanently",
    "Empty the recycle bin",
    "List files in Downloads by size",
    "List files in Downloads sorted by size",
    "Move report.pdf to Documents and keep both",
    "Copy report.pdf to Documents, overwrite if exists",
    "Move report.pdf to Documents, skip if it exists",
    "Copy report.pdf to Documents and replace the existing one",
    "Open report.pdf with word and excel",
    "Open report.pdf with word or excel",
    "Open Documents/report.pdf in explorer",
    "Open Documents/report.pdf in file explorer",
    "Check disk space on C drive",
    "How much space is free on D drive",
])
def test_local_file_shapes_honest_no_plan(text):
    assert_honest_no_plan(text)


@pytest.mark.parametrize("text,root,query", [
    ("Documents madhe pdf shodha", "Documents", ".pdf"),
    ("Downloads me pdf files dhundo", "Downloads", ".pdf"),
    ("Find .env file in Documents", "Documents", ".env"),
])
def test_search_extension_identity_hi_mr(text, root, query):
    p = plan(text)
    assert p is not None and len(p.steps) == 1
    step = p.steps[0]
    assert step.action == "search_files"
    assert step.target == root
    assert json.loads(step.text) == {
        "query": query, "mode": "name"}


@pytest.mark.parametrize("text,spec", [
    ("Rename all pdf files in Downloads adding prefix x-",
     {"prefix": "x-", "extensions": [".pdf"]}),
    ("Rename all files in Downloads recursively adding "
     "prefix x-", {"prefix": "x-", "recursive": True}),
    ("Downloads ke sab pdf files ke naam ke aage x- lagao",
     {"prefix": "x-", "extensions": [".pdf"]}),
])
def test_bulk_preview_extension_and_recursive_shapes(text, spec):
    p = plan(text)
    assert p is not None and len(p.steps) == 1, text
    step = p.steps[0]
    assert step.action == "preview_bulk_rename"
    assert step.target == "Downloads"
    assert json.loads(step.text) == spec


def test_delete_all_empty_folders_is_preview_only():
    p = plan("Delete all empty folders in Downloads")
    assert p is not None and len(p.steps) == 1
    assert p.steps[0].action == "preview_empty_folders"
    assert p.steps[0].target == "Downloads"


def test_move_to_recycle_bin_is_delete_lane():
    p = plan("Move report.pdf to the recycle bin")
    assert p is not None and len(p.steps) == 1
    assert p.steps[0].action == "delete_file"
    assert p.steps[0].target == "report.pdf"


@pytest.mark.parametrize("text", [
    "Open report.pdf with the default app",
    "Open report.pdf with default app",
    "Open report.pdf in the default application",
    "report.pdf default app me kholo",
])
def test_open_default_app_invents_no_app(text):
    p = plan(text)
    assert p is not None and len(p.steps) == 1, text
    step = p.steps[0]
    assert step.action == "open"
    assert "open-with" not in (step.text or "")


def test_properties_dotfile_target_identity():
    p = plan("Show properties of .env")
    assert p is not None and len(p.steps) == 1
    assert p.steps[0].action == "file_properties"
    assert p.steps[0].target == ".env"


def test_compress_dotfile_target_identity():
    p = plan("Compress .env")
    assert p is not None and len(p.steps) == 1
    assert p.steps[0].action == "compress_archive"
    assert p.steps[0].target == ".env"


# -- RustyFiles vs Explorer: explicit manager identity ---------------

@pytest.mark.parametrize("text,manager", [
    ("Open Downloads in RustyFiles", "rustyfiles"),
    ("Open Downloads in Explorer", "explorer"),
    ("Open Downloads folder in RustyFiles", "rustyfiles"),
    ("RustyFiles me Downloads kholo", "rustyfiles"),
    ("Explorer me Downloads kholo", "explorer"),
])
def test_open_folder_explicit_manager_travels(text, manager):
    p = plan(text)
    assert p is not None and len(p.steps) == 1, text
    step = p.steps[0]
    assert step.action == "open"
    assert step.target.lower() == "downloads"
    assert step.text == f"open-with:{manager}"


def test_surface_open_folder_with_explicit_manager():
    from friday.human.surfaces import DesktopSurface
    from friday.windows.app_launch import LaunchSpec
    surface = DesktopSurface.__new__(DesktopSurface)
    surface._file_manager = "RustyFiles"
    surface.preferred_apps = {"file_manager": "RustyFiles"}
    seen = []

    def resolver(name):
        seen.append(name)
        if name == "explorer":
            return LaunchSpec("File Explorer", "explorer.exe",
                              "exe", ("explorer.exe",))
        if name == "rustyfiles":
            return LaunchSpec("RustyFiles", "rustyfiles.exe",
                              "exe", ("rustyfiles.exe",))
        raise LookupError(name)

    surface._app_resolver = resolver
    spec = LaunchSpec("Downloads", "~/Downloads", "folder")
    # Explicit Explorer must not be redirected to the profile's
    # RustyFiles, and vice versa.
    _s, target, argument, _a, _strict = surface._launch_plan(
        spec, "open-with:explorer")
    assert target == "explorer.exe"
    assert argument == "~/Downloads"
    _s, target, argument, _a, _strict = surface._launch_plan(
        spec, "open-with:rustyfiles")
    assert target == "rustyfiles.exe"
    assert argument == "~/Downloads"
    assert seen == ["explorer", "rustyfiles"]


def test_surface_display_name_names_explicit_manager():
    from friday.human.surfaces import DesktopSurface
    surface = DesktopSurface.__new__(DesktopSurface)
    surface._file_manager = "RustyFiles"
    surface.preferred_apps = {"file_manager": "RustyFiles"}
    label = surface.display_name_for(
        "downloads", "open-with:explorer")
    assert "explorer" in label.lower()
    assert "rustyfiles" not in label.lower()
    label = surface.display_name_for(
        "~/Documents/report.pdf", "open-with:wordpad")
    assert "wordpad" in label.lower()
