"""JARVIS - personal assistant that answers and acts.

One singular JARVIS. The import package keeps its historical name
``friday`` for migration safety; ``import jarvis`` is the public
alias and JARVIS_* environment variables mirror the legacy FRIDAY_*
names (either works, JARVIS_ wins).
Observe -> Understand -> Plan -> Act -> Verify -> Learn.
"""

import os as _os

for _k, _v in list(_os.environ.items()):
    if _k.startswith("FRIDAY_"):
        _os.environ.setdefault("JARVIS_" + _k[7:], _v)
for _k, _v in list(_os.environ.items()):
    if _k.startswith("JARVIS_"):
        # JARVIS_ wins: a stale differing FRIDAY_ twin must not
        # keep the legacy value alive under the new name's nose.
        _os.environ["FRIDAY_" + _k[7:]] = _v

__version__ = "0.1.0"
