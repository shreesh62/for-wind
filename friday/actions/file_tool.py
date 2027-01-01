"""File Tool — real file operations returning ActionResult.

Creates, reads, writes, appends and recycles files. Supports plain
text and basic document formats. This is a reusable capability, not
a task pipeline.

Confinement (audit P1): every path must resolve inside an allowed
root -- the output directory plus any workspace/profile roots the
caller explicitly configures. Absolute paths are honoured only
inside those roots; ``..`` and symlink escapes are refused, secret
and startup names keep their denylist, reads and writes are
bounded, and overwriting a pre-existing file or recycling any file
needs an explicit ``approved=True`` from the approval lane. Creating
a new file, reading a bounded ordinary file, appending, and
revising a file this tool instance just created stay autonomous so
legitimate JARVIS file tasks inside the roots keep working.
"""

from __future__ import annotations

import os
import re
import unicodedata
from pathlib import Path
from typing import Iterable, Optional, Union

from friday.actions.result import ActionResult, ActionEvidence, ActionTimer
from friday.exc_note import exc_note

# Secret-bearing filenames, aligned with the terminal runner's
# denylist (friday/terminal/runner.py:_SECRET_NAME) and widened:
# this tool is driven by model-influenced filenames, so an
# absolute path is not proof the user asked for that exact file.
# Component-wise token/auth/key matching keeps ordinary names
# where those words are part of a longer word usable, while
# names where they stand alone as a component are refused.
_SECRET_NAME = re.compile(
    r"(^\.env($|\.|rc$)|^\.npmrc$|^\.netrc$|^\.pypirc$|"
    # Benign concept compounds name a document, not a
    # credential: secret-recipe.txt, secret-sauce.md,
    # password-manager-guide.txt, password-policy.pdf
    # stay readable; secret-key / password-vault do not.
    r"^\.git-credentials$|credentials?(?![a-z])|"
    r"secret(?![-_](?:recipe|sauce|ingredient|"
    r"ingredients|plan|mission|project|level|room|"
    r"weapon)(?:[-_.]|$))|"
    r"password(?![-_](?:manager|guide|policy|reset|"
    r"field|fields)(?:[-_.]|$))|passwd|"
    r"\.(pem|key|pfx|p12|keystore|jks|kdbx)$|"
    r"^id_(rsa|ed25519|ecdsa|dsa)($|\.)|"
    r"(^|[._-])(tokens?|auth|apikeys?|api-keys?)([._-]|$)|"
    # Bare key file, *.env anywhere, browser credential
    # stores, magic/reset/login links, id_* under a prefix.
    r"^key(\.|$)|\.env(\.|rc$|$)|"
    r"^(local state|login data|web data)$|"
    r"(^|[._-])(magic|reset|login)[-_]link([._-]|$)|"
    r"(^|[._-])id_(rsa|ed25519|ecdsa|dsa)($|\.)|"
    # Crypto wallet / keystore / seed material under any
    # extension (wallet.dat, keystore.json, seed.txt,
    # mnemonic-backup.md, recovery-codes.txt).
    r"(^|[._-])(wallets?|keystores?|mnemonics?|seeds?)([._-]|$)|"
    r"(recovery|backup)[._-]codes?(?![a-z])|"
    r"\.(wallet|keystore)$|"
    # Cloud service-account / private-key / keyfile
    # shapes under any name (service-account.json,
    # my-service_account-prod.json, private_key.pem
    # content aside, firebase-adminsdk-*.json): the
    # component boundary keeps service-accounting.json
    # and private-keyboard.txt ordinary.
    r"(^|[._-])(service[-_]?account|private[-_]?key|"
    r"keyfile|key[-_]?file|adminsdk)([._-]|$)|"
    # Credential key filenames under any name
    # (signing-key.json, encryption_key.pem content
    # aside, master-key.txt, license-key.dat, keypair /
    # keyring stores): the adjective+key component is
    # the credential, whatever the extension.  Ordinary
    # key words (keyboard-layout.txt, monkey-business.md,
    # key-points.txt) have no such component.
    r"(^|[._-])((?:signing|encryption|decryption|"
    r"master|license|licence|activation|session|"
    r"access|auth|api|ssh|gpg|pgp|recovery|backup|"
    r"deploy|github|gitlab|aws|azure|gcp|google|"
    # Security/hardware/wireless key material (crazy289):
    # security-key / hardware-key / wpa-key / hmac-key are
    # the same credential component as signing-key.
    r"security|hardware|wpa|hmac|tls|ssl|"
    r"reset|private)[-_]?keys?|"
    r"keypairs?|key[-_]?pairs?|keyrings?|key[-_]?rings?)"
    r"([._-]|$)|"
    # Authenticator / passkey credential stores (crazy289):
    # authenticator.txt, passkey.json, webauthn/fido2/
    # yubikey exports hold the same second-factor material
    # as 2fa.txt; a guide/setup document keeps its suffix.
    r"(^|[._-])(authenticators?|passkeys?|webauthn|"
    r"fido2|yubikeys?)"
    r"(?![-_](?:guide|setup|app|download)(?:[-_.]|$))"
    r"([._-]|$)|"
    # A vault credential file, not a folder named Vault.
    r"(^|[._-])vaults?\.(?:txt|json|dat|db|kdbx|yaml|yml|ini|cfg|bak|csv)$|"
    r"^auth\.json$|::\$DATA|"
    r"(^|[._-])(pwd|cookies?|sessions?|otp|jwt|bearer|"
    r"keychains?|passcodes?|totp)([._-]|$)|"
    # Passphrase / recovery-phrase / verification-code /
    # security-answer labels, Kerberos keytabs, pgpass,
    # ssh authorized_keys, kubeconfig, and browser credential
    # stores under their real filenames (Firefox logins.json
    # + key4.db, sessionstore, places; Chrome History /
    # Secure Preferences / Top Sites / tab-session files).
    r"passphrase|(recovery|backup)[._-]phrase|"
    r"(verification|security|auth)[._-]code|"
    # Code-plural credential stores (crazy268):
    # access/login/mfa/2fa/one-time codes and pin_codes
    # are the same secret as recovery_codes; the singular
    # pin-code (a postal code) stays ordinary.
    r"(access|login|mfa|2fa|one[-_]?time|otp|totp)"
    r"[._-]codes?(?![a-z])|pin[._-]codes(?![a-z])|"
    r"security[._-]answer|\.keytab$|(^|[._-])keytab([._-]|$)|"
    r"^\.?pgpass$|^authorized_keys$|^kubeconfig$|"
    # Bare 2fa/mfa/login credential stores (crazy273): the
    # repair lane already refused 2fa.txt/mfa.json/login.json
    # as credential data; the file lane copied them. A
    # login-page/guide document keeps its suffix word.
    # Payment-card credential stores (crazy306): cvv /
    # credit-card / debit-card / atm-pin / card-details /
    # card-number hold the same spendable secret as a
    # password; a guide/policy/offer document keeps its
    # suffix word.
    r"(^|[._-])(cvv|cvc|credit[-_]?cards?|debit[-_]?cards?|"
    r"card[-_]?(?:details?|numbers?|pins?)|atm[-_]?pin|"
    r"upi[-_]?pin)"
    r"(?![-_](?:guide|policy|offers?|rewards?)(?:[-_.]|$))"
    r"([._-]|$)|"
    # Identity/banking credential stores (crazy324): bare
    # pin, bank-details/account, pan/aadhar card,
    # login-details and netbanking hold the same spendable
    # or identity secret; a guide/policy document keeps
    # its suffix word, pin-code (postal) stays ordinary.
    r"(^|[._-])(pin(?=\.|$)|bank[-_]?(?:details?|accounts?|"
    r"info)|pan[-_]?cards?|aadha+r[-_]?(?:cards?|numbers?)?|"
    r"login[-_]?details?|net[-_]?banking)"
    r"(?![-_](?:guide|policy|offers?|rewards?|statement)"
    r"(?:[-_.]|$))([._-]|$)|"
    # Payment/identity document stores (crazy342): bare
    # upi, account-number, passport, voter-id, driving
    # licence and ration-card hold the same identity or
    # payment secret; a guide/shop/notes document keeps
    # its suffix word.
    r"(^|[._-])(upi|account[-_]?numbers?|passports?|"
    r"voter[-_]?id|driving[-_]?licen[cs]e|"
    r"ration[-_]?cards?)"
    r"(?![-_](?:guide|policy|offers?|rewards?|shop|notes?)"
    r"(?:[-_.]|$))([._-]|$)|"
    r"^(?:2fa|mfa)(?:\.|$)|"
    r"^logins?\.(?:json|txt|dat|db|yaml|yml|ini|cfg|csv)$|"
    r"^(key4|cert9)\.db$|"
    r"^sessionstore\.|^places\.sqlite$|"
    r"^formhistory\.sqlite$|^history$|"
    r"^secure preferences$|^top sites$|"
    r"^(current|last) (tabs|session)$|"
    r"^\.?my\.cnf$|(^|[._-])privkey([._-]|$)|"
    r"^(netrc|npmrc|pypirc)(\.|$))", re.IGNORECASE)
# Windows reserved device names: creating one reaches a
# device, not a file, whatever the extension.
_RESERVED_NAMES = (
    {"con", "prn", "aux", "nul", "conin$", "conout$",
     "clock$"}
    | {f"com{i}" for i in range(0, 10)}
    | {f"lpt{i}" for i in range(0, 10)})
# Directories that hold credentials wherever they appear.
_SECRET_PARTS = {".ssh", ".aws", ".gnupg", ".azure", ".kube",
                 ".hg", ".svn",
                 ".docker", "system32", "syswow64"}
# (parent, child) pairs that are credential/code-exec locations
# even though each part alone is ordinary.
_SECRET_PAIRS = {(".config", "gcloud"), (".config", "gh"),
                 (".config", "autostart"), (".git", "hooks"),
                 (".git", "config"), ("start menu", "programs")}
# Shell/editor startup files: writing one is code execution at
# next login/shell, reading one leaks aliases/keys. Only refused
# outside the output dir -- a copy inside FRIDAY's own folder is
# inert text the user may legitimately be drafting.
_STARTUP_NAMES = {
    ".bashrc", ".bash_profile", ".bash_login", ".bash_logout",
    ".profile", ".zshrc", ".zprofile", ".zlogin", ".zshenv",
    ".zlogout", "config.fish", ".vimrc", ".gvimrc", ".exrc",
    "microsoft.powershell_profile.ps1", "profile.ps1",
    "crontab", ".crontab",
}
_STARTUP_PARTS = {"startup", "launchagents", "launchdaemons",
                  "cron.d", "cron.daily", "cron.hourly"}


# Default output directory for FRIDAY-created files
DEFAULT_OUTPUT_DIR = Path(os.path.expanduser("~")) / "Documents" / "FRIDAY"

# Bounded I/O: a model-influenced filename must never pull a whole
# huge file into memory/context or write an unbounded blob. Reads
# return at most this many bytes (truncation is reported in the
# evidence); writes over the cap are refused outright.
MAX_READ_BYTES = 1_000_000
MAX_WRITE_BYTES = 16_000_000


class FileTool:
    """Real file operations, confined to explicit allowed roots.

    ``output_dir`` is the primary root (relative names land there).
    ``allowed_roots`` adds workspace/profile roots the caller owns --
    absolute paths inside any root work, everything outside is
    refused. Roots come from the caller/profile, never hard-coded
    personal paths.
    """

    def __init__(self, output_dir: Optional[Union[str, Path]] = None,
                 allowed_roots: Optional[
                     Iterable[Union[str, Path]]] = None,
                 protected_roots: Optional[
                     Iterable[Union[str, Path]]] = None) -> None:
        if output_dir is not None and not isinstance(
                output_dir, (str, Path)):
            raise ValueError("output_dir must be a path")
        if isinstance(output_dir, str) and not output_dir.strip():
            raise ValueError("output_dir must be a non-empty path")
        if isinstance(output_dir, Path) and str(
                output_dir) in ("", "."):
            # Path("") is Path("."): an empty root silently
            # becoming the cwd widens confinement to wherever
            # the process happens to run.
            raise ValueError("output_dir must be a non-empty path")
        self._output_dir = Path(output_dir) if output_dir \
            else DEFAULT_OUTPUT_DIR
        roots = [self._output_dir]
        if isinstance(allowed_roots, (str, Path)):
            allowed_roots = [allowed_roots]
        from itertools import islice
        try:
            _roots_iter = iter(allowed_roots) \
                if allowed_roots is not None else iter(())
        except TypeError:
            raise ValueError(
                "allowed_roots must be paths") from None
        for root in islice(_roots_iter, 32):
            if isinstance(root, (str, Path)) and str(root) \
                    and str(root).strip() not in ("", "."):
                roots.append(Path(root))
        # Resolve once (symlinked roots compare equal to resolved
        # candidates); dedupe preserving order.
        seen = set()
        self._roots = []
        for root in roots:
            resolved = root.expanduser().resolve()
            if resolved not in seen:
                seen.add(resolved)
                self._roots.append(resolved)
        # Protected canonical roots (crazy119): install folder
        # by default + caller/profile roots + env. Writes and
        # deletes inside refuse even approved; reads stay.
        from friday.protected_roots import collect_protected_roots
        _extra = [p for p in protected_roots
                  if isinstance(p, (str, Path)) and str(p)] \
            if isinstance(protected_roots, (list, tuple)) else []
        self._protected_roots = collect_protected_roots(
            extra=_extra)
        # Files this instance created: revising its own fresh
        # output is part of creating it, not clobbering a
        # pre-existing user file. In-memory only; a new process
        # treats every existing file as pre-existing again.
        self._created = {}  # path -> (st_dev, st_ino)

    def _is_created(self, path: Path) -> bool:
        """Own fresh output only while it is still the same file:
        a deleted-then-recreated path is a pre-existing user file."""
        ident = self._created.get(path)
        if ident is None:
            return False
        try:
            st = path.stat()
        except OSError:
            return False
        return (st.st_dev, st.st_ino) == ident

    @staticmethod
    def _sibling_twin(path: Path):
        """Existing sibling that is a case/normalisation twin
        of ``path`` (files25): case-insensitive filesystems and
        normalisation-insensitive tools treat the twin as the
        same file, so creating it is a collision, not a new
        file. Exact-name existence is the caller's check."""
        parent = path.parent
        if not parent.is_dir():
            return None
        # lower(), never casefold() (crazy324): ß must
        # not fold to ss beside the different strasse file.
        folded = unicodedata.normalize(
            "NFC", path.name).lower()
        try:
            entries = parent.iterdir()
        except OSError:
            return None
        for count, entry in enumerate(entries):
            if count > 20000:
                break  # bounded scan; exact checks still apply
            if entry.name != path.name and unicodedata.normalize(
                    "NFC", entry.name).lower() == folded:
                return entry
        return None

    @staticmethod
    def _snapshot(path: Path):
        try:
            st = path.stat()
        except OSError:
            return None
        return (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns)

    @staticmethod
    def _is_readonly(path: Path) -> bool:
        try:
            return path.is_file() and not (
                path.stat().st_mode & 0o222)
        except OSError:
            return False

    def _mark_created(self, path: Path) -> None:
        try:
            st = path.stat()
            self._created[path] = (st.st_dev, st.st_ino)
        except OSError:
            self._created.pop(path, None)
        while len(self._created) > 1000:
            self._created.pop(next(iter(self._created)))

    @property
    def allowed_roots(self) -> tuple:
        return tuple(self._roots)

    def _inside_roots(self, candidate: Path) -> bool:
        return any(candidate == root or root in candidate.parents
                   for root in self._roots)

    @property
    def protected_roots(self) -> tuple:
        return tuple(getattr(self, "_protected_roots", []) or [])

    def _refuse_protected(self, path: Path, what: str) -> None:
        from friday.protected_roots import (
            is_protected, protected_refusal)
        if is_protected(path, self.protected_roots):
            raise ValueError(protected_refusal(what))

    @staticmethod
    def _check_write_size(content: str) -> None:
        if not isinstance(content, str):
            raise ValueError("content must be text")
        if len(content) > MAX_WRITE_BYTES or any(
                0xD800 <= ord(c) <= 0xDFFF for c in content):
            # Surrogates cannot encode: refusing here keeps a
            # failed write from truncating the existing file
            # on its way to the encode error.
            raise ValueError(
                "content must be encodable text within "
                f"{MAX_WRITE_BYTES} bytes")
        if len(content.encode("utf-8")) \
                > MAX_WRITE_BYTES:
            raise ValueError(
                f"refusing write over {MAX_WRITE_BYTES} bytes")

    @staticmethod
    def _refuse_hardlink(path: Path, what: str) -> None:
        if path.is_file() and path.stat().st_nlink > 1:
            raise ValueError(
                f"refusing to {what} a hardlinked file: writing "
                "through one name rewrites every other name")

    def create_file(self, filename: str, content: str = "",
                    approved: bool = False) -> ActionResult:
        """Create a file with content. Infers format from extension.

        Args:
            filename: Name or path inside an allowed root. A bare
                name goes to the output directory.
            content: Text content to write.
            approved: Exact approval to overwrite a pre-existing
                file. Without it, an existing target is left
                untouched and the result asks for approval.
        """
        claimed = None
        claimed_path = None
        with ActionTimer() as timer:
            try:
                self._check_write_size(content)
                path = self._resolve_path(
                    filename, refuse_final_symlink=True)
                self._refuse_protected(path, "writing a file")
                if path.is_dir():
                    raise ValueError(
                        f"refusing to overwrite a directory: "
                        f"{filename!r}")
                if os.path.lexists(path) and approved is not True \
                        and not self._is_created(path):
                    return ActionResult.failed(
                        action="create_file",
                        error=(f"{path.name} already exists; "
                               "overwriting it needs exact "
                               "approval"),
                        target=str(path),
                        error_category="needs_approval",
                        started_at=timer.started_at,
                        duration_ms=timer.duration_ms,
                    )
                existed = os.path.lexists(path)
                if existed:
                    # _resolve_path canonicalises to the
                    # on-disk spelling on case-insensitive
                    # filesystems, so creating report.txt
                    # beside Report.txt looked like revising
                    # our own file. A differently-spelled
                    # twin name is a collision, never a
                    # revision, whoever created the original.
                    _asked = Path(filename).name
                    if _asked != path.name and unicodedata.normalize(
                            "NFC", _asked).lower() == \
                            unicodedata.normalize(
                                "NFC", path.name).lower():
                        raise ValueError(
                            f"refusing to create {_asked!r}: "
                            f"it collides with existing "
                            f"{path.name!r} (case/normalisation "
                            "twin)")
                if not existed:
                    twin = self._sibling_twin(path)
                    if twin is not None:
                        raise ValueError(
                            f"refusing to create {path.name!r}: "
                            f"it collides with existing "
                            f"{twin.name!r} (case/normalisation "
                            "twin)")
                if self._is_readonly(path):
                    raise ValueError(
                        f"{path.name} is read-only; refusing "
                        "to overwrite it (clear the read-only "
                        "attribute first if that is intended)")
                self._refuse_hardlink(path, "overwrite")
                path.parent.mkdir(parents=True, exist_ok=True)
                if not existed:
                    # Claim the new file exclusively (files25):
                    # a victim appearing after the existence
                    # check is preserved, not truncated by the
                    # format writers below.
                    try:
                        with path.open("xb"):
                            pass
                    except FileExistsError:
                        raise ValueError(
                            f"{path.name} appeared during "
                            "creation; refusing to overwrite "
                            "it without exact approval") from None
                    claimed_path = path
                    claimed = self._snapshot(path)

                self._format_note = ""
                ext = path.suffix.lower()
                if ext == ".docx":
                    self._write_docx(path, content)
                elif ext in (".html", ".htm"):
                    self._write_html(path, content)
                elif ext == ".csv":
                    self._write_csv(path, content)
                elif ext == ".xlsx":
                    self._write_xlsx(path, content)
                else:
                    # Plain text (.txt, .md, anything else)
                    path.write_text(content, encoding="utf-8", newline="")

                exists = path.exists()
                if not exists:
                    raise OSError("write did not produce the file")
                size = path.stat().st_size if exists else 0
                if exists and not existed:
                    self._mark_created(path)

                return ActionResult.success(
                    action="create_file",
                    target=str(path),
                    message=(
                        f"Created {path.name} ({size} bytes) "
                        f"at {path}"
                        + (f" ({self._format_note})"
                           if getattr(self, "_format_note", "")
                           else "")),
                    evidence=ActionEvidence(
                        state_changed=True,
                        raw={"path": str(path), "size": size, "exists": exists, "format_note": getattr(self, "_format_note", "")},
                    ),
                    started_at=timer.started_at,
                    duration_ms=timer.duration_ms,
                )
            except Exception as exc:
                _leftover = ""
                if claimed_path is not None and claimed is not None \
                        and self._snapshot(claimed_path) == claimed:
                    try:
                        claimed_path.unlink()
                    except OSError as cleanup_exc:
                        # The claimed file we created is still
                        # there; the failure must say so.
                        _leftover = (
                            "; cleanup failed, created file "
                            f"left at {claimed_path}: "
                            f"{exc_note(cleanup_exc)}")
                return ActionResult.failed(
                    action="create_file",
                    error=exc_note(exc) + _leftover,
                    target=filename,
                    error_category="file_error",
                    started_at=timer.started_at,
                    duration_ms=timer.duration_ms,
                )

    def read_file(self, filename: str) -> ActionResult:
        """Read a file's contents, bounded to MAX_READ_BYTES.

        A larger file returns its first bounded chunk with
        ``truncated`` evidence -- never the whole file in memory.
        """
        with ActionTimer() as timer:
            try:
                path = self._resolve_path(filename)
                if path.is_file() and path.stat().st_nlink > 1:
                    # A hardlink's other name may be a secret
                    # file; the name check cannot see it.
                    return ActionResult.failed(
                        action="read_file",
                        error="refusing to read a hardlinked file",
                        target=filename,
                        error_category="invalid_input",
                        started_at=timer.started_at,
                        duration_ms=timer.duration_ms,
                    )
                if not path.is_file():
                    return ActionResult.failed(
                        action="read_file",
                        error=f"File not found: {path}",
                        target=filename,
                        error_category="not_found",
                        started_at=timer.started_at,
                        duration_ms=timer.duration_ms,
                    )
                size = path.stat().st_size
                with path.open("rb") as handle:
                    raw = handle.read(MAX_READ_BYTES + 1)
                truncated = len(raw) > MAX_READ_BYTES
                try:
                    content = raw[:MAX_READ_BYTES].decode("utf-8")
                    lossy = False
                except UnicodeDecodeError:
                    content = raw[:MAX_READ_BYTES].decode(
                        "utf-8", errors="replace")
                    lossy = True
                message = content[:3000]
                if len(content) > 3000 and not truncated:
                    message += (f"\n[truncated: showing first 3000 of "
                                f"{len(content)} chars]")
                if truncated:
                    message += (f"\n[truncated: showing first "
                                f"{MAX_READ_BYTES} of {size} bytes]")
                if lossy:
                    message += ("\n[lossy: invalid UTF-8 replaced; "
                                "content is not byte-exact]")
                return ActionResult.success(
                    action="read_file",
                    target=str(path),
                    message=message,
                    evidence=ActionEvidence(raw={
                        "path": str(path), "length": len(content),
                        "size": size, "truncated": truncated,
                        "lossy": lossy}),
                    started_at=timer.started_at,
                    duration_ms=timer.duration_ms,
                )
            except Exception as exc:
                return ActionResult.failed(
                    action="read_file", error=exc_note(exc), target=filename,
                    started_at=timer.started_at, duration_ms=timer.duration_ms,
                )

    def write_file(self, filename: str, content: str,
                   approved: bool = False) -> ActionResult:
        """Write a file; overwriting a pre-existing file needs
        exact approval (``approved=True``), creating a new one or
        revising this tool's own fresh output does not."""
        return self.create_file(filename, content,
                                approved=approved)

    def append_file(self, filename: str, content: str) -> ActionResult:
        """Append content to a file inside an allowed root."""
        with ActionTimer() as timer:
            try:
                self._check_write_size(content)
                path = self._resolve_path(
                    filename, refuse_final_symlink=True)
                self._refuse_protected(path, "appending to a file")
                if path.is_dir():
                    raise ValueError(
                        f"refusing to append to a directory: "
                        f"{filename!r}")
                if not content:
                    raise ValueError("append content is empty")
                snapshot = self._snapshot(path)
                if path.is_file() and path.stat().st_nlink > 1:
                    # Appending writes through every hardlink
                    # name; the other name may be a secret file
                    # (the read lane already refuses hardlinks).
                    raise ValueError(
                        "refusing to append to a hardlinked file")
                if not os.path.lexists(path):
                    twin = self._sibling_twin(path)
                    if twin is not None:
                        raise ValueError(
                            f"refusing to create {path.name!r}: "
                            f"it collides with existing "
                            f"{twin.name!r} (case/normalisation "
                            "twin)")
                if self._is_readonly(path):
                    raise ValueError(
                        f"{path.name} is read-only; refusing "
                        "to append to it")
                existed = os.path.lexists(path)
                if existed and path.is_file() and \
                        path.stat().st_size + len(
                            content.encode("utf-8")) > MAX_WRITE_BYTES:
                    raise ValueError("append would exceed write cap")
                path.parent.mkdir(parents=True, exist_ok=True)
                if snapshot is not None and not existed:
                    raise ValueError(
                        f"{path.name} vanished during append "
                        "preparation; refusing to recreate it")
                if existed:
                    if self._snapshot(path) != snapshot:
                        raise ValueError(
                            f"{path.name} changed during "
                            "append preparation; refusing to "
                            "append to a different file")
                else:
                    try:
                        with path.open("xb"):
                            pass
                    except FileExistsError:
                        raise ValueError(
                            f"{path.name} appeared during "
                            "append; refusing to append to "
                            "an unapproved file") from None
                with open(path, "a", encoding="utf-8") as f:
                    f.write(content)
                if not existed:
                    self._mark_created(path)
                return ActionResult.success(
                    action="append_file", target=str(path),
                    message=f"Appended to {path.name}",
                    evidence=ActionEvidence(state_changed=True, raw={"path": str(path)}),
                    started_at=timer.started_at, duration_ms=timer.duration_ms,
                )
            except Exception as exc:
                return ActionResult.failed(
                    action="append_file", error=exc_note(exc), target=filename,
                    started_at=timer.started_at, duration_ms=timer.duration_ms,
                )

    def delete_file(self, filename: str,
                    approved: bool = False) -> ActionResult:
        """Recycle a file -- exact approval required, always.

        Delete sits on the autonomy hard floor; this tool enforces
        it at the point of effect too, so no caller can recycle a
        file (even one this tool created) without the approval
        lane's explicit yes. Never a permanent delete.
        """
        with ActionTimer() as timer:
            try:
                path = self._resolve_path(
                    filename, refuse_final_symlink=True)
                self._refuse_protected(path, "deleting a file")
                if path.is_dir():
                    raise ValueError(
                        f"refusing to recycle a directory: "
                        f"{filename!r}")
                if path.exists():
                    if approved is not True:
                        return ActionResult.failed(
                            action="delete_file",
                            error=(f"recycling {path.name} needs "
                                   "exact approval"),
                            target=str(path),
                            error_category="needs_approval",
                            started_at=timer.started_at,
                            duration_ms=timer.duration_ms,
                        )
                    # Recycle, never permanent delete.  The
                    # recycle dir itself must not be a link
                    # out of the output root: recycling
                    # through it would move the file outside
                    # confinement under a success claim.
                    _recycle = self._output_dir / ".recycle"
                    if _recycle.is_symlink() or (
                            _recycle.exists()
                            and self._roots[0] not in
                            _recycle.resolve().parents
                            and _recycle.resolve()
                            != self._roots[0]):
                        raise ValueError(
                            "refusing to recycle through a "
                            "linked recycle directory")
                    from friday.windows.shell import FileOperator
                    FileOperator(
                        recycle_dir=_recycle
                    ).recycle(path)
                    if path.exists():
                        raise OSError("recycle did not remove the file")
                    self._created.pop(path, None)
                    return ActionResult.success(
                        action="delete_file", target=str(path),
                        message=f"Deleted {path.name}",
                        evidence=ActionEvidence(state_changed=True),
                        started_at=timer.started_at, duration_ms=timer.duration_ms,
                    )
                return ActionResult.failed(
                    action="delete_file", error="File not found", target=filename,
                    error_category="not_found",
                    started_at=timer.started_at, duration_ms=timer.duration_ms,
                )
            except Exception as exc:
                return ActionResult.failed(
                    action="delete_file", error=exc_note(exc), target=filename,
                    started_at=timer.started_at, duration_ms=timer.duration_ms,
                )

    def _resolve_path(self, filename: str,
                      refuse_final_symlink: bool = False) -> Path:
        """Resolve inside an allowed root only.

        Relative names land in the output directory; absolute
        paths are honoured only when they resolve (symlinks
        followed) inside the output directory or a configured
        workspace/profile root. ``..``, symlink and absolute
        escapes are refused: this tool is driven by
        model-influenced filenames and must never read/write
        secrets or arbitrary user files."""
        # Windows spellings that reach a different object than
        # the name suggests, checked on the raw spelling
        # before resolve() can normalise them away: NTFS
        # alternate data streams ("notes.txt:evil",
        # "file.txt::$DATA"), trailing dots/spaces Windows
        # strips ("notes.txt ", "notes.txt."), and reserved
        # device names (CON, NUL, COM1, ...).
        # UNC / device / rooted spellings ("//host/share",
        # "\\\\host\\share", mixed "/\\host", "\\windows\\x",
        # drive-relative "C:notes.txt") reach a network share,
        # a device, or another drive's cwd -- never the output
        # dir the name suggests.  Refuse on the raw spelling:
        # resolve() normalises "//host/share" to a plain
        # absolute path and the escape becomes invisible.
        if not isinstance(filename, (str, Path)) or not str(filename).strip() \
                or len(str(filename)) > 4096:
            raise ValueError("filename must be a non-empty path")
        raw_name = str(filename).strip()
        if re.match(r"[/\\]{2}", raw_name) or \
                raw_name.startswith("\\") or \
                re.match(r"[A-Za-z]:(?![/\\])", raw_name):
            raise ValueError(
                f"refusing UNC/rooted path: {filename!r}")
        # Drive-absolute spelling ("C:\Windows\win.ini",
        # "C:/Users/.../notes.txt") only names that path on
        # Windows.  Elsewhere Path treats it as a relative
        # name, so creating it would fake success with a
        # literal backslash file inside the output dir --
        # refuse the spelling instead of pretending.  On
        # Windows the allowed-root confinement below decides.
        if re.match(r"[A-Za-z]:[/\\]", raw_name) \
                and os.name != "nt":
            raise ValueError(
                f"refusing Windows drive path on this "
                f"platform: {filename!r}")
        raw_parts = re.split(r"[/\\]+", str(filename))
        # Meaningful raw components (drive/empty/"." dropped,
        # ".." kept as a spelling slot) and the positions of
        # any 8.3 short-name components among them.  The 8.3
        # verdict is deferred until the resolved candidate
        # and its containing root are known (below): a short
        # component inside the root aliases a long name the
        # secret/reserved checks cannot see, but a short
        # component that merely spells the configured root
        # or an ancestor of it (RUNNER~1 under Windows TEMP,
        # a long profile name's short form) is how the
        # caller's own root is named -- refusing it made a
        # just-created file unreadable through this same
        # tool whenever created_files kept that spelling
        # (run62).
        _raw_components = []
        _component_index = {}
        for _i, _p in enumerate(raw_parts):
            if not _p or _p == ".":
                continue
            if _i == 0 and re.fullmatch(r"[A-Za-z]:", _p):
                continue  # drive letter
            _component_index[_i] = len(_raw_components)
            _raw_components.append(_p)
        _short_name_positions = []
        for index, part in enumerate(raw_parts):
            if not part or part in (".", ".."):
                continue
            if index == 0 and re.fullmatch(r"[A-Za-z]:", part):
                continue  # drive letter
            if ":" in part:
                raise ValueError(
                    f"refusing alternate-data-stream path: "
                    f"{filename!r}")
            # Windows-invalid filename characters, checked on
            # every component on every platform: wildcards and
            # shell/redirection punctuation ("file?.txt",
            # "a*b.txt", 'x"y.txt') can never be the file the
            # name claims to be on the target PC.
            if any(c in part for c in '<>"|?*') or \
                    any(ord(c) < 32 for c in part):
                raise ValueError(
                    f"refusing Windows-invalid filename: "
                    f"{filename!r}")
            if part != part.rstrip(". "):
                raise ValueError(
                    f"refusing trailing dot/space filename: "
                    f"{filename!r}")
            # Leading space/tab: Windows strips/mangles it, so
            # " notes.txt" is not the name it looks like (the
            # trailing case above was already refused).
            if part != part.lstrip(" \t"):
                raise ValueError(
                    f"refusing leading space filename: "
                    f"{filename!r}")
            # NTFS 8.3 short-name spelling ("PASSWO~1.txt",
            # "CREDEN~1.json") aliases a long name the secret/
            # reserved checks cannot see; the named object is
            # not provably the object reached.  Recorded here,
            # refused below when the short component lies
            # inside the allowed root; a short component in
            # the root's own prefix spelling is the caller's
            # configured root, not a model-chosen alias.
            if re.fullmatch(r"[^.~]{1,6}~\d+(\..*)?", part):
                _short_name_positions.append(
                    _component_index[index])
            # "aux .txt": Windows strips the space before the
            # dot, so the stem is the reserved device name
            # even though the raw stem carries a trailing space.
            # Superscript digits fold too: COM\u00b9/LPT\u00b2
            # are reserved device spellings on Windows.
            _stem = part.split(".")[0].strip().lower().translate(
                {0xB9: "1", 0xB2: "2", 0xB3: "3"})
            if _stem in _RESERVED_NAMES:
                raise ValueError(
                    f"refusing reserved device filename: "
                    f"{filename!r}")
        root = self._roots[0]
        # Backslash is a separator on the target (Windows)
        # whatever this host is: "..\\escape.txt" must resolve
        # as an escape and be refused, and "sub\\note.txt"
        # must land in sub/, not as one literal-backslash file
        # faking success inside the output dir.
        _name = str(filename).replace("\\", "/")
        p = Path(_name).expanduser()
        if refuse_final_symlink:
            # Writing/recycling through a final-component link
            # mutates its target, not the named (approved)
            # object.  Name the target explicitly instead.
            _named = p if p.is_absolute() else self._roots[0] / p
            if _named.is_symlink():
                raise ValueError(
                    "refusing to write/recycle through a "
                    f"symlink: {filename!r}; name its target "
                    "explicitly")
        # resolve() follows symlinks, so a link inside a root
        # pointing outside resolves outside and is refused --
        # the check is on the real target, never the spelling.
        candidate = p.resolve() if p.is_absolute() \
            else (root / p).resolve()
        if not self._inside_roots(candidate):
            raise ValueError(
                f"path outside the allowed JARVIS roots: "
                f"{filename!r}")
        if _short_name_positions:
            # The inside-root tail of the raw spelling is
            # its last len(rel) components (resolve() expands
            # each short component to exactly one long
            # component, so spelling slots align from the
            # end; symlink/home expansion only ever makes
            # the tail start earlier, i.e. more conservative).
            # A short component in that tail aliases an
            # object inside the root and is refused; one
            # before it only spells the root/its ancestors,
            # and the resolved candidate has already proven
            # confinement, with the secret/reserved checks
            # below still judging the resolved name.
            _best_rel_len = None
            for _root in self._roots:
                try:
                    _rel_len = len(
                        candidate.relative_to(_root).parts)
                except ValueError:
                    continue
                if _best_rel_len is None or \
                        _rel_len < _best_rel_len:
                    _best_rel_len = _rel_len
            _tail_start = len(_raw_components) - \
                (_best_rel_len or 0)
            if any(_pos >= _tail_start
                   for _pos in _short_name_positions):
                raise ValueError(
                    f"refusing 8.3 short-name path: "
                    f"{filename!r}")
        inside_output = candidate == root or \
            root in candidate.parents
        lowered = [part.lower() for part in candidate.parts]
        parts = set(lowered)
        pairs = set(zip(lowered, lowered[1:]))
        if parts & _SECRET_PARTS or pairs & _SECRET_PAIRS or \
                str(candidate).replace("\\", "/").startswith(
                    ("/etc/", "/proc/", "/sys/", "/dev/")):
            raise ValueError(
                f"refusing system/credential path: {filename!r}")
        # Windows spellings that reach the same file: trailing
        # dots/spaces and NTFS alternate-data-stream suffixes.
        name = candidate.name.lower().split(":")[0].rstrip(". ")
        # Secret-bearing parent directory inside the root
        # ("credentials/notes.txt") is refused too; ancestors
        # above the configured root are the caller's choice.
        _rel_parts = []
        for _root in self._roots:
            try:
                _rel = candidate.relative_to(_root)
            except ValueError:
                continue
            if not _rel_parts or len(_rel.parts) < len(_rel_parts):
                _rel_parts = list(_rel.parts)
        if any(_SECRET_NAME.search(part.lower())
               for part in _rel_parts[:-1]):
            raise ValueError(
                f"refusing secret-bearing directory: {filename!r}")
        if _SECRET_NAME.search(name):
            raise ValueError(
                f"refusing secret-bearing filename: {filename!r}")
        # Repository internals are never FileTool territory,
        # even inside a configured workspace root: git state
        # goes through the terminal git lane.
        if ".git" in parts:
            raise ValueError(
                f"refusing repository-internal path: "
                f"{filename!r}")
        # .gitmodules/.gitattributes in a workspace root are
        # repo config (submodule URLs / filter drivers), not
        # ordinary documents.  A startup-file draft inside
        # the output directory is
        # inert text; the same name in a workspace/profile root
        # may be the real thing, so it stays refused there.
        if not inside_output and (
                name in _STARTUP_NAMES
                or name in (".gitmodules", ".gitattributes")
                or parts & _STARTUP_PARTS):
            raise ValueError(
                f"refusing startup path outside the JARVIS "
                f"output directory: {filename!r}")
        return candidate

    def _write_docx(self, path: Path, content: str) -> None:
        """Write a .docx file. Uses python-docx if available, else plain text."""
        try:
            from docx import Document
            doc = Document()
            for line in content.split("\n"):
                doc.add_paragraph(line)
            doc.save(str(path))
        except ImportError:
            # No python-docx — write as .txt alongside, unless
            # that sibling pre-exists: a fallback must never
            # clobber a file the overwrite gate did not clear.
            txt_path = path.with_suffix(".txt")
            if txt_path.is_symlink():
                raise ValueError(
                    "refusing fallback write through a symlink")
            self._refuse_hardlink(txt_path, "overwrite")
            if not os.path.lexists(txt_path) \
                    or self._is_created(txt_path):
                txt_path.write_text(content, encoding="utf-8", newline="")
                self._mark_created(txt_path)
            self._format_note = "docx library unavailable: plain text, not a real .docx"
            path.write_text(content, encoding="utf-8", newline="")

    def _write_html(self, path: Path, content: str) -> None:
        """Write an HTML file."""
        import html as _html
        html = "<!doctype html><html><head><meta charset='utf-8'></head><body>"
        for para in content.split("\n"):
            if para.strip():
                html += f"<p>{_html.escape(para)}</p>"
        html += "</body></html>"
        path.write_text(html, encoding="utf-8", newline="")

    def _parse_rows(self, content: str) -> list:
        """Best-effort parse of LLM text into tabular rows.

        Handles markdown tables (| a | b |), comma/tab separated lines, and
        falls back to one column per line. Returns a list of row-lists.
        """
        rows = []
        for line in content.splitlines():
            line = line.strip()
            if not line:
                continue
            # Skip markdown table separator rows like |---|---|
            if set(line) <= set("|-: "):
                continue
            if "|" in line:
                cells = [c.strip() for c in line.strip("|").split("|")]
            elif "\t" in line:
                cells = [c.strip() for c in line.split("\t")]
            elif "," in line:
                cells = [c.strip() for c in line.split(",")]
            else:
                cells = [line]
            cells = [("'" + c) if c[:1] in ("=", "+", "-", "@", "\t", "\r")
                     else c for c in cells]
            rows.append(cells)
        return rows or [[content]]

    def _write_csv(self, path: Path, content: str) -> None:
        """Write a real CSV file from LLM content."""
        import csv
        rows = self._parse_rows(content)
        with path.open("w", newline="", encoding="utf-8") as f:
            writer = csv.writer(f)
            writer.writerows(rows)

    def _write_xlsx(self, path: Path, content: str) -> None:
        """Write a real .xlsx if openpyxl is available; else fall back to CSV."""
        rows = self._parse_rows(content)
        try:
            from openpyxl import Workbook
            wb = Workbook()
            ws = wb.active
            for row in rows:
                ws.append(row)
            wb.save(str(path))
        except ImportError:
            # No openpyxl — write CSV content under the .xlsx path so a real,
            # openable tabular file still exists (and a .csv sibling,
            # unless that sibling pre-exists uncleared).
            csv_path = path.with_suffix(".csv")
            if csv_path.is_symlink():
                raise ValueError(
                    "refusing fallback write through a symlink")
            self._refuse_hardlink(csv_path, "overwrite")
            if not os.path.lexists(csv_path) \
                    or self._is_created(csv_path):
                self._write_csv(csv_path, content)
                self._mark_created(csv_path)
            self._format_note = "xlsx library unavailable: CSV text, not a real .xlsx"
            self._write_csv(path, content)
