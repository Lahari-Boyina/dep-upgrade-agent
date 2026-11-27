# Dependency upgrade report — 2026-11-27 12:24

Branch: `deps/upgrade-20261127-122426`

✅ upgraded: 2 · ↩️ rolled_back: 2

| | Package | From | To | Bump | Security | Result |
|---|---|---|---|---|---|---|
| ✅ | requests (pip) | 2.25.0 | 2.34.2 | minor | PYSEC-2023-74, PYSEC-2026-1872, PYSEC-2026-1873, PYSEC-2026-2275 | upgraded 1e14301  |
| ↩️ | pytest (pip) | 8.0.0 | 9.2.0 | major | PYSEC-2026-1845 | rolled_back tests failed |
| ✅ | six (pip) | 1.15.0 | 1.17.0 | minor | — | upgraded e8ffc26  |
| ↩️ | packaging (pip) | 20.9 | 26.4 | major | — | rolled_back tests failed |

## Why `pytest` was not upgraded
```
==================================== ERRORS ====================================
______________________ ERROR collecting tests/test_app.py ______________________
ImportError while importing test module '/home/claude/demo-py/tests/test_app.py'.
Hint: make sure your test modules/packages have valid Python names.
Traceback:
/usr/local/lib/python3.13/importlib/__init__.py:88: in import_module
    return _bootstrap._gcd_import(name[level:], package, level)
           ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
tests/test_app.py:1: in <module>
    from app import is_legacy, ua
app.py:2: in <module>
    from packaging.version import parse, LegacyVersion  # LegacyVersion removed in packaging 22
    ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
E   ImportError: cannot import name 'LegacyVersion' from 'packaging.version' (/home/claude/demo-py/.venv/lib/python3.13/site-packages/packaging/version.py)
=========================== short test summary info ============================
ERROR tests/test_app.py
!!!!!!!!!!!!!!!!!!!! Interrupted: 1 error during collection !!!!!!!!!!!!!!!!!!!!
1 error in 0.14s
```

## Why `packaging` was not upgraded
```
==================================== ERRORS ====================================
______________________ ERROR collecting tests/test_app.py ______________________
ImportError while importing test module '/home/claude/demo-py/tests/test_app.py'.
Hint: make sure your test modules/packages have valid Python names.
Traceback:
/usr/local/lib/python3.13/importlib/__init__.py:88: in import_module
    return _bootstrap._gcd_import(name[level:], package, level)
tests/test_app.py:1: in <module>
    from app import is_legacy, ua
app.py:2: in <module>
    from packaging.version import parse, LegacyVersion  # LegacyVersion removed in packaging 22
E   ImportError: cannot import name 'LegacyVersion' from 'packaging.version' (/home/claude/demo-py/.venv/lib/python3.13/site-packages/packaging/version.py)
=========================== short test summary info ============================
ERROR tests/test_app.py
!!!!!!!!!!!!!!!!!!!! Interrupted: 1 error during collection !!!!!!!!!!!!!!!!!!!!
1 error in 0.12s
```
