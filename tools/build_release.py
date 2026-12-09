"""Build releases/st_geometry_provider-<version>.zip (QGIS > Plugins > Install from ZIP).

Usage:  python tools/build_release.py [path/to/connections.json]

The version is read from metadata.txt. The zip contains the plugin folder st_geometry_provider/
with the plugin files only (no tests, docs sources, tools or releases). An optional
connections.json is bundled for distribution inside your own network; it is never part of
the repository. Without it, the template connections.example.json is shipped as connections.json.

Every wheel in vendor/ (python-oracledb and what it needs, see vendor/README.md) is unpacked into
st_geometry_provider/ext/, with ext/PYTHON_TAG naming the Python they are built for (e.g. cp312 win_amd64).
"""
import configparser
import os
import sys
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PACKAGE = "st_geometry_provider"      # plugin folder inside the zip
ZIP_NAME = "st_geometry_provider"     # release file name
FILES = ["__init__.py", "metadata.txt", "LICENSE", "icon.png", "icon.svg", "README.md"]
TEMPLATE = "connections.example.json"   # shipped as connections.json (to fill in) unless one is given
DIRS = ["src", "help"]
VENDOR = "vendor"                     # wheels unpacked into <plugin>/ext (packages QGIS does not ship)
EXT = "ext"


def version():
    cp = configparser.ConfigParser()
    cp.read(os.path.join(ROOT, "metadata.txt"), encoding="utf-8")
    return cp["general"]["version"]


def wheel_tag(name):
    """'oracledb-3.3.0-cp312-cp312-win_amd64.whl' -> ('cp312', 'win_amd64'); None for wheels that run on
    any Python (abi3 / none ABI)."""
    parts = name[:-4].split("-")
    py, abi, plat = parts[-3], parts[-2], parts[-1]
    if abi in ("abi3", "none"):
        return None
    return py, plat


def add_vendor(z):
    """Unpack vendor/*.whl into <plugin>/ext/ and write ext/PYTHON_TAG. -> names of the wheels."""
    vdir = os.path.join(ROOT, VENDOR)
    wheels = sorted(f for f in os.listdir(vdir) if f.endswith(".whl")) if os.path.isdir(vdir) else []
    tags = set(t for t in (wheel_tag(w) for w in wheels) if t)
    if len(tags) > 1:
        raise SystemExit("vendor/: wheels for different Pythons: %s" % sorted(tags))
    for w in wheels:
        with zipfile.ZipFile(os.path.join(vdir, w)) as wz:
            for n in wz.namelist():
                if not n.endswith("/"):
                    z.writestr("%s/%s/%s" % (PACKAGE, EXT, n), wz.read(n))
    if wheels:
        tag = tags.pop() if tags else ("py3", "any")
        z.writestr("%s/%s/PYTHON_TAG" % (PACKAGE, EXT), "%s %s\n" % tag)
    return wheels


def main():
    out_dir = os.path.join(ROOT, "releases")
    os.makedirs(out_dir, exist_ok=True)
    out = os.path.join(out_dir, "%s-%s.zip" % (ZIP_NAME, version()))
    extra = sys.argv[1] if len(sys.argv) > 1 else None
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for f in FILES:
            z.write(os.path.join(ROOT, f), "%s/%s" % (PACKAGE, f))
        for d in DIRS:
            for base, dirs, files in os.walk(os.path.join(ROOT, d)):
                dirs[:] = [x for x in dirs if x != "__pycache__"]
                for f in sorted(files):
                    if f.endswith(".pyc"):
                        continue
                    full = os.path.join(base, f)
                    rel = os.path.relpath(full, ROOT).replace(os.sep, "/")
                    z.write(full, "%s/%s" % (PACKAGE, rel))
        z.write(extra or os.path.join(ROOT, TEMPLATE), "%s/connections.json" % PACKAGE)
        wheels = add_vendor(z)
    print("written", out)
    for w in wheels:
        print("  bundled", w)


if __name__ == "__main__":
    main()
