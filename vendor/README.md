# Bundled Python packages

`tools/build_release.py` unpacks every wheel in this folder into `st_geometry_provider/ext/` inside the
release zip, so the plugin can use python-oracledb in a QGIS that does not ship it. Nothing is
installed: on load the plugin adds `ext/` to the end of Python's path, and only when `import oracledb`
fails and the bundle matches the running Python (tag in `ext/PYTHON_TAG`). QGIS's own packages
always win; uninstalling the plugin removes the bundle.

| Wheel | Why | SHA-256 (PyPI) |
|---|---|---|
| `oracledb-3.3.0-cp312-cp312-win_amd64.whl` | the driver (thin and thick mode) | `be81e3afe79f6c8ece79a86d6067ad1572d2992ce1c590a086f3755a09535eb4` |
| `cryptography-45.0.7-cp37-abi3-win_amd64.whl` | needed by python-oracledb's thin mode | `7285a89df4900ed3bfaad5679b1e668cb4b38a8de1ccbfc84b05f34512da0a90` |
| `cffi-1.17.1-cp312-cp312-win_amd64.whl` | needed by cryptography (QGIS 4.4 does not ship it) | `51392eae71afec0d0c8fb1a53b204dbb3bcabcb3c9b807eedf3e1e6ccf2de903` |
| `pycparser-2.22-py3-none-any.whl` | needed by cffi | `c3702b6d3dd8c7abc1afa565d7e63d53a1d0bd86cdc24edd75470f4de499cfcc` |

Downloaded from pypi.org. Licenses: python-oracledb UPL-1.0 or Apache-2.0, cryptography Apache-2.0 or
BSD-3-Clause, cffi MIT, pycparser BSD-3-Clause (license files are kept in the `*.dist-info` folders inside `ext/`).

**Why these versions:** a clean QGIS 4.4 (Python 3.12, Windows 64-bit) has none of these packages. Some
installs carry older `cffi` 1.16 / `typing_extensions` 4.12 in the user's own Python folder, which come first
on the path - so the versions are chosen to work with those too: cryptography 45 (46+ needs cffi 2.0) and
python-oracledb 3.3 (3.4+ needs typing_extensions 4.14). Without cffi the plugin still works: thin mode
fails, thick mode (QGIS's Oracle client) is tried, then the Qt OCI driver.

**Another QGIS / Python version:** the wheels are built for one Python (`cp312`, `win_amd64`). For another
QGIS Python, replace them with the matching wheels (same rules: check `Requires-Dist` in each wheel's
`METADATA` against the versions in QGIS's Python) and rebuild. With a mismatch the plugin ignores the bundle
and uses the Qt OCI driver.
