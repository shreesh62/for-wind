"""crazy75 files round 2 holdouts (unseen neighbours of
files25/fileops55/crazy54).

Base gaps probed on 3ed09228: no properties/compress/empty-
folder lane exists ("show properties of report.pdf" planned an
app named "properties of report.pdf"); "open Documents/
report.pdf in word" planned target "/report.pdf" with the
chosen app silently dropped, "~/... in word" dropped the app
too, "open report.pdf with chrome" planned an app named the
whole phrase, "open the recent file" planned an app named
"recent file"; "move report.pdf to usb drive" planned a move
into a sibling folder literally named "usb drive"; folder-copy
cancel left the partial tree; copy ENOSPC/locked errors lost
their identity; extension-change rename warned nobody; recent
files listed partial downloads as ordinary files; duplicate
hashing had no per-file bound. Tmp/fakes only, recycle fake.
"""
from __future__ import annotations

import errno
import json
import os
import stat as stat_mod
import zipfile
from unittest import mock

import pytest

from friday.human import file_mutation, file_ops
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


def props(*a, **k):
    return file_ops.file_properties(*a, **k)


def compress(*a, **k):
    return file_ops.compress_archive(*a, **k)


# -- properties: exact identity --------------------------------------

def test_properties_file_exact_size_date_type(home):
    p = doc(home, "report.pdf", b"x" * 1234)
    os.utime(p, (1_700_000_000, 1_700_000_000))
    out = props("Documents/report.pdf", home=home)
    assert out["path"] == "~/Documents/report.pdf"
    assert out["kind"] == "file" and out["size"] == 1234
    assert out["extension"] == ".pdf"
    assert out["mtime"] == 1_700_000_000
    assert out["modified_iso"].endswith("Z")
    assert "2023-11-14" in out["modified_iso"]
    assert out["readonly"] is False and out["hidden"] is False
    assert out["is_shortcut"] is False
    assert out["partial"] is False
    # No Windows attribute word on this platform: placeholder
    # state is unknown, never a fabricated False.
    assert out["cloud_placeholder"] in (False, "unknown")
    if not hasattr(p.stat(), "st_file_attributes"):
        assert out["cloud_placeholder"] == "unknown"
        assert out["system"] == "unknown"


def test_properties_bare_name_unique_and_ambiguous(home):
    doc(home, "only.pdf", "a")
    assert props("only.pdf", home=home)["path"] == \
        "~/Documents/only.pdf"
    doc(home, "twin.pdf", "a")
    (home / "Downloads" / "twin.pdf").write_text("b", encoding="utf-8")
    with pytest.raises(FileOpsError):
        props("twin.pdf", home=home)
    with pytest.raises(FileOpsError):
        props("missing.pdf", home=home)


def test_properties_folder_counts_exact_and_root_allowed(home):
    doc(home, "Proj/a.txt", "12345")
    doc(home, "Proj/sub/b.txt", "123")
    (home / "Documents" / "Proj" / "empty").mkdir()
    out = props("Documents/Proj", home=home)
    assert out["kind"] == "folder" and out["size"] == 8
    assert out["files"] == 2 and out["folders"] == 2
    assert out["complete"] is True
    root = props("Documents", home=home)
    assert root["kind"] == "folder" and root["path"] == \
        "~/Documents"


def test_properties_folder_symlink_not_followed_incomplete(home,
                                                          tmp_path):
    doc(home, "Proj/a.txt", "12345")
    outside = tmp_path / "outside.bin"
    outside.write_bytes(b"y" * 999)
    os.symlink(outside, home / "Documents/Proj/link.bin")
    out = props("Documents/Proj", home=home)
    assert out["size"] == 5  # target bytes never claimed
    assert out["skipped"]["symlink"] == 1
    assert out["complete"] is False


def test_properties_folder_truncated_is_incomplete(home):
    for i in range(6):
        doc(home, f"Proj/f{i}.txt", "x")
    out = props("Documents/Proj", home=home, max_entries=3)
    assert out["truncated"] is True
    assert out["complete"] is False


def test_properties_shortcut_identity_not_target(home):
    doc(home, "Report.lnk", b"L" * 400)
    out = props("Documents/Report.lnk", home=home)
    assert out["is_shortcut"] is True
    assert out["size"] == 400  # the shortcut's own bytes
    assert out["target_resolved"] is False
    assert "shortcut" in out["note"].lower()


def test_properties_hidden_readonly_partial(home):
    p = doc(home, ".hidden.txt", "x")
    p.chmod(0o444)
    out = props("Documents/.hidden.txt", home=home)
    assert out["hidden"] is True and out["readonly"] is True
    doc(home, "movie.mp4.crdownload", "partial")
    out = props("Documents/movie.mp4.crdownload", home=home)
    assert out["partial"] is True


def test_properties_refusals_secret_link_outside_drive(home,
                                                       tmp_path):
    doc(home, ".env", "SECRET=1")
    with pytest.raises(FileOpsError):
        props("Documents/.env", home=home)
    real = doc(home, "real.txt", "x")
    os.symlink(real, home / "Documents/link.txt")
    with pytest.raises(FileOpsError):
        props("Documents/link.txt", home=home)
    outside = tmp_path / "outside.txt"
    outside.write_text("x", encoding="utf-8")
    with pytest.raises(FileOpsError):
        props(str(outside), home=home)
    with pytest.raises(FileOpsError):
        props("E:/backup/report.pdf", home=home)
    with pytest.raises(FileOpsError):
        props("\\\\server\\share\\report.pdf", home=home)


def test_properties_unicode_emoji_and_long_name(home):
    name = "रिपोर्ट 📄 final.pdf"
    doc(home, name, "data")
    out = props(f"Documents/{name}", home=home)
    assert out["name"] == name and out["size"] == 4
    long_name = "a" * 200 + ".txt"
    doc(home, long_name, "x")
    assert props(f"Documents/{long_name}",
                 home=home)["name"] == long_name
    with pytest.raises(FileOpsError):
        props("Documents/" + "b" * 260 + ".txt", home=home)


def test_windows_attr_flags_pure():
    flags = file_ops._windows_attr_flags(
        0x1 | 0x2 | 0x4 | 0x1000 | 0x400000)
    assert flags == {"readonly": True, "hidden": True,
                     "system": True, "cloud_placeholder": True}
    assert file_ops._windows_attr_flags(0x20) == {
        "readonly": False, "hidden": False, "system": False,
        "cloud_placeholder": False}
    assert file_ops._windows_attr_flags(None)["hidden"] == \
        "unknown"


# -- compress ---------------------------------------------------------

def test_compress_file_happy_verified_source_kept(home):
    src = doc(home, "report.pdf", b"hello world")
    out = compress("Documents/report.pdf", home=home)
    assert out["verified"] is True
    assert out["dest"] == "~/Documents/report.zip"
    assert out["members"] == ["report.pdf"]
    assert out["bytes"] == 11
    archive = home / "Documents/report.zip"
    assert out["archive_bytes"] == archive.stat().st_size
    with zipfile.ZipFile(archive) as z:
        assert z.testzip() is None
        assert z.read("report.pdf") == b"hello world"
    assert src.read_bytes() == b"hello world"


def test_compress_folder_nested_and_empty_folder_named(home):
    doc(home, "Proj/a.txt", "aa")
    doc(home, "Proj/sub/b.txt", "bbb")
    (home / "Documents/Proj/hollow").mkdir()
    out = compress("Documents/Proj", "Downloads/proj.zip",
                   home=home)
    assert out["members"] == ["Proj/a.txt", "Proj/sub/b.txt"]
    assert out["empty_folders"] == ["Proj/hollow"]
    assert out["bytes"] == 5
    # Round-trip through the extract lane: content identity.
    back = file_ops.extract_archive(
        "Downloads/proj.zip", "Documents/back", home=home)
    assert back["verified"] is True
    assert (home / "Documents/back/Proj/sub/b.txt") \
        .read_text(encoding="utf-8") == "bbb"


def test_compress_dest_collisions_refused_victim_kept(home):
    doc(home, "report.pdf", "x")
    victim = doc(home, "report.zip", "victim")
    with pytest.raises(FileOpsError):
        compress("Documents/report.pdf", home=home)
    assert victim.read_text(encoding="utf-8") == "victim"
    with pytest.raises(FileOpsError):
        compress("Documents/report.pdf", "Documents/out.rar",
                 home=home)
    assert not (home / "Documents/out.rar").exists()
    doc(home, "Proj/a.txt", "x")
    with pytest.raises(FileOpsError):
        compress("Documents/Proj", "Documents/Proj/inside.zip",
                 home=home)
    assert not (home / "Documents/Proj/inside.zip").exists()


def test_compress_secret_link_special_twin_refused(home):
    doc(home, "Proj/.env", "SECRET=1")
    with pytest.raises(FileOpsError):
        compress("Documents/Proj", "Downloads/p.zip", home=home)
    assert not (home / "Downloads/p.zip").exists()
    (home / "Documents/Proj/.env").unlink()
    real = doc(home, "real.txt", "x")
    os.symlink(real, home / "Documents/Proj/link.txt")
    with pytest.raises(FileOpsError):
        compress("Documents/Proj", "Downloads/p.zip", home=home)
    assert not (home / "Downloads/p.zip").exists()
    (home / "Documents/Proj/link.txt").unlink()
    doc(home, "Proj/A.txt", "1")
    doc(home, "Proj/a.txt", "2")
    if len([p for p in (home / "Documents/Proj").iterdir()
            if p.name.lower() == "a.txt"]) < 2:
        pytest.skip("case-insensitive filesystem cannot "
                    "hold case twins")
    with pytest.raises(FileOpsError):
        compress("Documents/Proj", "Downloads/p.zip", home=home)
    assert not (home / "Downloads/p.zip").exists()


def test_compress_caps_and_empty_refused_before_write(home):
    doc(home, "big.bin", b"x" * 100)
    with pytest.raises(FileOpsError):
        compress("Documents/big.bin", home=home,
                 max_total_bytes=10)
    assert not (home / "Documents/big.zip").exists()
    doc(home, "Proj/a.txt", "x")
    doc(home, "Proj/b.txt", "y")
    with pytest.raises(FileOpsError):
        compress("Documents/Proj", "Downloads/p.zip", home=home,
                 max_members=1)
    assert not (home / "Downloads/p.zip").exists()
    (home / "Documents/Hollow").mkdir()
    with pytest.raises(FileOpsError):
        compress("Documents/Hollow", home=home)
    assert not (home / "Documents/Hollow.zip").exists()


def test_compress_unicode_and_rezip_archive(home):
    doc(home, "गाणं 🎵.mp3", b"audio")
    out = compress("Documents/गाणं 🎵.mp3", home=home)
    assert out["members"] == ["गाणं 🎵.mp3"]
    again = compress("Documents/गाणं 🎵.zip",
                     "Downloads/again.zip", home=home)
    assert again["verified"] is True


@pytest.mark.parametrize("exc,word", [
    (KeyboardInterrupt(), None),
    (OSError(errno.ENOSPC, "full"), "full"),
    (PermissionError(errno.EACCES, "locked"), "locked"),
])
def test_compress_failure_partial_removed_source_kept(
        home, exc, word):
    src = doc(home, "report.pdf", b"data")
    with mock.patch.object(zipfile.ZipFile, "open",
                           side_effect=exc):
        with pytest.raises(
                KeyboardInterrupt if word is None
                else FileOpsError) as caught:
            compress("Documents/report.pdf", home=home)
    if word:
        assert word in str(caught.value).lower()
    assert not (home / "Documents/report.zip").exists()
    assert src.read_bytes() == b"data"


# -- empty-folder cleanup: preview then gated apply -------------------

def preview_empty(*a, **k):
    return file_ops.preview_empty_folders(*a, **k)


def test_empty_preview_nested_chain_root_kept(home):
    base = home / "Downloads"
    (base / "a/b/c").mkdir(parents=True)
    (base / "solo").mkdir()
    (base / "full").mkdir()
    (base / "full/x.txt").write_text("x", encoding="utf-8")
    plan = preview_empty("Downloads", home=home)
    assert sorted(plan.folders) == [
        "~/Downloads/a", "~/Downloads/a/b",
        "~/Downloads/a/b/c", "~/Downloads/solo"]
    assert "~/Downloads" not in plan.folders
    assert (base / "a/b/c").is_dir()  # preview changes nothing
    assert plan.complete is True


def test_empty_apply_recycles_deepest_first_verified(home):
    base = home / "Downloads"
    (base / "a/b").mkdir(parents=True)
    (base / "full").mkdir()
    (base / "full/x.txt").write_text("x", encoding="utf-8")
    plan = preview_empty("Downloads", home=home)
    recycled = []

    def fake_recycle(path):
        recycled.append(path)
        path.rmdir()

    out = file_ops.apply_empty_cleanup(
        plan, confirmed=True, recycle=fake_recycle)
    assert out["verified"] is True and out["recycled"] == 2
    assert [p.name for p in recycled] == ["b", "a"]
    assert not (base / "a").exists()
    assert (base / "full/x.txt").exists() and base.is_dir()


def test_empty_apply_gating_stale_and_tamper(home):
    base = home / "Downloads"
    (base / "a").mkdir()
    plan = preview_empty("Downloads", home=home)
    calls = []
    with pytest.raises(FileOpsError):
        file_ops.apply_empty_cleanup(
            plan, confirmed=False,
            recycle=lambda p: calls.append(p))
    assert calls == [] and (base / "a").is_dir()
    # Gained a file since preview: nothing is recycled.
    (base / "a/new.txt").write_text("x", encoding="utf-8")
    with pytest.raises(FileOpsError):
        file_ops.apply_empty_cleanup(
            plan, confirmed=True,
            recycle=lambda p: calls.append(p))
    assert calls == [] and (base / "a/new.txt").exists()
    (base / "a/new.txt").unlink()
    tampered = file_ops.EmptyCleanupPlan(
        root=plan.root, entries=plan.entries, token="0" * 64,
        complete=True, skipped=plan.skipped)
    with pytest.raises(FileOpsError):
        file_ops.apply_empty_cleanup(
            tampered, confirmed=True,
            recycle=lambda p: calls.append(p))
    assert calls == []


def test_empty_hidden_link_secret_make_nonempty(home):
    base = home / "Downloads"
    (base / "h").mkdir()
    (base / "h/.hidden").write_text("x", encoding="utf-8")
    (base / "l").mkdir()
    os.symlink(base / "h", base / "l/link")
    (base / "linkdir").symlink_to(base / "h",
                                  target_is_directory=True)
    plan = preview_empty("Downloads", home=home)
    assert plan.folders == []
    assert plan.skipped["symlink"] >= 1


def test_empty_partial_recycle_failure_honest(home):
    base = home / "Downloads"
    (base / "a").mkdir()
    (base / "b").mkdir()
    plan = preview_empty("Downloads", home=home)
    done = []

    def flaky(path):
        if done:
            raise FileOpsError("recycle refused")
        done.append(path)
        path.rmdir()

    with pytest.raises(FileOpsError) as caught:
        file_ops.apply_empty_cleanup(
            plan, confirmed=True, recycle=flaky)
    assert "1 of 2" in str(caught.value)
    assert len(done) == 1
    assert sum((base / n).exists() for n in ("a", "b")) == 1


def test_empty_preview_empty_root_and_apply_empty(home):
    plan = preview_empty("Downloads", home=home)
    assert plan.folders == []
    with pytest.raises(FileOpsError):
        file_ops.apply_empty_cleanup(
            plan, confirmed=True, recycle=lambda p: None)
    assert (home / "Downloads").is_dir()


# -- existing lanes: honesty fixes ------------------------------------

def test_extract_encrypted_member_password_human_lane(home):
    archive = home / "Downloads/locked.zip"
    with zipfile.ZipFile(archive, "w") as z:
        z.writestr("a.txt", "secret-ish")
    data = bytearray(archive.read_bytes())
    central = data.find(b"PK\x01\x02")
    assert central > 0
    data[central + 8] |= 0x1  # encrypted flag, central header
    archive.write_bytes(bytes(data))
    with pytest.raises(FileOpsError) as caught:
        file_ops.extract_archive(
            "Downloads/locked.zip", "Documents/out", home=home)
    text = str(caught.value).lower()
    assert "password" in text
    assert not (home / "Documents/out").exists()


def test_extract_emoji_member_and_ads_trailing_refused(home):
    archive = home / "Downloads/e.zip"
    with zipfile.ZipFile(archive, "w") as z:
        z.writestr("फोटो 📷.txt", "pic")
    out = file_ops.extract_archive(
        "Downloads/e.zip", "Documents/out", home=home)
    assert out["extracted"] == ["फोटो 📷.txt"]
    for member in ("a.txt:stream", "a.txt ", "CON.txt"):
        bad = home / "Downloads/bad.zip"
        with zipfile.ZipFile(bad, "w") as z:
            z.writestr(member, "x")
        with pytest.raises(FileOpsError):
            file_ops.extract_archive(
                "Downloads/bad.zip", "Documents/out2", home=home)
        assert not (home / "Documents/out2").exists()


def test_recent_partial_hidden_and_same_name_identity(home):
    a = doc(home, "same.txt", "a")
    b = home / "Downloads/same.txt"
    b.write_text("b", encoding="utf-8")
    part = home / "Downloads/movie.mp4.part"
    part.write_text("p", encoding="utf-8")
    hidden = doc(home, ".hidden.txt", "h")
    base = 1_700_000_000
    for i, p in enumerate((a, b, part, hidden)):
        os.utime(p, (base + i, base + i))
    out = file_ops.recent_files("home", home=home, limit=10)
    rows = {r["path"]: r for r in out["files"]}
    assert "~/Documents/same.txt" in rows
    assert "~/Downloads/same.txt" in rows
    assert rows["~/Downloads/movie.mp4.part"]["partial"] is True
    assert rows["~/Documents/same.txt"]["partial"] is False
    assert rows["~/Documents/.hidden.txt"]["hidden"] is True


def test_duplicates_huge_file_bounded_incomplete(home):
    doc(home, "a.bin", b"x" * 100)
    doc(home, "b.bin", b"x" * 100)
    out = file_ops.find_duplicates(
        "Documents", home=home, max_file_bytes=10)
    assert out["groups"] == []
    assert out["skipped"]["too_large"] == 2
    assert out["complete"] is False


def test_folder_copy_cancel_removes_partial(home):
    doc(home, "Proj/a.txt", "x")
    with mock.patch.object(
            file_mutation.shutil, "copytree",
            side_effect=KeyboardInterrupt):
        with pytest.raises(KeyboardInterrupt):
            file_mutation.mutate_file(
                "copy", "Documents/Proj", "Downloads",
                home=home)
    assert not (home / "Downloads/Proj").exists()
    assert (home / "Documents/Proj/a.txt").exists()


def test_copy_disk_full_and_locked_identity(home):
    doc(home, "a.txt", "data")
    with mock.patch.object(
            file_mutation.shutil, "copyfileobj",
            side_effect=OSError(errno.ENOSPC, "full")):
        with pytest.raises(file_mutation.FileMutationError) \
                as caught:
            file_mutation.mutate_file(
                "copy", "Documents/a.txt", "Downloads",
                home=home)
    assert "full" in str(caught.value).lower()
    assert not (home / "Downloads/a.txt").exists()
    with mock.patch.object(
            file_mutation, "_rename_noreplace",
            side_effect=PermissionError(errno.EACCES, "busy")):
        with pytest.raises(file_mutation.FileMutationError) \
                as caught:
            file_mutation.mutate_file(
                "rename", "Documents/a.txt", "b.txt", home=home)
    text = str(caught.value).lower()
    assert "in use" in text or "locked" in text
    assert (home / "Documents/a.txt").exists()


def test_rename_extension_change_warns_content_same(home):
    doc(home, "report.txt", "plain")
    out = file_mutation.mutate_file(
        "rename", "Documents/report.txt", "report.pdf",
        home=home)
    assert "extension changed" in out
    assert ".txt" in out and ".pdf" in out
    assert (home / "Documents/report.pdf").read_text(encoding="utf-8") == "plain"
    out = file_mutation.mutate_file(
        "rename", "Documents/report.pdf", "summary.pdf",
        home=home)
    assert "extension changed" not in out
    out = file_mutation.mutate_file(
        "rename", "Documents/summary.pdf", "summary", home=home)
    assert "extension changed" in out


def test_copy_readonly_preserved_and_move_readonly(home):
    src = doc(home, "locked.txt", "x")
    src.chmod(0o444)
    file_mutation.mutate_file(
        "copy", "Documents/locked.txt", "Downloads", home=home)
    mode = (home / "Downloads/locked.txt").stat().st_mode
    assert not mode & stat_mod.S_IWUSR
    file_mutation.mutate_file(
        "move", "Documents/locked.txt", "Desktop", home=home)
    assert (home / "Desktop/locked.txt").exists()
    assert not src.exists()


def test_copy_to_drive_path_confinement_refusal(home):
    doc(home, "a.txt", "x")
    with pytest.raises(file_mutation.FileMutationError):
        file_mutation.mutate_file(
            "copy", "Documents/a.txt", "E:/backup", home=home)
    assert (home / "Documents/a.txt").exists()


# -- planner shapes ----------------------------------------------------

def plan(text):
    from friday.brain.planner import GoalPlanner
    return GoalPlanner().heuristic_plan(text)


def one(text):
    p = plan(text)
    assert p is not None, text
    assert len(p.steps) == 1, (text, p.steps)
    return p.steps[0]


def no_action(text, actions):
    p = plan(text)
    assert p is None or all(
        s.action not in actions for s in p.steps), (text, p)


@pytest.mark.parametrize("text,target", [
    ("show properties of report.pdf", "report.pdf"),
    ("what is the size of Documents/report.pdf",
     "Documents/report.pdf"),
    ("how big is report.pdf", "report.pdf"),
    ("when was report.pdf modified", "report.pdf"),
    ("is report.pdf read only", "report.pdf"),
    ("report.pdf ka size kitna hai", "report.pdf"),
    ("report.pdf chi size kiti ahe", "report.pdf"),
    ("Documents/report.pdf ke properties dikhao",
     "Documents/report.pdf"),
    ("how big is Documents", "Documents"),
    ("show properties of Downloads folder", "Downloads"),
])
def test_properties_shapes(text, target):
    step = one(text)
    assert step.action == "file_properties"
    assert step.target == target


@pytest.mark.parametrize("text", [
    "how much disk space is free",
    "show properties of chrome",
    "properties of the house",
])
def test_properties_neighbours_not_stolen(text):
    no_action(text, {"file_properties"})


@pytest.mark.parametrize("text,src,dest", [
    ("compress Documents/Reports", "Documents/Reports", ""),
    ("zip report.pdf", "report.pdf", ""),
    ("zip Documents/report.pdf to Downloads/report.zip",
     "Documents/report.pdf", "Downloads/report.zip"),
    ("report.pdf zip karo", "report.pdf", ""),
    ("Documents/Reports compress kara", "Documents/Reports", ""),
])
def test_compress_shapes(text, src, dest):
    step = one(text)
    assert step.action == "compress_archive"
    assert step.target == src
    spec = json.loads(step.text) if step.text else {}
    assert spec.get("dest", "") == dest


@pytest.mark.parametrize("text", [
    "zip report.pdf with password hunter2",
    "compress report.pdf with a password",
    "encrypt report.pdf",
    "compress report.pdf and send it to mom",
    "zip code 110001",
    "open compressor",
])
def test_compress_refusals_not_silently_plain(text):
    no_action(text, {"compress_archive"})


@pytest.mark.parametrize("text,root", [
    ("delete empty folders in Downloads", "Downloads"),
    ("clean up empty folders in Documents", "Documents"),
    ("Downloads me khali folders delete karo", "Downloads"),
    ("Documents madhle rikame folders kadha", "Documents"),
])
def test_empty_cleanup_preview_shapes(text, root):
    step = one(text)
    assert step.action == "preview_empty_folders"
    assert step.target == root


def test_empty_cleanup_confirm_and_refusals():
    step = one("confirm empty folder cleanup")
    assert step.action == "confirm_empty_cleanup"
    for text in ("delete empty folders",
                 "empty the recycle bin",
                 "recycle bin khali karo",
                 "restore report.txt from recycle bin",
                 "recycle bin se report.txt wapas lao",
                 "report.txt restore karo",
                 "undo the delete"):
        no_action(text, {"preview_empty_folders",
                         "confirm_empty_cleanup",
                         "delete_file", "key"})


@pytest.mark.parametrize("text,target,app", [
    ("open Documents/report.pdf in word",
     "~/Documents/report.pdf", "word"),
    ("open Documents/report.pdf with wordpad",
     "~/Documents/report.pdf", "wordpad"),
    ("open ~/Documents/notes.txt in notepad",
     "~/Documents/notes.txt", "notepad"),
    ("open report.pdf with chrome", "report.pdf", "chrome"),
    ("open Documents/notes.txt in visual studio code",
     "~/Documents/notes.txt", "visual studio code"),
    ("Documents/report.pdf word me kholo",
     "~/Documents/report.pdf", "word"),
])
def test_open_with_chosen_app_identity(text, target, app):
    step = one(text)
    assert step.action == "open"
    assert step.target == target
    assert step.text == f"open-with:{app}"


def test_open_default_path_identity_no_app_invented():
    for text, target in (
            ("open Documents/report.pdf",
             "~/Documents/report.pdf"),
            ("Documents/report.pdf kholo",
             "~/Documents/report.pdf"),
            ("open ~/Documents/report.pdf",
             "~/Documents/report.pdf")):
        step = one(text)
        assert step.action == "open"
        assert step.target == target
        assert step.text == ""


@pytest.mark.parametrize("text", [
    "open the recent file",
    "open the latest download",
    "open the downloaded file",
])
def test_open_recent_identity_unknown_not_app(text):
    p = plan(text)
    assert p is None or all(
        s.target not in ("recent file", "latest download",
                         "downloaded file")
        for s in p.steps), (text, p)


@pytest.mark.parametrize("text", [
    "send report.pdf to mom on whatsapp",
    "mom ko report.pdf bhejo",
    "mom la report.pdf pathav",
    "report.pdf bhejo",
    "attach report.pdf and send it to mom",
    "whatsapp par report.pdf attach karke mom ko bhejo",
])
def test_attach_send_shapes_never_text_only(text):
    p = plan(text)
    assert p is None or not p.steps, (text, p)


@pytest.mark.parametrize("text", [
    "copy report.pdf to usb drive",
    "copy report.pdf to pendrive",
    "move report.pdf to external drive",
    "move report.pdf to D drive",
    "report.pdf pendrive me copy karo",
])
def test_external_drive_dest_not_sibling_folder(text):
    no_action(text, {"copy_file", "move_file"})


def test_copy_neighbour_still_plans():
    step = one("copy report.pdf to Documents")
    assert step.action == "copy_file"


# -- executor / gate / model / surface wiring --------------------------

class FakeSurface:
    name = "desktop"

    def __init__(self, results):
        self.results = results
        self.calls = []

    def observe(self):
        from friday.human.perception import Observation
        return Observation("desktop")

    def file_operation(self, op, **kwargs):
        self.calls.append((op, kwargs))
        result = self.results[op]
        if isinstance(result, Exception):
            raise result
        return result


def run_op(tmp_path, surface, steps, preapproved=False):
    from friday.human.executor import HumanOperator
    from friday.human.routines import RoutineStore
    from friday.profile import Profile, ProfileGate
    profile = Profile(user_name="Test",
                      autonomy_preset="limitless")
    op = HumanOperator(surface, ProfileGate(profile),
                       routines=RoutineStore(tmp_path),
                       pace_seconds=0, sleeper=lambda s: None)
    return op.run("file task", "files", steps,
                  preapproved=preapproved)


def rstep(action, target="", text=""):
    from friday.human.routines import RoutineStep
    return RoutineStep(action, target, text=text)


def test_executor_new_lanes_dispatch_and_evidence(tmp_path):
    plan_obj = object()
    surface = FakeSurface({
        "file_properties": {
            "path": "~/Documents/report.pdf", "name": "report.pdf",
            "kind": "file", "size": 1234, "human_size": "1.2 KiB",
            "extension": ".pdf", "mtime": 1.0,
            "modified_iso": "2023-11-14T22:13:20Z",
            "readonly": False, "hidden": False,
            "system": "unknown", "cloud_placeholder": "unknown",
            "is_shortcut": False, "partial": False,
            "complete": True},
        "compress_archive": {
            "dest": "~/Documents/report.zip",
            "members": ["report.pdf"], "files": 1, "bytes": 11,
            "archive_bytes": 120, "empty_folders": [],
            "verified": True},
        "preview_empty_folders": {
            "root": "~/Downloads", "folders": ["~/Downloads/a"],
            "token": "t", "complete": True, "skipped": {},
            "plan": plan_obj},
        "apply_empty_cleanup": {
            "recycled": 1, "folders": ["~/Downloads/a"],
            "verified": True},
    })
    steps = [
        rstep("file_properties", "Documents/report.pdf"),
        rstep("compress_archive", "Documents/report.pdf"),
        rstep("preview_empty_folders", "Downloads"),
        rstep("confirm_empty_cleanup", "Downloads"),
    ]
    # Confirm without approval: gate stops it, apply never runs.
    result = run_op(tmp_path, surface, steps)
    assert result.ok is False
    assert [c[0] for c in surface.calls] == [
        "file_properties", "compress_archive",
        "preview_empty_folders"]
    assert "1234" in result.steps[0].evidence
    assert "nothing" in result.steps[2].evidence.lower()
    surface.calls.clear()
    result = run_op(tmp_path, surface, steps, preapproved=True)
    assert result.ok is True, result
    assert surface.calls[-1] == ("apply_empty_cleanup", {
        "plan": plan_obj, "confirmed": True})


def test_executor_bad_specs_refused_before_surface(tmp_path):
    surface = FakeSurface({})
    for action, target, text in (
            ("compress_archive", "report.pdf",
             json.dumps({"password": "hunter2"})),
            ("compress_archive", "report.pdf",
             json.dumps({"dest": "out.rar"})),
            ("file_properties", "report.pdf",
             json.dumps({"evil": 1})),
            ("preview_empty_folders", "Downloads",
             json.dumps({"recursive": True}))):
        result = run_op(tmp_path, surface,
                        [rstep(action, target, text)])
        assert result.ok is False, (action, text)
    assert surface.calls == []


def test_gate_new_lanes_classification():
    from friday.safety.frozen_gates import (
        PlannedAction, classify_v13)
    for action in ("file_properties", "compress_archive",
                   "preview_empty_folders"):
        result = classify_v13(PlannedAction(
            verb=action, target="Downloads", kind="file"))
        assert result.allowed is True, (action, result)
    result = classify_v13(PlannedAction(
        verb="confirm_empty_cleanup", target="Downloads",
        kind="file"))
    assert result.allowed is False


def test_model_steps_new_lanes_validated():
    from friday.brain.planner import GoalPlanner
    steps, _ = GoalPlanner._parse(json.dumps({"steps": [
        {"action": "file_properties",
         "target": "Documents/report.pdf"},
        {"action": "compress_archive",
         "target": "Documents/report.pdf",
         "text": json.dumps({"dest": "Downloads/r.zip"})},
        {"action": "compress_archive", "target": "x.pdf",
         "text": json.dumps({"password": "hunter2"})},
        {"action": "confirm_empty_cleanup",
         "target": "Downloads",
         "text": json.dumps({"confirmed": True})},
    ]}))
    assert [s.action for s in steps] == [
        "file_properties", "compress_archive"]


def test_surface_dispatch_new_ops_and_stash(home, monkeypatch):
    from friday.human import surfaces
    doc(home, "report.pdf", "data")
    (home / "Downloads/a").mkdir()
    monkeypatch.setattr(
        "friday.human.file_ops.Path.home",
        classmethod(lambda cls: home))
    monkeypatch.setattr(
        "friday.human.file_mutation.Path.home",
        classmethod(lambda cls: home))
    surface = surfaces.DesktopSurface.__new__(
        surfaces.DesktopSurface)
    surface._cancel_check = None
    out = surface.file_operation(
        "file_properties", source="Documents/report.pdf")
    assert out["size"] == 4
    out = surface.file_operation(
        "compress_archive", source="Documents/report.pdf",
        dest="")
    assert out["verified"] is True
    out = surface.file_operation(
        "preview_empty_folders", root="Downloads")
    assert out["folders"] == ["~/Downloads/a"]
    # Apply through the stash needs the real recycle backend;
    # off Windows it must refuse honestly, folder kept.
    import sys
    if sys.platform != "win32":
        with pytest.raises(Exception):
            surface.file_operation(
                "apply_empty_cleanup", plan=None, confirmed=True)
        assert (home / "Downloads/a").is_dir()


def test_surface_open_with_exact_app_not_default():
    from friday.human.surfaces import (
        DesktopSurface, SurfaceUnavailable)
    from friday.windows.app_launch import LaunchSpec
    surface = DesktopSurface.__new__(DesktopSurface)
    surface._file_manager = ""
    surface.preferred_apps = {}
    seen = []

    def resolver(name):
        seen.append(name)
        if name == "word":
            return LaunchSpec("Microsoft Word", "WINWORD.EXE",
                              "exe")
        if name == "wordpad":
            return LaunchSpec("WordPad", "wordpad.exe", "exe")
        raise LookupError(name)

    surface._app_resolver = resolver
    spec = LaunchSpec("report.pdf", "~/Documents/report.pdf",
                      "path")
    out_spec, target, argument, approved, _strict = \
        surface._launch_plan(spec, "open-with:wordpad")
    assert seen == ["wordpad"]  # exact, never Word-the-similar
    assert target == "wordpad.exe"
    assert argument == "~/Documents/report.pdf"
    assert "WordPad" in out_spec.name
    with pytest.raises(SurfaceUnavailable):
        surface._launch_plan(spec, "open-with:nosuchapp")
    with pytest.raises(SurfaceUnavailable):
        surface._launch_plan(spec, "open-with:word; rm -rf")
