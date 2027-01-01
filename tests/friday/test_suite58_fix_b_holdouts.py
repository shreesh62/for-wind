"""Suite58 fix-B holdouts (unseen variants).

Regressions from prod21-d, reproduced on aa234bdc:
- The _PREFIX/_ROOT env suffix families dropped named
  toolchain roots a lane keeps deliberately
  (ANDROID_SDK_ROOT, VCPKG_ROOT and kin), exactly like
  VIRTUAL_ENV/SERVER_ADDRESS before their exemptions.
  Generic *_ROOT/*_PREFIX and the exact-blocked
  DOTNET_ROOT/GCC_EXEC_PREFIX/PERL_LOCAL_LIB_ROOT/
  SDKROOT stay blocked.
- The embedded-PE/ELF/Mach-O polyglot detector flagged
  an unparseable executable's own header magic at
  offset 0 when the whole payload was judged, so a
  clean jarvis-daemon.exe was forbidden in dist.  Only
  the own magic at offset 0 is ignored, and only on
  the unparseable whole-payload lane: a later embedded
  executable, a secret, and the media/archive/overlay
  lanes all still fail closed.
Synthetic fixtures only, split literals throughout.
"""
from __future__ import annotations

import importlib.util
import io
import struct
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SECRET = ("pass" + "word" + "="
          + "Synth" + "eticValue67890").encode()


def _installer():
    spec = importlib.util.spec_from_file_location(
        "build_installer_suite58b",
        ROOT / "scripts" / "build_installer.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _pe(size=1024):
    """MZ + PE signature, no optional header: the
    overlay range does not parse, whole payload judged."""
    data = bytearray(size)
    data[0:2] = b"MZ"
    data[0x3C:0x40] = (0x80).to_bytes(4, "little")
    data[0x80:0x84] = b"PE\x00\x00"
    return bytes(data)


def _parseable_pe():
    pe = bytearray(512)
    pe[:2] = b"MZ"
    pe[0x3C:0x40] = (128).to_bytes(4, "little")
    pe[128:132] = b"PE\x00\x00"
    pe[132 + 2:132 + 4] = (1).to_bytes(2, "little")
    pe[132 + 20:132 + 22] = (240).to_bytes(2, "little")
    # PE32+ optional-header magic, one section with
    # no raw data; the image ends at the section
    # table (432) and appended bytes are overlay
    # from their first byte.
    pe[152:154] = (0x20B).to_bytes(2, "little")
    section = 132 + 24 + 240
    pe[section + 20:section + 24] = (432).to_bytes(
        4, "little")
    return bytes(pe[:432])


def _elf64():
    head = bytearray(64)
    head[0:4] = b"\x7fELF"
    head[4] = 2
    head[5] = 1
    head[6] = 1
    struct.pack_into("<H", head, 52, 64)
    return bytes(head)


def _unparseable_elf(size=1024):
    # EI_CLASS 0: the overlay range does not parse.
    return b"\x7fELF" + b"\x00" * (size - 4)


def _unparseable_macho(size=1024):
    # ncmds past the proof bound: does not parse.
    head = struct.pack(
        "<IiiIIII", 0xFEEDFACF, 0x01000007, 3, 6,
        9999, 0, 0) + b"\x00\x00\x00\x00"
    return head + b"\x00" * (size - len(head))


def _unparseable_fat(size=1024):
    head = struct.pack(">II", 0xCAFEBABE, 9999)
    return head + b"\x00" * (size - len(head))


# ------------------------------------------------ env

def test_env_named_toolchain_roots_kept_generic_blocked():
    from friday.bounded_subprocess import scrubbed_env
    keep = [
        "ANDROID_SDK_ROOT", "ANDROID_NDK_ROOT",
        "VCPKG_ROOT", "CONDA_PREFIX",
        "MAMBA_ROOT_PREFIX", "PYENV_ROOT",
        "RBENV_ROOT", "NODENV_ROOT",
        # Neighbours the exemption must not disturb.
        "VIRTUAL_ENV", "SERVER_ADDRESS", "CARGO_HOME",
        "CMAKE_PREFIX_PATH",
        # Separator spellings canonicalise to the
        # named root, like SERVER_ADDRESS spellings.
        "ANDROID.SDK.ROOT",
    ]
    blocked = [
        "FOO_ROOT", "FOO_PREFIX", "BAR_ROOT",
        "BAZ_PREFIX", "FOO.ROOT", "FOO-PREFIX",
        # Exact-blocked toolchain locators stay blocked:
        # the exemption is named, not a family pardon.
        "DOTNET_ROOT", "GCC_EXEC_PREFIX",
        "PERL_LOCAL_LIB_ROOT", "SDKROOT",
        # Near misses are not the named roots.
        "MY_ANDROID_SDK_ROOT", "XCONDA_PREFIX",
        "FAKE_VCPKG_ROOT", "OLD_PYENV_ROOT",
        "ANDROID_SDK_ROOT2", "CONDA_PREFIX2",
        "VCPKG_ROOT2", "NODENV_ROOT2",
    ]
    source = {name: "/tmp/x" for name in keep + blocked}
    source["PATH"] = "/usr/bin"
    env = scrubbed_env(
        source=source, extra_keep=keep + blocked)
    for name in keep:
        assert env.get(name) == "/tmp/x", name
    for name in blocked:
        assert name not in env, name
    # Case spelling of a named root, judged alone
    # (duplicate-case names are one variable and the
    # first spelling wins, prod7-d).
    env = scrubbed_env(
        source={"PATH": "/usr/bin",
                "vcpkg_root": "/tmp/x",
                "foo_root": "/tmp/x"},
        extra_keep=["VCPKG_ROOT", "FOO_ROOT"])
    assert env.get("vcpkg_root") == "/tmp/x"
    assert "foo_root" not in env


# ------------------------------------------------ dist

def test_unparseable_executables_clean_ship(tmp_path):
    bi = _installer()
    cases = [
        ("a.exe", _pe()),
        ("b.exe", _pe() + b"password field required"),
        ("a.so", _unparseable_elf()),
        ("b.so", _unparseable_elf()
         + b"password field required"),
        ("a.dylib", _unparseable_macho()),
        ("b.dylib", _unparseable_fat()),
        ("c.node", _unparseable_elf()),
        ("d.dll", _pe()),
    ]
    for name, data in cases:
        path = tmp_path / name
        path.write_bytes(data)
        assert bi._content_has_secret(path) is False, name
        assert bi._entry_has_secret(
            name, data, 0) is False, name
    # The flag is scoped to the whole-payload lane:
    # the bare media scan still flags the same bytes
    # as an embedded executable polyglot.
    assert bi._media_metadata_has_secret(_pe()) is True
    assert bi._media_metadata_has_secret(
        _unparseable_elf()) is True
    assert bi._media_metadata_has_secret(
        _unparseable_macho()) is True
    assert bi._pe_overlay_bytes_has_secret(_pe()) is False
    assert bi._exec_overlay_bytes_has_secret(
        _unparseable_elf()) is False
    assert bi._exec_overlay_bytes_has_secret(
        _unparseable_macho()) is False


def test_unparseable_executable_later_magic_fails_closed(
        tmp_path):
    bi = _installer()
    cases = [
        # A second executable embedded past offset 0
        # is a polyglot, whatever the own header is.
        ("a.exe", _pe() + _pe()),
        ("b.exe", _pe() + _unparseable_elf()),
        ("c.exe", _pe() + _unparseable_macho()),
        ("a.so", _unparseable_elf() + _unparseable_elf()),
        ("b.so", _unparseable_elf() + _pe()),
        ("c.so", _unparseable_elf()
         + _unparseable_macho()),
        ("a.dylib", _unparseable_macho()
         + _unparseable_macho()),
        ("b.dylib", _unparseable_macho()
         + _unparseable_elf()),
        ("c.dylib", _unparseable_fat() + _pe()),
        # A secret in the whole payload still ships
        # nowhere, own magic or not.
        ("d.exe", _pe() + SECRET),
        ("d.so", _unparseable_elf() + SECRET),
        ("d.dylib", _unparseable_macho() + SECRET),
    ]
    for name, data in cases:
        path = tmp_path / name
        path.write_bytes(data)
        assert bi._content_has_secret(path) is True, name
        assert bi._entry_has_secret(
            name, data, 0) is True, name


def test_media_archive_overlay_lanes_unchanged(tmp_path):
    bi = _installer()
    # Media: an embedded executable in a JPEG, and an
    # executable renamed to a media suffix, fail closed.
    for name, data in [
            ("a.jpg", b"\xff\xd8" + _pe() + b"\xff\xd9"),
            ("b.jpg", b"\xff\xd8" + _unparseable_elf()
             + b"\xff\xd9"),
            ("c.jpg", _pe()),
            ("d.jpg", _unparseable_elf())]:
        path = tmp_path / name
        path.write_bytes(data)
        assert bi._content_has_secret(path) is True, name
    # Overlay: a parseable image's appended executable
    # is overlay payload, judged without the own flag
    # even at the overlay piece's offset 0.
    for name, data in [
            ("a.exe", _parseable_pe() + _pe()),
            ("b.exe", _parseable_pe()
             + _unparseable_elf()),
            ("a.so", _elf64() + _unparseable_elf()),
            ("b.so", _elf64() + _pe())]:
        path = tmp_path / name
        path.write_bytes(data)
        assert bi._content_has_secret(path) is True, name
        assert bi._entry_has_secret(
            name, data, 0) is True, name
    # Archive: a clean unparseable executable entry
    # ships; an entry carrying a second executable or
    # a media polyglot does not.
    def bundle(entries):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            for entry_name, entry_data in entries:
                zf.writestr(entry_name, entry_data)
        return buf.getvalue()

    path = tmp_path / "clean.zip"
    path.write_bytes(bundle([
        ("tool.exe", _pe()), ("lib.so",
                               _unparseable_elf())]))
    assert bi._content_has_secret(path) is False
    path = tmp_path / "dirty.zip"
    path.write_bytes(bundle([("tool.exe", _pe() + _pe())]))
    assert bi._content_has_secret(path) is True
    path = tmp_path / "media.zip"
    path.write_bytes(bundle([
        ("pic.jpg", b"\xff\xd8" + _pe() + b"\xff\xd9")]))
    assert bi._content_has_secret(path) is True


def test_unparseable_executable_streamed_lane(tmp_path):
    bi = _installer()
    # Past the in-memory bound the streamed whole-file
    # lane judges the payload; own magic at offset 0
    # ships, a later embedded executable fails closed.
    path = tmp_path / "big.exe"
    path.write_bytes(_pe() + b"\x00" * 4_100_000)
    assert bi._content_has_secret(path) is False
    path.write_bytes(
        _pe() + b"\x00" * 1_200_000 + _pe())
    assert bi._pe_overlay_file_has_secret(path) is True
    path = tmp_path / "big.so"
    path.write_bytes(
        _unparseable_elf() + b"\x00" * 1_200_000)
    assert bi._exec_overlay_file_has_secret(path) is False
    path.write_bytes(
        _unparseable_elf() + b"\x00" * 1_200_000
        + _unparseable_elf())
    assert bi._exec_overlay_file_has_secret(path) is True
