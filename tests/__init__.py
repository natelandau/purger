"""Tests for purger.

Plugins read the folder of their tool from the environment when they are
imported, so the variables of the developer's shell are dropped here, before
any test module or `conftest.py` imports purger. Only what the test run itself
needs is kept, so a variable that a future plugin reads is dropped too.
"""

import os

_KEPT = frozenset(
    {"CI", "COLUMNS", "HOME", "LANG", "LINES", "LOGNAME", "NO_COLOR", "OLDPWD", "PATH", "PWD"}
    | {"SHELL", "TEMP", "TERM", "TMP", "TMPDIR", "USER", "VIRTUAL_ENV"}
)
_KEPT_PREFIXES = ("COV", "LC_", "PY")

for _name in list(os.environ):
    if _name not in _KEPT and not _name.startswith(_KEPT_PREFIXES):
        del os.environ[_name]
