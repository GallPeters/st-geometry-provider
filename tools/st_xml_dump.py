# -*- coding: utf-8 -*-
"""
Why can't the plugin read the domain XML of a layer? Prints ONE short line of codes to type in a support
request. No private data: no table, field or domain names, no descriptions, no XML content (only its
structure around a parser error, with every letter shown as 'a' and every digit as '9').

Run in QGIS: select the ST Geometry layer in the Layers panel, then
Plugins > Python Console > Show Editor > open this file > Run.   Read-only.

Example:  V1.6 D=T C=AL32UTF8 N=2 M=1 | 1s31998w3 2e 3b32010+ 4s31998w3 5s31998w3 6s31998w3 7s31998+ | L=3 F=2 S=3 K=4/4 | E=<aa:aaaa aaa="aa:aa

Legend
  V     plugin version              D  driver: T thin, K thick, Q Qt OCI
  C     database character set      N  GDB_ITEMS items mentioning the table, M of them named exactly like it
  1..7  the ways of reading the XML of the item:
          1 XMLSERIALIZE(DOCUMENT .. AS BLOB UTF-8)  2 XMLSERIALIZE(CONTENT .. AS BLOB UTF-8)
          3 XMLSERIALIZE(DOCUMENT .. AS CLOB)        4 XMLSERIALIZE(CONTENT .. AS CLOB)
          5 getClobVal()                             6 the column directly      7 in 1000-character pieces
        then: s text / b bytes / o other type, the length, and the result:
          + read (feature class definition)   o read, but another kind of item   r repaired   t read tag by tag
          u undeclared prefix   w not well-formed   m mismatched tag   j text after the end
          n ends early (cut off)   x other error   followed by the error position in % of the length
        e = query failed, 0 = empty
  L     description fields the plugin built   F fields with a domain   S subtypes   K domains read/needed
  E     structure around the first parser error (letters a, digits 9)
"""
import re
import sys

from qgis.core import QgsDataSourceUri
from qgis.utils import iface


def mask(s):
    out = []
    for ch in s:
        if ch.isalpha():
            out.append("a")
        elif ch.isdigit():
            out.append("9")
        elif ch in "<>/=\"':&;#[]!?- .,()_{}+*@$|\\":
            out.append(ch)
        elif ch in "\r\n\t":
            out.append("~")
        else:
            out.append("%")
    return "".join(out)


def code_of(err):
    e = str(err)
    if "ends early" in e or e.startswith(("no element found", "unclosed token")):
        return "n"
    for k, c in (("unbound prefix", "u"), ("not well-formed", "w"), ("mismatched tag", "m"), ("junk after", "j")):
        if k in e:
            return c
    return "x"


def run():
    mods = sorted(n for n, m in sys.modules.items() if n.endswith("src.provider") and hasattr(m, "PROVIDER_KEY"))
    if not mods:
        print("ST Geometry plugin not loaded")
        return
    pkg = mods[0][:-len("src.provider")]               # "st_geometry_provider." (or "" when run from source)
    B = __import__(pkg + "src.backend", fromlist=["x"])
    DOM = __import__(pkg + "src.domains", fromlist=["x"])
    P = __import__(pkg + "src.provider", fromlist=["x"])
    lyr = iface.activeLayer()
    if lyr is None or lyr.providerType() != "stgeometry":
        print("Select an ST Geometry layer in the Layers panel first.")
        return
    u = QgsDataSourceUri(lyr.source())
    owner, table = u.schema().strip('"').upper(), u.table().strip('"').upper()
    be = B.get_backend(u)
    conn = be.acquire()
    out, first_err = ["V" + str(getattr(P, "PLUGIN_VERSION", "?"))], None

    def one(sql, prm=None):
        try:
            r = conn.fetchone(sql, prm or {})
            return r[0] if r else None
        except Exception:
            return None

    try:
        out.append("D=" + {"oracledb-thin": "T", "oracledb-thick": "K"}.get(be.kind, "Q"))
        out.append("C=%s" % one("SELECT value FROM nls_database_parameters WHERE parameter = 'NLS_CHARACTERSET'"))
        items = []
        for sql in ("SELECT i.name, i.physicalname, i.path FROM sde.gdb_items i WHERE UPPER(i.name) LIKE :c "
                    "OR UPPER(i.physicalname) LIKE :c OR UPPER(i.path) LIKE :c",
                    "SELECT i.name, NULL, NULL FROM sde.gdb_items i WHERE UPPER(i.name) LIKE :c"):
            try:
                items = conn.fetchall(sql, {"c": "%" + table + "%"}, 50)
                break
            except Exception:
                items = []

        def last(n):
            return re.split(r"[.\\/]", str(n or ""))[-1].upper()

        exact = [r for r in items if table in (last(r[0]), last(r[1]), last(r[2]))]
        own = [r for r in exact if owner in str(r[0]).upper() or owner in str(r[1] or "").upper()]
        out.append("N=%d M=%d |" % (len(items), len(exact)))
        target = (own or exact or items or [None])[0]
        if target is not None:
            name = target[0]
            reads = []
            for k, expr in enumerate(DOM._XML_REREAD, 1):
                try:
                    r = conn.fetchone("SELECT %s FROM sde.gdb_items i WHERE i.name = :n" % expr, {"n": name})
                    reads.append((k, r[0] if r else None, None))
                except Exception as e:
                    reads.append((k, None, e))
            try:
                reads.append((7, DOM._read_chunked(conn, name), None))
            except Exception as e:
                reads.append((7, None, e))
            for k, v, e in reads:
                if e is not None:
                    out.append("%de" % k)
                    continue
                if hasattr(v, "read"):
                    v = v.read()
                if v is None or (hasattr(v, "__len__") and len(v) == 0):
                    out.append("%d0" % k)
                    continue
                kind = "b" if isinstance(v, (bytes, bytearray)) else ("s" if isinstance(v, str) else "o")
                v = DOM._as_text(v)
                try:
                    root, note = DOM.parse_xml(v)
                    res = ("t" if "tag by tag" in note else "r" if note else
                           "+" if DOM.is_class_definition(v) else "o")
                    if res in ("t", "r") and not DOM.is_class_definition(v):
                        res += "o"
                except Exception as ex:
                    res = code_of(ex)
                    m = re.search(r"line (\d+), column (\d+)", str(ex))
                    pos = 0
                    if m:
                        txt = v.decode("utf-8", "replace") if isinstance(v, (bytes, bytearray)) else v
                        ln, col = int(m.group(1)), int(m.group(2))
                        off = sum(len(x) + 1 for x in txt.split("\n")[:ln - 1]) + col
                        pos = int(100.0 * off / max(len(txt), 1))
                        if first_err is None:
                            first_err = mask(txt[max(0, off - 12):off + 12])
                    res += str(pos)
                out.append("%d%s%d%s" % (k, kind, len(v), res))
        out.append("|")
        DOM._CACHE.clear()
        try:
            cols = [(f.name(), ("double" if f.typeName().upper() in ("FLOAT", "BINARY_DOUBLE") else "int64")
                     if f.isNumeric() else "string")
                    for f in lyr.fields() if f.comment() != "description" and f.typeName() != "description"]
            res = DOM.load(conn, owner, table, cols)
            d = DOM.DIAG.get(owner + "." + table, {})
            out.append("L=%d F=%d S=%d K=%d/%d" % (len(res), d.get("fields_with_domain", 0), d.get("subtypes", 0),
                                                   d.get("domains_loaded", 0), d.get("domains_requested", 0)))
        except Exception:
            out.append("L=e")
        if first_err is not None:
            out.append("| E=" + first_err)
    finally:
        conn.close()
    print("\nType this line:\n")
    print(" ".join(out))


run()
