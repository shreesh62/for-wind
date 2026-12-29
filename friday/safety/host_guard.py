"""Host-spoof / SSRF host-shape guards shared by the safety
fetch lane and the generic URL resolver.  Lives in safety so
the safety import boundary (stdlib + events + safety only)
holds; the resolver imports these, never the reverse.
"""
from __future__ import annotations

import ipaddress
import re

_CONFUSABLE_SCRIPTS = ("CYRILLIC", "GREEK", "ARMENIAN", "CHEROKEE")
_WILDCARD_LOCAL_HOSTS = ("lvh.me", "localtest.me", "vcap.me")


def _mixed_script_spoof(host: str) -> bool:
    """True when one label mixes Latin with a confusable script
    (Cyrillic/Greek/...), in unicode or punycode spelling: it
    renders as a familiar Latin name and navigates elsewhere.
    A pure single-script IDN label is a real name, not a spoof."""
    import unicodedata
    for label in host.rstrip(".").split("."):
        text = label
        if label.lower().startswith("xn--"):
            try:
                text = label.encode("ascii").decode("idna")
            except (UnicodeError, ValueError):
                return True  # undecodable punycode: unprovable
        scripts = set()
        for ch in text:
            if not ch.isalpha() or ord(ch) < 128:
                if ch.isascii() and ch.isalpha():
                    scripts.add("LATIN")
                continue
            name = unicodedata.name(ch, "")
            for script in _CONFUSABLE_SCRIPTS + ("LATIN",):
                if name.startswith(script):
                    scripts.add(script)
                    break
        if "LATIN" in scripts and len(scripts) > 1:
            return True
    return False


def _embedded_ip_host(host: str):
    """IPv4 embedded in a wildcard-DNS hostname, or None.

    ``127.0.0.1.nip.io``, ``10-0-0-1.example.com`` and
    ``2130706433.example.com`` resolve to the embedded
    address through public wildcard DNS, so the literal-host
    check must judge that address, not the dotted name.
    Only an embedding with a real suffix counts; a small
    numeric label (``12345.example.com``) is a name. The
    embedding may sit after other labels
    (``app.127.0.0.1.nip.io``, crazy195): wildcard DNS
    resolves the whole name to the embedded address however
    many labels precede it, so every window/label is judged
    and a non-global candidate wins over a global one.
    """
    labels = host.lower().rstrip(".").split(".")
    if len(labels) < 3:
        return None
    candidates = []

    def _part(label):
        # One inet_aton part: decimal, octal (leading 0) or
        # hex (0x) spelling of the same octet (crazy233:
        # 0177.0.0.1 / 0x7f.0.0.1 embedded judged decimal
        # 177 / not numeric at all and passed).
        try:
            if re.fullmatch(r"0x[0-9a-f]{1,2}", label):
                return int(label, 16)
            if label.isdigit() and len(label) <= 4:
                if len(label) > 1 and label.startswith("0"):
                    return int(label, 8)
                return int(label)
        except ValueError:
            return None
        return None

    # Dotted quad as any four consecutive labels, with at
    # least one suffix label after it.
    for start in range(len(labels) - 4):
        window = [_part(label)
                  for label in labels[start:start + 4]]
        if all(v is not None and v <= 255 for v in window):
            candidates.append(ipaddress.IPv4Address(
                bytes(window)))
    # Short inet_aton forms as a maximal numeric run
    # (127.1 / 10.1 / 192.168.1 embedded, crazy233): a run
    # inside a longer numeric run is a sub-window of that
    # address, not a second embedding, so only maximal
    # runs of two/three parts count. A global short form
    # (1.2.3) stays a real destination like a global quad.
    i = 0
    while i < len(labels):
        if _part(labels[i]) is None:
            i += 1
            continue
        j = i
        while j < len(labels) and _part(labels[j]) is not None:
            j += 1
        run = [_part(label) for label in labels[i:j]]
        if len(run) in (2, 3) and j < len(labels) and all(
                v <= 255 for v in run):
            octets = [run[0], 0, 0, run[1]] \
                if len(run) == 2 else \
                [run[0], run[1], 0, run[2]]
            candidates.append(ipaddress.IPv4Address(
                bytes(octets)))
        i = j
    for label in labels[:-2]:
        # Dashed quad in one label: 10-0-0-1.example.com.
        # Dashed short forms (127-1 / 192-168-1, crazy267)
        # embed the same inet_aton address as their dotted
        # twins; a global dashed form stays a destination.
        # Affix-glued dashed quad (crazy305): a label
        # prefix/suffix around the quad (foo-127-0-0-1,
        # 127-0-0-1-foo, a192-168-0-1, 192-168-0-1a)
        # resolves through wildcard DNS to the same
        # embedded address; judge every 4-part window,
        # stripping an alpha affix glued to an outer octet.
        raw_parts = label.split("-")
        for start in range(len(raw_parts) - 3):
            window = list(raw_parts[start:start + 4])
            window[0] = re.sub(r"^[a-z]+(?=\d)", "",
                               window[0])
            window[3] = re.sub(r"(?<=\d)[a-z]+$", "",
                               window[3])
            vals = [_part(part) for part in window]
            if all(v is not None and v <= 255
                   for v in vals):
                candidates.append(ipaddress.IPv4Address(
                    bytes(vals)))
        parts = [_part(part) for part in label.split("-")]
        if len(parts) == 4 and all(
                v is not None and v <= 255 for v in parts):
            candidates.append(ipaddress.IPv4Address(
                bytes(parts)))
        elif len(parts) in (2, 3) and all(
                v is not None and v <= 255 for v in parts):
            octets = [parts[0], 0, 0, parts[1]] \
                if len(parts) == 2 else \
                [parts[0], parts[1], 0, parts[2]]
            candidates.append(ipaddress.IPv4Address(
                bytes(octets)))
        # Short dashed forms with an affix label around
        # them (crazy323): foo-127-1 / 127-1-foo / a127-1
        # embed the same inet_aton address as 127-1.
        for _width in (2, 3):
            for _start in range(len(raw_parts) - _width + 1):
                _window = list(
                    raw_parts[_start:_start + _width])
                _window[0] = re.sub(r"^[a-z]+(?=\d)", "",
                                    _window[0])
                _window[-1] = re.sub(r"(?<=\d)[a-z]+$", "",
                                     _window[-1])
                _vals = [_part(part) for part in _window]
                if all(v is not None and v <= 255
                       for v in _vals):
                    _octets = [_vals[0], 0, 0, _vals[1]] \
                        if _width == 2 else \
                        [_vals[0], _vals[1], 0, _vals[2]]
                    candidates.append(
                        ipaddress.IPv4Address(bytes(_octets)))
        # Integer / hex / octal spelling of the whole
        # address (017700000001 is 127.0.0.1 in octal).
        # Affix-glued (crazy323): foo-2130706433,
        # 2130706433-foo and a2130706433 embed the same
        # integer address; judge every hyphen part with an
        # alpha affix stripped, like the dashed quad.
        for _part_label in raw_parts:
            _stripped = re.sub(r"^[a-z]+(?=\d)", "",
                               _part_label)
            _stripped = re.sub(r"(?<=\d)[a-z]+$", "",
                               _stripped)
            # Judge the unstripped spelling too (crazy341):
            # a hex label starting with a letter (c0a80101)
            # loses its first octet to the affix strip.
            for _spelling in {_part_label, _stripped}:
                value = None
                if _spelling.isdigit() \
                        and len(_spelling) >= 8:
                    try:
                        value = int(_spelling, 8) \
                            if _spelling.startswith("0") \
                            else int(_spelling)
                    except ValueError:
                        value = None
                elif re.fullmatch(r"0x[0-9a-f]{7,8}",
                                  _spelling):
                    value = int(_spelling, 16)
                elif re.fullmatch(r"[0-9a-f]{8}",
                                  _spelling) \
                        and re.search(r"[a-f]", _spelling):
                    # Bare hex-integer spelling (crazy341):
                    # 7f000001 / c0a80101 embed the same
                    # address as 0x7f000001; an all-digit
                    # label stays the decimal/octal lane
                    # and a global hex label stays a
                    # destination.
                    value = int(_spelling, 16)
                if value is not None and \
                        0x01000000 <= value <= 0xFFFFFFFF:
                    candidates.append(
                        ipaddress.IPv4Address(value))
    for candidate in candidates:
        if not candidate.is_global:
            return candidate
    return candidates[0] if candidates else None


def _wildcard_local_host(host: str) -> bool:
    lowered = host.lower().rstrip(".")
    return lowered.endswith(".localhost") or any(
        lowered == name or lowered.endswith("." + name)
        for name in _WILDCARD_LOCAL_HOSTS)
