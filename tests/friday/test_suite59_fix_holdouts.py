"""Suite59 fix holdouts (unseen shapes).

- Installer: ``a.oci`` leaf spelling was missed because
  ``.oci`` existed only as a top-dir entry, not in the
  forbidden-suffix tuple its sibling prod21 stems are in.
- Shell launch: ``?`` refused everywhere broke every
  http/https query-string launch; it stays a refused
  wildcard in local paths, and other metacharacters stay
  refused in URLs too.
"""
import importlib.util
import pathlib

import pytest

from friday.errors import SurfaceUnavailable
from friday.windows.shell import validate_launch_target

ROOT = pathlib.Path(__file__).resolve().parents[2]


def _installer():
    spec = importlib.util.spec_from_file_location(
        "build_installer_suite59",
        ROOT / "scripts" / "build_installer.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_oci_leaf_spellings_forbidden():
    bi = _installer()
    for parts in (("a.oci",), ("x", "y.oci"),
                  ("oci.txt",), ("oci",),
                  (".oci", "config")):
        assert bi._forbidden_shipped(parts), parts


def test_oci_lookalikes_stay_payload():
    bi = _installer()
    for parts in (("ocio.txt",), ("oracle.txt",),
                  ("a.ocio",), ("social.txt",)):
        assert not bi._forbidden_shipped(parts), parts


def test_https_query_and_fragment_allowed():
    for url in ("https://example.com/?q=jarvis&lang=en",
                "http://example.com/path?a=1&b=2#frag",
                "https://example.com/search?q=a+b"):
        assert validate_launch_target(url) == url


def test_query_metacharacters_still_refused():
    for url in ("https://example.com/?q=<x>",
                "https://example.com/?q=a|b",
                "https://example.com/?q=`x`",
                'https://example.com/?q="x"',
                "https://example.com/?q=a*b"):
        with pytest.raises(SurfaceUnavailable):
            validate_launch_target(url)


def test_local_wildcard_question_still_refused():
    for target in ("notes?.txt", r"C:\Users\x\file?.txt",
                   "spotify:search:jarvis?x=1"):
        with pytest.raises(SurfaceUnavailable):
            validate_launch_target(target)
