"""Profile storage: a folder per profile, profile.toml inside.

Layout (Windows):  %APPDATA%/Jarvis/Profiles/<slug>/profile.toml
                   %APPDATA%/Jarvis/Profiles/<slug>/memory/  (later slices)
Anywhere else the same shape under the given root. The root is injected,
never hard-coded to one person's machine, which is also what makes the
whole thing testable and portable.
"""

from __future__ import annotations

import json
import logging
import os
import re
from pathlib import Path
from typing import Any, Dict, List, Optional

from friday.profile.model import Profile, slugify
from friday.exc_note import exc_note

logger = logging.getLogger(__name__)

PROFILE_FILE = "profile.toml"
ACTIVE_FILE = "active-profile.txt"
# Pointer format (prod16-a): current writes name the exact
# folder as "folder:<name>". A bare legacy slug is
# ambiguous under slug collision -- folder "a-b" holding
# "A B" vs display name "a-b" in a hashed folder -- and
# no bare value can say which person was meant. Legacy
# pointers resolve folder-exact (the semantics every
# release since prod13 wrote), warn once when a twin
# makes them ambiguous, and migrate to the prefixed
# form so the ambiguity cannot recur.
_POINTER_PREFIX = "folder:"
_SECRET_HINTS = ("password", "passwd", "secret", "token",
                 "apikey", "credential", "privatekey",
                 "authorization", "cookie", "bearer",
                 "passphrase", "passcode", "passkey",
                 "mnemonic", "seedphrase", "authcode")
_SECRET_PAIRS = frozenset((
    ("api", "key"), ("access", "key"), ("signing", "key"),
    ("encryption", "key"), ("master", "key"),
    ("verification", "code"), ("recovery", "code"),
    ("reset", "code"), ("security", "code"), ("mfa", "code"),
    ("totp", "code"), ("backup", "code"), ("time", "code"),
    ("seed", "phrase"), ("card", "number"),
    ("security", "answer"), ("recovery", "phrase"),
    ("two", "factor"), ("factor", "code"),
    ("decryption", "key"), ("recovery", "key"),
    ("security", "key"), ("backup", "key"),
    ("license", "key"), ("ssh", "key"), ("hmac", "key"),
    ("restore", "code"), ("confirmation", "code"),
    ("activation", "code"),
    ("unlock", "code"), ("door", "code"),
    ("garage", "code"), ("gate", "code"),
    ("alarm", "code"), ("safe", "code"),
    ("locker", "code"), ("entry", "code"),
    ("pass", "code")))


def default_profiles_root() -> Path:
    """Per-user profile root for this OS. No personal paths in code."""
    appdata = os.environ.get("APPDATA")
    if appdata:  # Windows
        return Path(appdata) / "Jarvis" / "Profiles"
    return Path.home() / ".jarvis" / "profiles"


# -- minimal TOML writer for our schema (str/int/float/bool/list/dict) ----
_TOML_BARE_KEY = re.compile(r"[A-Za-z0-9_-]+")


def _toml_key(k: str) -> str:
    # Dotted setting keys (voice.speed) must be quoted or TOML would
    # read them back as nested tables.
    return k if _TOML_BARE_KEY.fullmatch(k) else json.dumps(k)


def _toml_value(v: Any) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, int):
        if abs(v) > 2 ** 63 - 1:
            raise ValueError("integer out of TOML 64-bit range")
        return repr(v)
    if isinstance(v, float):
        import math
        if not math.isfinite(v):
            # Writing nan/inf produces a profile the settings
            # registry then rejects on every resolve.
            raise ValueError("cannot serialise non-finite float to TOML")
        return repr(v)
    if isinstance(v, str):
        return json.dumps(v, ensure_ascii=False)
    if isinstance(v, (list, tuple)):
        return "[" + ", ".join(_toml_value(x) for x in v) + "]"
    if isinstance(v, dict):
        # Inline table: nested dicts inside lists (e.g. custom
        # provider entries) round-trip instead of crashing.
        return "{" + ", ".join(
            f"{_toml_key(str(k))} = {_toml_value(val)}"
            for k, val in v.items()) + "}"
    raise TypeError(f"cannot serialise {type(v).__name__} to TOML")


def dumps_toml(data: Dict[str, Any]) -> str:
    lines: List[str] = []
    tables: List[str] = []

    def emit(prefix: str, table: Dict[str, Any]) -> None:
        scalars = {k: v for k, v in table.items()
                   if not isinstance(v, dict)
                   and not (isinstance(v, list) and v
                            and all(isinstance(x, dict) for x in v))}
        if prefix:
            tables.append(f"\n[{prefix}]")
            for k, v in scalars.items():
                tables.append(f"{_toml_key(k)} = {_toml_value(v)}")
        else:
            for k, v in scalars.items():
                lines.append(f"{_toml_key(k)} = {_toml_value(v)}")
        for k, v in table.items():
            # Quote unusual keys properly; mangling "]"/newline
            # out of a key silently renames it and can collide
            # two distinct tables into one duplicate header.
            key = f"{prefix}.{_toml_key(str(k))}" if prefix \
                else _toml_key(str(k))
            if isinstance(v, dict):
                emit(key, v)
            elif isinstance(v, list) and v and all(
                    isinstance(x, dict) for x in v):
                for item in v:
                    tables.append(f"\n[[{key}]]")
                    for ik, iv in item.items():
                        tables.append(
                            f"{_toml_key(str(ik))} = {_toml_value(iv)}")

    emit("", data)
    return "\n".join(lines + tables).strip() + "\n"


def _strip_secrets(obj: Any, _depth: int = 0) -> Any:
    """Defence in depth for export/import: drop secret-named
    keys and redact secret-looking string values hiding under
    innocent keys (a key pasted into a free-text setting)."""
    if _depth > 8:
        return "[redacted]"
    if isinstance(obj, dict):
        def _secret_key(k) -> bool:
            # Canonical spelling rules (deep-gaps C): plural/
            # compound/leet keys (passwords, api_keys,
            # ssh_key_data, p455w0rd) strip exactly as
            # redact_obj/payload_has_secret judge them.  The
            # old dependencies.py route dragged FastAPI into
            # profile export/backup and, where that import
            # failed, dropped every key instead of judging.
            try:
                from friday.secrets_text import (
                    contains_secret, is_secret_key)
                if is_secret_key(k):
                    return True
                if isinstance(k, str) and contains_secret(k):
                    return True
            except Exception as exc:  # noqa: BLE001
                # A failed secret check must not export the
                # key on the hope it was innocent: drop it.
                logger.warning(
                    "secret-key check failed (%s); "
                    "treating key as secret", exc_note(exc))
                return True
            # Tokenised incl. CamelCase/kebab (sessionId,
            # api-key, signingKey, verificationCode): strong
            # tokens and secret pairs, author/pinned innocent.
            import unicodedata as _ud
            _confusable = str.maketrans({
                "а": "a", "е": "e", "о": "o", "р": "p",
                "с": "c", "у": "y", "х": "x", "і": "i",
                "ј": "j", "ѕ": "s", "һ": "h", "т": "t",
                "м": "m", "в": "b", "к": "k", "н": "h",
                "ο": "o", "α": "a", "ε": "e", "ι": "i",
                "κ": "k", "ν": "v", "ρ": "p", "τ": "t",
                "χ": "x", "υ": "u", "μ": "u", "η": "n",
                "А": "A", "Е": "E", "О": "O", "Р": "P",
                "С": "C", "У": "Y", "Х": "X", "І": "I",
                "Ј": "J", "Ѕ": "S", "Һ": "H", "Т": "T",
                "М": "M", "В": "B", "К": "K", "Н": "H",
                "Ο": "O", "Α": "A", "Ε": "E", "Ι": "I",
                "Κ": "K", "Ν": "V", "Ρ": "P", "Τ": "T",
                "Χ": "X", "Υ": "U", "Μ": "U", "Η": "N"})
            folded = "".join(
                ch for ch in _ud.normalize("NFKC", str(k))
                if _ud.category(ch) != "Cf"
            ).translate(_confusable)
            split = re.sub(
                r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])",
                "_", folded)
            tokens = re.findall(r"[a-z]+", split.lower())
            if set(tokens) & {"session", "cookie", "otp",
                              "pin", "bearer", "auth",
                              "passwd", "credential",
                              "credentials", "private",
                              "cvv", "cvc", "ssn", "iban",
                              "jwt", "totp",
                              "signature", "pwd", "passkey",
                              "mnemonic"}:
                return True
            _vocab = {w for pair in _SECRET_PAIRS
                      for w in pair}
            singular = [t[:-1] if t.endswith("s")
                        and t[:-1] in _vocab else t
                        for t in tokens]
            if any(pair in _SECRET_PAIRS
                   for pair in zip(singular, singular[1:])):
                return True
            lowered = re.sub(r"[^a-z0-9]", "", folded.lower())
            if "2fa" in lowered or "twofactor" in lowered:
                return True
            return any(h in lowered for h in _SECRET_HINTS)
        return {k: _strip_secrets(v, _depth + 1)
                for k, v in list(obj.items())[:512]
                if not _secret_key(k)}
    if isinstance(obj, (list, tuple)):
        return [_strip_secrets(v, _depth + 1)
                for v in obj[:512]]
    if isinstance(obj, str):
        try:
            # Escalation redact delegates to canonical
            # secrets_text plus email/phone/glued extras;
            # no FastAPI-bearing dependencies import here.
            from friday.escalation.core import redact
            return redact(obj)
        except Exception:
            # Fail closed: an unredactable string never exports
            # verbatim on the hope it was innocent.
            return "[redacted]"
    return obj


class ProfileStore:
    """Create / load / save / export / import profiles under one root."""

    def __init__(self, root: Optional[Path] = None) -> None:
        # JARVIS_PROFILE_DIR (set by `jarvis-daemon run
        # --profile-dir`, e.g. from autostart) pins one exact
        # profile folder. It was previously set but consumed
        # nowhere, so the server booted the active profile
        # instead of the requested one. Only a rootless store
        # honours it: an explicitly injected root (tests,
        # dry-run temp store) stays isolated from the env.
        self.pin_error = ""
        # Why the active pointer could not be honoured
        # (corrupt/non-UTF8/oversized/linked, or naming a
        # missing/symlinked folder), for the panel's
        # degraded notices: silently booting the first
        # profile and overwriting the pointer erased the
        # only evidence of who was active (prod15-a).
        self.active_pointer_error = ""
        self._pinned_slug: Optional[str] = None
        pin = os.environ.get("JARVIS_PROFILE_DIR", "").strip()
        if root is None and pin:
            pin_path = Path(pin)
            self.root = pin_path.parent
            if (pin_path / PROFILE_FILE).is_file():
                self._pinned_slug = pin_path.name
            else:
                # Never silently boot a different person:
                # record the broken pin for the panel's
                # degraded notices; the daemon CLI refuses
                # this case before serving at all.
                self.pin_error = (
                    f"JARVIS_PROFILE_DIR={pin} has no "
                    f"{PROFILE_FILE}; pin ignored")
        else:
            self.root = Path(root) if root \
                else default_profiles_root()
        # Profiles root restored as a file (prod19-a):
        # every later lock/mkdir under it raw-crashed
        # boot. Quarantine-preserve it and recreate the
        # root; an absent root stays absent until first
        # save (create=False). Failure is recorded for
        # the panel's degraded notices, never raised
        # from construction.
        self.state_dir_recovered = []
        self.state_dir_error = ""
        try:
            from friday.atomic_io import ensure_state_dir
            self.state_dir_recovered = ensure_state_dir(
                self.root, create=False)
        except Exception as exc:  # noqa: BLE001
            self.state_dir_error = (
                "profiles root is not a usable folder "
                f"({type(exc).__name__}); profile state "
                "may not persist")

    def profile_dir(self, name: str) -> Path:
        return self.root / slugify(name)

    def _ensure_folder(self, folder: Path) -> None:
        """Profile folder + memory subfolder as usable
        directories, quarantining a wrong-type blocker
        (folder/memory restored as a file) with its
        bytes preserved instead of raw-crashing the
        save/create (prod19-a). Recoveries accumulate
        on the store for the panel's degraded notices."""
        from friday.atomic_io import ensure_state_dir
        recovered = ensure_state_dir(folder)
        recovered += ensure_state_dir(folder / "memory")
        if recovered:
            self.state_dir_recovered = list(
                getattr(self, "state_dir_recovered", [])
            ) + recovered

    def _collision_dir(self, name: str) -> Path:
        import hashlib
        digest = hashlib.sha256(
            name.encode()).hexdigest()[:8]
        return self.root / f"{slugify(name)}-{digest}"

    def _identity_in(self, folder: Path):
        target = folder / PROFILE_FILE
        if not target.is_file():
            return None
        return self._load_file(target).user_name

    def _folder_for_identity(self, name: str,
                             for_save: bool = False) -> Path:
        """Folder that actually holds ``name``'s profile.

        Slug-colliding names ("A B" / "a-b") share a slug:
        the second lives in a hashed folder. Load/save by
        display name must resolve that folder, never read
        or overwrite the first person's profile.toml."""
        slug_dir = self.profile_dir(name)
        hashed = self._collision_dir(name)
        if hashed != slug_dir and hashed.is_symlink():
            # A symlinked hashed folder points outside the
            # profiles root: loading/quarantining/saving
            # through it reads, moves or overwrites a
            # profile that is not ours to touch (prod15-a;
            # the slug-folder form below resolves to the
            # hashed home instead, this form has no safe
            # home left to resolve to).
            raise ValueError(
                "profile folder is a symlink; refusing to "
                "load or overwrite a profile outside the "
                "profiles root")
        if slug_dir.is_symlink():
            # Same refusal for the slug folder, with a
            # safe home available: this identity lives in
            # its hashed folder inside the root, exactly
            # as a slug-colliding twin does. Resolving to
            # the symlink quarantined/overwrote the
            # outside profile at boot and then crashed
            # create() on the already-existing identity.
            if hashed == slug_dir:
                raise ValueError(
                    "profile folder is a symlink; refusing "
                    "to load or overwrite a profile outside "
                    "the profiles root")
            if (hashed / PROFILE_FILE).is_file():
                try:
                    identity = self._identity_in(hashed)
                except Exception:
                    return hashed  # corrupt: caller surfaces
                if identity == name or (
                        not for_save
                        and slugify(identity or "")
                        == slugify(name)):
                    return hashed
                raise ValueError(
                    "profile folder identity mismatch; "
                    "refusing to load or overwrite another "
                    "profile")
            return hashed
        if hashed != slug_dir and \
                (hashed / PROFILE_FILE).is_file():
            try:
                identity = self._identity_in(hashed)
            except Exception as exc:  # noqa: BLE001
                logger.warning(
                    "hashed profile identity unreadable (%s); "
                    "treating folder as this profile's",
                    type(exc).__name__)
                # The hashed folder is this name's by
                # construction (hash of the exact name); a
                # corrupt file there is this profile's
                # corruption to surface/quarantine, never a
                # reason to fall back to the slug folder's
                # different person.
                return hashed
            if identity == name:
                return hashed
            raise ValueError(
                "profile folder identity mismatch; refusing "
                "to load or overwrite another profile")
        if (slug_dir / PROFILE_FILE).is_file():
            try:
                identity = self._identity_in(slug_dir)
            except Exception:
                return slug_dir  # corrupt: caller surfaces it
            if identity is not None and identity != name \
                    and slugify(identity) == slugify(name):
                # Slug folder is a different person whose
                # name collides; this name's home is hashed.
                # But a folder-slug reference (list/switch/
                # active pointer name the folder, e.g.
                # "friend-two" for "Friend Two") with no
                # hashed profile yet names THIS folder --
                # resolving it to a nonexistent hashed folder
                # made the active pointer unreadable and an
                # unrelated save undo the switch.  Saving a
                # slug-form display name still goes hashed,
                # never overwriting the slug folder's owner.
                if for_save or name != slugify(name):
                    return hashed
                return slug_dir
        return slug_dir

    def exists(self, name: str) -> bool:
        # A symlinked profile folder is outside the root
        # and never counts as this profile existing here:
        # counting it made the active pointer boot (and
        # boot recovery quarantine/overwrite) the outside
        # profile (prod15-a).
        slug_dir = self.profile_dir(name)
        if not slug_dir.is_symlink() and \
                (slug_dir / PROFILE_FILE).is_file():
            return True
        if isinstance(name, str) and name:
            hashed = self._collision_dir(name)
            return not hashed.is_symlink() and \
                (hashed / PROFILE_FILE).is_file()
        return False

    def _pointer_value_corrupt(self, slug: str) -> bool:
        """Decoded pointer text no writer could have meant.

        Editor-encoding tolerance (prod21-a) decodes any
        BOM'd bytes as UTF-16/32, so shifted-ASCII garbage
        (``\\xff\\xfe\\x00bob-...``) decoded cleanly to a
        CJK "slug", read as a merely missing folder, and
        the next pointer write erased the corrupt bytes
        instead of quarantining them (suite58). A value
        that resolves to a real profile/folder is always
        plausible (a hand-typed display name, a manually
        renamed folder); an unresolved value is readable
        only in the shapes a pointer can take -- a slug,
        ``folder:<slug>``, or a plain display name. Any
        other unresolved shape (controls, separators,
        multi-line, oversized, non-name characters) is
        corrupt: visible at boot, quarantined on write.
        A readable-but-missing name (``folder:ghost``)
        keeps its named-missing semantics."""
        prefixed = slug.startswith(_POINTER_PREFIX)
        value = slug[len(_POINTER_PREFIX):] if prefixed \
            else slug
        if not value or value in (".", "..") or \
                any(ord(c) < 32 or ord(c) == 127
                    or c in "/\\<>" for c in value):
            return True
        if prefixed:
            folder = self.root / value
            if not folder.is_symlink() and \
                    (folder / PROFILE_FILE).is_file():
                return False
        elif self.exists(slug):
            return False
        return len(slug) > 128 or re.fullmatch(
            r"[A-Za-z0-9][A-Za-z0-9 ._'-]*", value) is None

    def _heal_linked_pointer(self) -> None:
        """Quarantine a linked active pointer aside
        (prod30-a). Boot already refused to trust a
        symlink/hardlink pointer, but every save/switch
        then raised against the lock/writer refusal
        forever -- no recovery short of manual file
        surgery, and the profile could never persist
        as active again. Moving the link aside (target
        /other name untouched) is the recovery the
        corrupt-pointer quarantine already used; the
        notice stands in active_pointer_error until a
        pointer write lands. Genuine failures raise.
        """
        from friday.atomic_io import (
            recover_linked_state_file)
        dest = recover_linked_state_file(
            self.root / ACTIVE_FILE)
        if dest is not None:
            self.active_pointer_error = (
                "active profile pointer was a link to "
                f"another file; quarantined to "
                f"{dest.name} (target untouched) so "
                "the active profile can persist again")

    def _root_lock(self):
        """Profiles-root lock, healing a linked pointer
        first: interprocess_lock itself refuses a
        hardlinked leaf and resolves through a symlink
        to a foreign sidecar, so recovery inside the
        lock never ran for the hardlink form."""
        from contextlib import contextmanager
        from friday.atomic_io import interprocess_lock

        @contextmanager
        def _locked():
            self._heal_linked_pointer()
            with interprocess_lock(
                    self.root / ACTIVE_FILE):
                yield
        return _locked()

    def _read_active_pointer(self):
        """(slug, error): the recorded active reference.

        Corrupt shapes (non-UTF8, oversized, symlinked,
        hardlinked, implausible decoded value) return an
        error instead of reading as "no pointer": boot
        then knows it is falling back, and the next
        pointer write quarantines the corrupt bytes
        instead of erasing them."""
        pointer = self.root / ACTIVE_FILE
        try:
            if pointer.is_symlink():
                return None, (
                    "active profile pointer is a symlink; "
                    "refusing to follow it")
            if not pointer.is_file():
                if pointer.exists():
                    # Folder/FIFO over the pointer read as
                    # "no pointer" silently (prod20-a):
                    # boot fell back and the next write
                    # failed against the blocker.
                    return None, (
                        "active profile pointer is not a "
                        "regular file; refusing to trust it")
                return None, ""
            if pointer.stat().st_nlink > 1:
                return None, (
                    "active profile pointer is hardlinked; "
                    "refusing to trust one alias of it")
        except OSError as exc:
            return None, (
                "active profile pointer unreadable "
                f"({type(exc).__name__})")
        try:
            from friday.bounded_io import read_text_capped
            slug = read_text_capped(
                pointer, 4096, encoding="utf-8").strip()
        except ValueError as exc:
            return None, (
                "active profile pointer was corrupt "
                f"({type(exc).__name__})")
        except OSError as exc:
            return None, (
                "active profile pointer unreadable "
                f"({type(exc).__name__})")
        if slug and self._pointer_value_corrupt(slug):
            return None, (
                "active profile pointer was corrupt "
                "(implausible value)")
        return (slug or None), ""

    def _prepare_pointer_write_locked(self) -> None:
        """Make the pointer safe to overwrite; caller
        holds the profiles-root lock. A corrupt pointer
        is quarantined aside (exact bytes preserved)
        before the write, never silently erased; a
        linked pointer refuses, as the atomic writer
        already does, without touching its target."""
        pointer = self.root / ACTIVE_FILE
        # Wrong-type pointer (prod20-a): quarantine the
        # folder/FIFO/broken-or-folder link (preserved,
        # target untouched) so the write can land; a
        # link to a regular file keeps the refusal.
        from friday.atomic_io import (
            recover_wrong_type_state_file)
        recover_wrong_type_state_file(pointer)
        # Linked pointer swapped in after the root lock
        # healed (prod30-a): quarantine the link aside
        # (target untouched) instead of refusing every
        # pointer write forever.
        self._heal_linked_pointer()
        if not pointer.is_file():
            return
        # Judge by the same read boot uses, not decode
        # success alone: BOM'd garbage decodes cleanly
        # (prod21-a) yet is corrupt and must be preserved
        # aside, exactly like non-UTF8 bytes (suite58).
        # Unreadable/symlink/hardlink errors keep their
        # refusals above / surface at the write below.
        _slug, error = self._read_active_pointer()
        if "was corrupt" in error:
            from friday.atomic_io import quarantine_move
            if quarantine_move(pointer) is None:
                raise OSError(
                    "corrupt active profile pointer could "
                    "not be quarantined; refusing to "
                    "overwrite it")

    def _write_pointer_locked(self, folder_name: str) -> None:
        from friday.atomic_io import write_text_atomic
        self._prepare_pointer_write_locked()
        write_text_atomic(
            self.root / ACTIVE_FILE,
            _POINTER_PREFIX + folder_name)
        # A healed linked pointer's notice stands for
        # this boot (prod30-a): clearing it here made
        # the recovery invisible to the panel/doctor.
        if "quarantined" not in self.active_pointer_error:
            self.active_pointer_error = ""

    def _migrate_legacy_pointer(self, raw: str,
                                folder_name: str) -> bool:
        """Rewrite a bare legacy pointer in prefixed form.

        Re-reads under the profiles-root lock: a peer
        switch landing between our read and the migration
        must never be overwritten by the stale choice."""
        from friday.atomic_io import interprocess_lock
        try:
            with self._root_lock():
                current, error = self._read_active_pointer()
                if error or current != raw:
                    return False
                self._write_pointer_locked(folder_name)
                return True
        except (OSError, ValueError, TimeoutError):
            return False  # boot still works unmigrated

    def active_profile(self) -> Optional[str]:
        """Pinned profile if JARVIS_PROFILE_DIR named one,
        else the slug recorded at last save; survives rename
        + restart."""
        if self._pinned_slug:
            # The pin names one exact folder (prod14-a):
            # exists() resolves display names, so a pinned
            # folder deleted after init beside its slug
            # twin's hashed folder read as present and the
            # boot reference resolved to the twin. A gone
            # pin falls through to the active pointer,
            # exactly as a pin broken at init does.
            pinned = self.root / self._pinned_slug
            if not pinned.is_symlink() and \
                    (pinned / PROFILE_FILE).is_file():
                return self._pinned_slug
        slug, error = self._read_active_pointer()
        if error:
            self.active_pointer_error = error
            return None
        if not slug:
            self.active_pointer_error = ""
            return None
        if slug.startswith(_POINTER_PREFIX):
            folder_name = slug[len(_POINTER_PREFIX):]
            try:
                self._exact_folder(folder_name)
            except ValueError:
                self.active_pointer_error = (
                    "active profile pointer names folder "
                    f"'{folder_name}', whose profile folder "
                    "is missing or a symlink; refusing to "
                    "boot it")
                return None
            self.active_pointer_error = ""
            return folder_name
        if self.exists(slug):
            # Legacy bare slug: resolve the folder boot
            # will actually use, warn once if a slug twin
            # makes the bare value ambiguous, and migrate
            # to the prefixed form (prod16-a).
            exact = slugify(slug)
            exact_dir = self.root / exact
            ambiguous = False
            if not exact_dir.is_symlink() and \
                    (exact_dir / PROFILE_FILE).is_file():
                chosen = exact
                hashed = self._collision_dir(slug)
                if hashed != exact_dir and \
                        not hashed.is_symlink() and \
                        (hashed / PROFILE_FILE).is_file():
                    try:
                        ambiguous = (
                            self._identity_in(hashed)
                            != self._identity_in(exact_dir))
                    except (OSError, ValueError, TypeError,
                            KeyError, AttributeError):
                        ambiguous = True
            else:
                try:
                    chosen = self._folder_for_identity(
                        slug).name
                except (OSError, ValueError):
                    chosen = exact
            migrated = self._migrate_legacy_pointer(
                slug, chosen)
            if ambiguous:
                self.active_pointer_error = (
                    "active profile pointer was a legacy "
                    f"bare slug '{slug}', ambiguous with a "
                    "slug-colliding profile; it has been "
                    "recorded as the exact folder "
                    f"'{chosen}'" if migrated else
                    "active profile pointer is a legacy "
                    f"bare slug '{slug}', ambiguous with a "
                    "slug-colliding profile, and could not "
                    "be recorded unambiguously")
            else:
                self.active_pointer_error = ""
            return chosen
        # Readable pointer, unusable folder (deleted, or
        # a symlink out of the root): boot falls back,
        # but visibly -- the recorded choice is named in
        # the degraded notice instead of vanishing.
        self.active_pointer_error = (
            f"active profile pointer names '{slug}', "
            "whose profile folder is missing or a "
            "symlink; refusing to boot it")
        return None

    def set_active(self, name: str) -> None:
        if not isinstance(name, str) or not self.exists(name):
            # Never point the active pointer at a profile that
            # does not exist (next boot boots nobody/wrong one).
            raise ValueError("no such profile to activate")
        from friday.atomic_io import interprocess_lock
        # Pointer names the folder: a slug-colliding profile
        # lives in its hashed folder, not the shared slug.
        # Serialised with claim_active: an explicit switch
        # and a stale save's claim must not interleave.
        folder = self._folder_for_identity(name)
        with self._root_lock():
            self._write_pointer_locked(folder.name)

    def _exact_folder(self, folder_name: str) -> Path:
        """Folder named exactly ``folder_name``, or raise.

        Folder references (active pointer, list_profiles,
        switch requests) are ambiguous with display names
        under slug collision: folder "a-b" may hold
        "A B" while display name "a-b" lives in a hashed
        folder. Resolving a folder reference through
        display-name identity booted/switched to the
        wrong person (prod13-a), so folder callers use
        the *_folder APIs and never re-interpret it."""
        if not isinstance(folder_name, str) \
                or not folder_name \
                or folder_name in (".", "..") \
                or "/" in folder_name \
                or "\\" in folder_name \
                or "\x00" in folder_name:
            raise ValueError("no such profile folder")
        folder = self.root / folder_name
        if folder.is_symlink() or \
                not (folder / PROFILE_FILE).is_file():
            raise ValueError("no such profile folder")
        return folder

    def set_active_folder(self, folder_name: str) -> None:
        """Point the active pointer at an exact folder
        (switch/boot/create paths that already hold a
        folder name, never a display name)."""
        folder = self._exact_folder(folder_name)
        from friday.atomic_io import interprocess_lock
        with self._root_lock():
            self._write_pointer_locked(folder.name)

    def load_folder(self, folder_name: str) -> Profile:
        """Load the profile in an exact folder (active
        pointer / list reference), never resolving the
        folder name as another person's display name."""
        folder = self._exact_folder(folder_name)
        return self._load_file(folder / PROFILE_FILE)

    def load_boot_reference(self, reference: str) -> Profile:
        """Load an active-pointer/list reference at boot.

        Current pointers name the exact folder and load
        folder-exact (slug collision must not boot the
        display-name twin). A legacy pointer naming a
        bare slug whose profile lives in a hashed folder
        has no exact folder, and only then falls back to
        display-name resolution."""
        try:
            folder = self._exact_folder(reference)
        except ValueError:
            return self.load(reference)
        return self._load_file(folder / PROFILE_FILE)

    def claim_active(self, folder_name: str) -> bool:
        """Atomically claim the active pointer for a folder
        only when it is unset or already points there.

        Saving the booted profile used to check-then-set:
        a profile switch in another instance landing
        between the check and the write was silently undone
        by the unrelated save, and the next restart booted
        the wrong person (prod7-a). The check and write
        now hold the same interprocess lock as set_active.
        Returns whether this folder is the active one."""
        # Folder-exact (prod14-a): exists() resolves the
        # folder name as a display name, so claiming a
        # deleted folder beside its slug twin's hashed
        # folder pointed the active pointer at a folder
        # that does not exist and the next boot resolved
        # it to the twin.
        try:
            self._exact_folder(folder_name)
        except ValueError:
            return False
        from friday.atomic_io import interprocess_lock
        with self._root_lock():
            active = self.active_profile()
            if active is not None and active != folder_name:
                return False
            self._write_pointer_locked(folder_name)
            return True

    def list_profiles(self) -> List[str]:
        if not self.root.is_dir():
            return []
        return sorted(
            p.name for p in self.root.iterdir()
            if not p.is_symlink()
            and (p / PROFILE_FILE).is_file())[:256]

    def create(self, profile: Profile, *, overwrite: bool = False,
               make_active: bool = None) -> Path:
        """Create a profile folder.

        Creating/importing a second profile must not steal the
        active pointer from the profile already in use (the next
        restart would boot the wrong person, with their keys and
        memory).  ``make_active=None`` claims the pointer only
        when no profile is active yet (fresh install)."""
        if not isinstance(overwrite, bool) or (
                make_active is not None
                and not isinstance(make_active, bool)):
            raise ValueError(
                "overwrite/make_active must be booleans")
        # Validate before any mkdir (prod4-a): validation
        # used to run inside save(), after create() had
        # already made the profile + memory folders, so
        # every refused create left orphan folders in the
        # profiles root.
        if not isinstance(profile, Profile):
            raise TypeError("create needs a Profile")
        problems = profile.validate()
        if problems:
            raise ValueError(
                "invalid profile: " + "; ".join(problems))
        # The exists-check, slug-collision folder choice
        # and first write are one arbitration (prod13-a):
        # concurrent creators across instances each saw
        # "no profile yet", every one reported created,
        # and slug-colliding names minted duplicate hashed
        # folders splitting one person across two homes.
        # The active-pointer lock is the profiles-root
        # lock set_active/claim_active already serialise
        # on, and it is reentrant for the save/claim
        # calls inside.
        from friday.atomic_io import interprocess_lock
        with self._root_lock():
            return self._create_locked(
                profile, overwrite=overwrite,
                make_active=make_active)

    def _create_locked(self, profile: Profile, *,
                       overwrite: bool = False,
                       make_active: bool = None) -> Path:
        problems = profile.validate()
        if problems:
            raise ValueError(
                "invalid profile: " + "; ".join(problems))
        name = profile.user_name or "default"
        path = self.profile_dir(name)
        if not overwrite:
            # Slug collision ("A B" vs "a-b"): different
            # person gets a hashed folder instead of
            # merging profiles, whichever order they were
            # created in. Judging by load(name) alone
            # failed the reverse order: with "a-b" in the
            # slug folder, load("A B") resolved to the
            # not-yet-created hashed folder and raised, so
            # "A B" read as already existing (prod13-a).
            # Judge the folders' identities directly.
            hashed = self._collision_dir(name)
            if hashed != path and hashed.is_symlink():
                raise ValueError(
                    "profile folder is a symlink; refusing "
                    "to create a profile outside the "
                    "profiles root")
            if hashed != path and \
                    (hashed / PROFILE_FILE).is_file() and \
                    not path.is_symlink():
                raise FileExistsError(
                    f"profile already exists: {name}")
            if path.is_symlink():
                # Slug folder is a symlink out of the
                # root (prod15-a): this identity's home
                # is its hashed folder inside the root,
                # as with a slug-colliding twin. Judging
                # the outside profile.toml here read as
                # "already exists" and crashed boot, or
                # worse, quarantined/overwrote it.
                if (hashed / PROFILE_FILE).is_file():
                    raise FileExistsError(
                        f"profile already exists: {name}")
                path = hashed
                self._ensure_folder(path)
                self.quarantine_unloadable_profile(path)
                from friday.atomic_io import (
                    write_text_atomic)
                write_text_atomic(
                    path / PROFILE_FILE,
                    dumps_toml(profile.to_dict()))
                if make_active is True:
                    self.set_active_folder(path.name)
                elif make_active is None:
                    self.claim_active(path.name)
                return path
            if (path / PROFILE_FILE).is_file():
                try:
                    identity = self._identity_in(path)
                except Exception:
                    identity = name  # corrupt: never overwrite
                if identity is not None and \
                        identity != name:
                    if slugify(identity) != slugify(name):
                        raise ValueError(
                            "profile folder identity "
                            "mismatch; refusing to load or "
                            "overwrite another profile")
                    path = hashed
                    self._ensure_folder(path)
                    self.quarantine_unloadable_profile(path)
                    from friday.atomic_io import (
                        write_text_atomic)
                    write_text_atomic(
                        path / PROFILE_FILE,
                        dumps_toml(profile.to_dict()))
                    if make_active is True:
                        self.set_active_folder(path.name)
                    elif make_active is None:
                        self.claim_active(path.name)
                    return path
                raise FileExistsError(
                    f"profile already exists: {name}")
        path = self._folder_for_identity(name, for_save=True)
        self._ensure_folder(path)
        self.save(profile, set_active=False)
        folder = self._folder_for_identity(
            name, for_save=True).name
        if make_active is True:
            self.set_active_folder(folder)
        elif make_active is None:
            # Fresh-install claim is atomic: two first runs
            # creating different profiles cannot both steal
            # the pointer from each other.
            self.claim_active(folder)
        return self.root / folder

    def save(self, profile: Profile, *,
             set_active: bool = True) -> Path:
        if not isinstance(set_active, bool):
            raise ValueError("set_active must be a boolean")
        if not isinstance(profile, Profile):
            raise TypeError("save needs a Profile")
        problems = profile.validate()
        if problems:
            raise ValueError("invalid profile: " + "; ".join(problems))
        # Folder choice + first write are one arbitration
        # (prod14-a, same class as create in prod13-a):
        # concurrent first saves of slug-colliding names
        # each resolved the shared slug folder before
        # either wrote, and the second save overwrote the
        # first person's profile.toml in their home. The
        # profiles-root lock create/set_active already
        # serialise on is reentrant for the calls inside.
        from friday.atomic_io import interprocess_lock
        with self._root_lock():
            path = self._folder_for_identity(
                profile.user_name or "default", for_save=True)
            self._ensure_folder(path)
            target = path / PROFILE_FILE
            # Never overwrite an unloadable profile.toml
            # (suite50): quarantine it first inside the
            # same arbitration; failure refuses and the
            # corrupt original stays untouched.
            self.quarantine_unloadable_profile(path)
            # Atomic write: a crash mid-save must not
            # corrupt the profile, and concurrent saves
            # must not collide on Windows sharing rules
            # (see friday.atomic_io).
            from friday.atomic_io import write_text_atomic
            write_text_atomic(
                target, dumps_toml(profile.to_dict()))
            if set_active:
                self.set_active(
                    profile.user_name or "default")
            return target

    def save_folder(self, folder_name: str,
                    profile: Profile) -> Path:
        """Write ``profile`` into one exact folder.

        Boot recovery for a corrupt folder must land back
        in that folder (prod14-a): saving the fresh
        degraded identity by display name resolved the
        folder name as a person and overwrote the slug
        twin's healthy profile in its hashed folder. The
        folder may currently hold no profile.toml (it was
        just quarantined), so existence of the directory
        is the contract, never a display-name lookup."""
        if not isinstance(profile, Profile):
            raise TypeError("save_folder needs a Profile")
        problems = profile.validate()
        if problems:
            raise ValueError(
                "invalid profile: " + "; ".join(problems))
        if not isinstance(folder_name, str) \
                or not folder_name \
                or folder_name in (".", "..") \
                or "/" in folder_name \
                or "\\" in folder_name \
                or "\x00" in folder_name:
            raise ValueError("no such profile folder")
        folder = self.root / folder_name
        if folder.is_symlink():
            raise ValueError(
                "profile folder is a symlink; refusing to "
                "save a profile outside the profiles root")
        from friday.atomic_io import (
            interprocess_lock, write_text_atomic)
        with self._root_lock():
            if folder.is_symlink():
                raise ValueError(
                    "profile folder is a symlink; refusing "
                    "to save outside the profiles root")
            # Panel first save fixes a not-yet-created
            # exact folder (suite50); boot recovery's
            # folder already exists. Either way the
            # folder is the address, never a lookup.
            self._ensure_folder(folder)
            self.quarantine_unloadable_profile(folder)
            target = folder / PROFILE_FILE
            write_text_atomic(
                target, dumps_toml(profile.to_dict()))
            return target

    def identity_folder(self, name: str) -> Path:
        """Folder this identity lives in / saves to.

        Slug-collision aware, unlike profile_dir (bare
        slug): a panel booted for the hashed-folder person
        must keep memory/jobs/saves in that folder, never
        the slug folder holding their collision twin."""
        name = name or "default"
        try:
            return self._folder_for_identity(
                name, for_save=True)
        except ValueError:
            # Hashed folder holds a different identity:
            # this name's home by construction is still
            # its hashed folder, never the slug twin's.
            # Unless that folder is a symlink out of the
            # root: then there is no safe home and the
            # caller must degrade visibly, not point
            # memory/jobs at the outside folder.
            hashed = self._collision_dir(name)
            if hashed.is_symlink():
                raise
            return hashed

    def load(self, name: str) -> Profile:
        if isinstance(name, str) and name:
            folder = self._folder_for_identity(name)
            if (folder / PROFILE_FILE).is_file():
                profile = self._load_file(
                    folder / PROFILE_FILE)
                # The file inside must be who was asked for
                # (by display name, by slug, or by folder
                # name for hashed collision folders): a
                # swapped/corrupt file must not boot another
                # person's profile, keys and memory included.
                if profile.user_name != name and \
                        slugify(profile.user_name) != \
                        slugify(name) and \
                        folder.name != name:
                    raise ValueError(
                        "profile folder identity mismatch; "
                        "refusing to load another profile")
                return profile
        target = self.profile_dir(name) / PROFILE_FILE
        if not target.is_file():
            # Hashed collision folder fallback (slug-<8 hex>).
            # A bare slug-* glob also matches a *different*
            # person whose name merely starts with this slug
            # ("A" loading "A B"'s profile, keys and memory
            # included), so verify the identity inside.
            import re as _re
            pattern = _re.compile(
                _re.escape(slugify(name)) + r"-[0-9a-f]{8}$")
            cands = sorted(
                c for c in (self.root.iterdir()
                            if self.root.is_dir() else [])
                if pattern.match(c.name)
                and (c / PROFILE_FILE).is_file())
            for cand in cands:
                try:
                    probe = self._load_file(cand / PROFILE_FILE)
                except Exception:
                    continue
                if slugify(probe.user_name) == slugify(name):
                    return probe
            raise FileNotFoundError(f"no such profile: {name}")
        return self._load_file(target)

    def _load_file(self, target: Path) -> Profile:
        # A symlinked profile.toml (or profile folder) can
        # point at another person's profile outside the root:
        # list_profiles already excludes symlinked folders;
        # loading must not follow them either. A hardlink
        # is the same alias without the visible link
        # (prod29-a): it imported a foreign identity
        # (preset, toggles, settings) silently, doctor
        # included, and the next save diverged the two
        # names. Refuse it exactly like a symlink; boot
        # quarantines this name aside (the other name
        # keeps the data) and surfaces a degraded notice.
        from friday.atomic_io import (
            is_hardlinked_file, is_link_like)
        _hardlinked = is_hardlinked_file(target)
        if is_link_like(target) \
                or target.parent.is_symlink() \
                or _hardlinked:
            raise ValueError(
                "profile.toml is a "
                + ("hardlink" if _hardlinked else "symlink")
                + "; refusing to load a profile from "
                "outside the profiles root")
        from friday.bounded_io import (
            OversizedFileError, read_bytes_capped)
        try:
            raw = read_bytes_capped(target, 1024 * 1024)
        except OversizedFileError as exc:
            raise ValueError(
                "profile.toml exceeds 1 MiB; refusing to load "
                "(quarantine + restore needed)") from exc
        if not raw.strip():
            raise ValueError(
                "profile.toml is empty/truncated; refusing silent "
                "identity reset (quarantine + restore needed)")
        try:
            # BOM/UTF-16: a profile saved by a Windows
            # editor is not corrupt and must not be
            # quarantined as if it were (prod21-a).
            from friday.bounded_io import loads_state_toml
            data = loads_state_toml(raw)
        except Exception as exc:
            raise ValueError(f"profile.toml corrupt: {exc_note(exc)}") from exc
        identity = data.get("identity")
        if identity is not None and not isinstance(identity, dict):
            raise ValueError(
                "profile.toml identity is not a table; refusing "
                "silent reset")
        _name = (identity or {}).get("user_name") \
            or data.get("user_name")
        if not (isinstance(_name, str) and _name.strip()):
            raise ValueError(
                "profile.toml has no identity; refusing silent reset")
        return Profile.from_dict(data)

    def quarantine(self, reference) -> Optional[Path]:
        """Move a corrupt profile.toml aside, never delete it.

        One quarantine operation, two reference kinds: a
        display name (str) resolves the folder that actually
        holds this identity -- a slug-colliding profile lives
        in its hashed folder, and quarantining by bare slug
        moved the OTHER person's healthy profile.toml aside
        instead -- while a folder Path names that exact
        folder (boot path: the chosen folder may be corrupt
        and its name may be another person's display name).
        Every caller routes through here; a parallel entry
        point that bypassed this operation (prod13-a) also
        bypassed any wrapper/override of it, so a simulated
        or real quarantine failure on the public operation
        never reached the boot path (suite50).
        """
        # Serialised on the profiles-root lock (prod15-a):
        # two instances booting on one corrupt profile
        # both quarantined -- the loser moved the
        # winner's fresh healthy profile aside (or crashed
        # on the vanished source) and saved its own fresh
        # identity over the winner's. Save/create already
        # hold this lock; quarantine was the unlocked leg
        # of boot recovery. Reentrant for callers already
        # inside a save.
        from friday.atomic_io import interprocess_lock
        with self._root_lock():
            if isinstance(reference, Path):
                folder = self._exact_folder_path(reference)
                if folder is None:
                    return None
                return self._quarantine_in(folder)
            # No slug fallback on resolution failure:
            # identity mismatch means the slug folder may
            # be a different person, and quarantining it
            # would move THEIR healthy profile aside. The
            # caller surfaces the refusal and leaves
            # every file untouched.
            folder = self._folder_for_identity(reference)
            return self._quarantine_in(folder)

    def _exact_folder_path(
            self, folder: Path) -> Optional[Path]:
        """``folder`` itself when it is an exact profile
        folder under this root holding a profile.toml,
        else None (never a path outside the root, never a
        symlinked folder)."""
        try:
            if folder.parent != self.root:
                return None
            return self._exact_folder(folder.name)
        except (ValueError, OSError):
            # Wrong-type profile.toml (folder/FIFO/link,
            # prod20-a): _exact_folder requires a regular
            # file, so quarantine resolved to None and
            # every save refused forever. The exact
            # folder under the root holding a present
            # profile entry is still this folder's to
            # quarantine.
            try:
                exact = self.root / folder.name
                if exact.is_symlink() \
                        or not exact.is_dir():
                    return None
                (exact / PROFILE_FILE).lstat()
                return exact
            except OSError:
                return None

    def quarantine_folder(
            self, folder_name: str) -> Optional[Path]:
        """Quarantine the profile.toml in an exact folder
        (boot path: the chosen folder may be corrupt and
        its name may be another person's display name).
        Delegates to the one quarantine operation with a
        folder reference, never a parallel bypass."""
        if not isinstance(folder_name, str) or not folder_name:
            return None
        return self.quarantine(self.root / folder_name)

    def quarantine_unloadable_profile(
            self, folder: Path) -> Optional[Path]:
        """Make ``folder`` safe to write a fresh profile.toml.

        An existing profile.toml that loads cleanly is left
        for the caller to overwrite (normal save/rename).
        One that does not load -- corrupt, empty/truncated,
        identity-less, oversized, symlinked -- is the only
        copy of its contents: quarantine it aside first and
        return the kept path. If quarantine fails, or the
        unloadable file is still in place afterwards, raise
        and leave the original untouched; overwriting it
        would destroy the recovery copy a degraded boot
        promised to preserve."""
        folder = Path(folder)
        target = folder / PROFILE_FILE
        if not target.is_symlink() and not target.exists():
            return None
        unloadable = False
        try:
            self._load_file(target)
        except (OSError, ValueError, TypeError, KeyError,
                AttributeError, OverflowError):
            unloadable = True  # quarantine below
        if not unloadable:
            return None
        kept = self.quarantine(folder) \
            if folder.parent == self.root \
            else self._quarantine_in(folder)
        if target.is_symlink() or target.exists():
            # Quarantine reported success/no-op but the
            # unloadable original is still there (broken
            # symlink, directory, recreated file): refusing
            # is the only outcome that leaves it untouched.
            try:
                self._load_file(target)
            except (OSError, ValueError, TypeError, KeyError,
                    AttributeError, OverflowError) as exc:
                raise OSError(
                    "profile.toml is unloadable and could not "
                    "be quarantined; refusing to overwrite it "
                    f"({exc_note(exc)})") from exc
        return kept

    def _quarantine_in(self, folder: Path) -> Optional[Path]:
        target = folder / PROFILE_FILE
        try:
            target.lstat()
        except OSError:
            return None
        # Any present shape moves aside (prod20-a): a
        # folder/FIFO profile.toml returned None here,
        # so quarantine_unloadable_profile refused every
        # save until manual removal. Rename preserves
        # contents/link; the target is never followed.
        import time as _time
        import uuid as _uuid
        # Unique: two corruptions in the same second must not
        # overwrite the first quarantined copy (recovery data).
        dest = target.with_name(
            f"profile.toml.corrupt-{int(_time.time())}-"
            f"{_uuid.uuid4().hex[:8]}")
        from friday.atomic_io import replace_atomic
        replace_atomic(target, dest)
        return dest

    def export_profile(self, name: str, dest: Path) -> Path:
        """Export profile.toml with anything secret-looking stripped."""
        return self._export_loaded(self.load(name), dest)

    def export_profile_folder(self, folder_name: str,
                              dest: Path) -> Path:
        """Export the profile in one exact folder.

        The panel exports the booted folder (prod14-a
        residual): resolving that folder name as a display
        name exported the slug twin instead -- folder
        "a-b" holding "A B" exported person "a-b" from
        the hashed folder."""
        return self._export_loaded(
            self.load_folder(folder_name), dest)

    def _export_loaded(self, profile: Profile,
                       dest: Path) -> Path:
        data = _strip_secrets(profile.to_dict())
        dest = Path(dest)
        # Exporting onto a live profile.toml (or anywhere inside
        # the profiles root) would overwrite the real profile
        # with its secret-stripped export, standing rules and
        # all; a symlinked dest is resolved before judging.
        try:
            resolved = dest.resolve()
            root_resolved = self.root.resolve()
        except OSError:
            resolved, root_resolved = dest, self.root
        try:
            rel_parts = resolved.relative_to(
                root_resolved).parts
        except ValueError:
            rel_parts = ()
        if resolved.name == PROFILE_FILE and rel_parts or \
                rel_parts == (ACTIVE_FILE,) or len(rel_parts) >= 2:
            raise ValueError(
                "export destination is inside a live profile; "
                "refusing to overwrite it with its own export")
        from friday.atomic_io import write_text_atomic
        # Atomic + owner-only: exports are secrets-adjacent even
        # after stripping, and a torn export must not truncate
        # whatever file was at dest before.
        write_text_atomic(dest, dumps_toml(data), mode=0o600)
        return dest

    def import_profile(self, src: Path, *, overwrite: bool = False) -> Profile:
        from friday.bounded_io import (
            OversizedFileError, read_bytes_capped)
        try:
            raw = read_bytes_capped(Path(src), 1024 * 1024)
        except OversizedFileError as exc:
            raise ValueError(
                "imported profile exceeds 1 MiB; refusing") from exc
        try:
            from friday.bounded_io import loads_state_toml
            parsed = loads_state_toml(raw)
        except Exception as exc:
            raise ValueError(
                f"imported profile is not valid TOML: "
                f"{exc_note(exc)}") from exc
        # Imported profiles never self-grant authority
        # (B-H10): standing rules are stripped BEFORE
        # validation, so a rule naming a retired/unknown
        # toggle cannot make the whole import fail (or,
        # worse, be honoured).
        _parsed = _strip_secrets(parsed)
        _had_rules = bool(_parsed.pop("standing_rules", None))
        profile = Profile.from_dict(_parsed)
        stripped = ["standing rules removed"] if _had_rules \
            else []
        if profile.autonomy_preset == "limitless":
            profile.autonomy_preset = "balanced"
            stripped.append("limitless preset -> balanced")
        if profile.standing_rules:
            profile.standing_rules = []
            stripped.append("standing rules removed")
        from friday.profile.model import AutonomyLevel
        for toggle, level in list(profile.toggle_levels.items()):
            if level > int(AutonomyLevel.ASK):
                profile.toggle_levels[toggle] = int(AutonomyLevel.ASK)
                stripped.append(f"{toggle} capped at ask")
        # Mic consent is per-install, like the settings below:
        # an imported voice_listening override is exactly the
        # explicit opt-in voice autostart gates on, so even an
        # ASK-level value must not survive import. An explicit
        # OFF grants nothing and is kept.
        if profile.toggle_levels.get("voice_listening", 0) > 0:
            del profile.toggle_levels["voice_listening"]
            stripped.append(
                "voice listening opt-in removed "
                "(mic consent is per-install)")
        settings = dict(profile.settings or {})
        for key in list(settings):
            # Consent and privacy choices are per-install, like
            # the mic opt-in above: an imported file must not
            # claim onboarding done, accept GUI-observation
            # risk, enable people/domain learning, grant extra
            # file roots, or pin personal data to a cloud
            # provider on this machine.
            # Normalise spelling variants (spaces, zero-width,
            # fullwidth dot, _/- separators) so an imported
            # " router .allow_..." or "cloud_queue_enabled"
            # cannot slip authority past the exact-key strip.
            import unicodedata as _ud
            _confusable = str.maketrans({
                "а": "a", "е": "e", "о": "o", "р": "p",
                "с": "c", "у": "y", "х": "x", "і": "i",
                "А": "A", "Е": "E", "О": "O", "Р": "P",
                "С": "C", "У": "Y", "Х": "X", "І": "I",
                "ο": "o", "α": "a", "ε": "e", "ι": "i",
                "Ο": "O", "Α": "A", "Ε": "E", "Ι": "I"})
            lowered_key = "".join(
                ch for ch in _ud.normalize(
                    "NFKC", key if isinstance(key, str) else "")
                if _ud.category(ch) != "Cf").translate(
                    _confusable)
            # CamelCase spellings (routerAllowPersonalGemini,
            # cloudQueueEnabled, brainPersonalProvider) name
            # the same authority as the dotted registry key.
            lowered_key = re.sub(
                r"(?<=[a-z0-9])(?=[A-Z])"
                r"|(?<=[A-Z])(?=[A-Z][a-z])", ".", lowered_key)
            lowered_key = re.sub(
                r"[\s_\-/]+", ".",
                lowered_key.strip().lower()).strip(".")
            # A nested table ([settings.router] ...) is the
            # authority namespace itself, not an innocent
            # preference named "router".
            if isinstance(settings.get(key), dict) and \
                    lowered_key in (
                        "terminal", "cloud", "escalation",
                        "browser", "router", "repair",
                        "people", "apps", "files",
                        "perception", "desktop", "hardening",
                        "gui", "consent", "onboarding",
                        "background", "models", "daemon",
                        "shell",
                        "scheduler", "autonomy", "security",
                        "privacy", "provider", "providers",
                        "api", "auth", "quota", "payments",
                        "brain", "memory", "voice"):
                del settings[key]
                stripped.append(f"setting {key} removed")
                continue
            if lowered_key.startswith((
                    "terminal.", "cloud.", "escalation.",
                    "browser.", "router.", "repair.",
                    "people.", "memory.domain.",
                    "apps.", "files.", "perception.",
                    "desktop.", "hardening.", "gui.",
                    "consent.", "onboarding.", "background.",
                    "models.", "daemon.", "scheduler.",
                    "autonomy.", "security.", "privacy.",
                    # shell.autostart is logon persistence and
                    # shell.update_check phones home: per-install
                    # authority an import must not self-grant
                    # (crazy113).
                    "shell.",
                    "provider.", "providers.", "api.",
                    "auth.", "quota.", "payments.",
                    "voice.listening")) or \
                    "onboard" in lowered_key or \
                    lowered_key in (
                        "brain.personal.daily.quota",
                        "brain.public.daily.quota",
                        "payments.exact.approval") or \
                    lowered_key in (
                        "onboarded", "onboarding.completed",
                        "memory.import.enabled",
                        "memory.learn.preferences",
                        "brain.personal.provider",
                        "brain.personal.model",
                        "brain.public.provider",
                        "brain.public.model"):
                del settings[key]
                stripped.append(f"setting {key} removed")
        profile.settings = settings
        profile.import_stripped = stripped  # type: ignore[attr-defined]
        self.create(profile, overwrite=overwrite)
        return profile


