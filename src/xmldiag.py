# -*- coding: utf-8 -*-
"""
One short line of codes about a layer's domain XML - no private data (no table, field or domain names,
no descriptions, no XML content; only the structure around a parser error with letters as 'a' and digits
as '9'), short enough to type by hand from a closed network.

Shown by Run tests ("Domains code"), or in the QGIS Python console with the layer selected:
    from st_geometry_provider.src.xmldiag import run; run()

Example:  V1.6 D=T C=AL32UTF8 N=2 M=1 | 1b2465+ 2b2465+ 3s900n94 ... 7s1000n95 | L=3 F=2 S=3 K=4/4 | E=<aa:aaaa aaa=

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
        e = query failed, 0 = empty, i = a document ID (ArcSDE XML storage), then:
  X=    the document from SDE.SDE_XML_DOC<n>: number of document tables, m registered / u guessed,
        stored as p plain / z zlib / d deflate / g gzip / h after a header / s text / r table not readable /
        ?<hex> unknown, then s/b, length and the result as above (X=..0 = not found)
  R=    only when the document was not read: rows:bytes:first 8 bytes in hex (compression header, no content)
  L     description fields the plugin built   F fields with a domain   S subtypes   K domains read/needed
  E     structure around the first parser error (letters a, digits 9)
"""
import re

from . import domains as DOM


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


def _code_of(err):
    e = str(err)
    if "ends early" in e or e.startswith(("no element found", "unclosed token")):
        return "n"
    for k, c in (("unbound prefix", "u"), ("not well-formed", "w"), ("mismatched tag", "m"), ("junk after", "j")):
        if k in e:
            return c
    return "x"


def _classify(v):
    """(result code, masked structure around the error or None) of one reading of the XML."""
    try:
        _root, note = DOM.parse_xml(v)
        cls = DOM.is_class_definition(v)
        res = "t" if "tag by tag" in note else ("r" if note else "")
        return ((res + ("" if cls else "o")) if res else ("+" if cls else "o")), None
    except Exception as ex:
        res, err, pos = _code_of(ex), None, 0
        m = re.search(r"line (\d+), column (\d+)", str(ex))
        if m:
            txt = v.decode("utf-8", "replace") if isinstance(v, (bytes, bytearray)) else str(v)
            ln, col = int(m.group(1)), int(m.group(2))
            off = sum(len(x) + 1 for x in txt.split("\n")[:ln - 1]) + col
            pos = int(100.0 * off / max(len(txt), 1))
            err = mask(txt[max(0, off - 12):off + 12])
        return res + str(pos), err


def _last(n):
    return re.split(r"[.\\/]", str(n or ""))[-1].upper()


def code_line(conn, kind, owner, table, cols, version="?"):
    """cols: [(NAME, kind)] of the layer's real columns. Returns the one-line code."""
    owner, table = owner.upper(), table.upper()
    out, first_err = ["V" + str(version)], None

    def one(sql, prm=None):
        try:
            r = conn.fetchone(sql, prm or {})
            return r[0] if r else None
        except Exception:
            return None

    out.append("D=" + {"oracledb-thin": "T", "oracledb-thick": "K"}.get(kind, "Q"))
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
    exact = [r for r in items if table in (_last(r[0]), _last(r[1]), _last(r[2]))]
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
        doc_done = False
        for k, v, e in reads:
            if e is not None:
                out.append("%de" % k)
                continue
            if hasattr(v, "read"):
                v = v.read()
            if v is None or (hasattr(v, "__len__") and len(v) == 0):
                out.append("%d0" % k)
                continue
            xid = DOM._xml_id(v)
            if xid is not None:                          # ArcSDE XML storage: a document ID
                out.append("%di" % k)
                if not doc_done:
                    doc_done = True
                    d = {}
                    x = DOM._sde_xml_doc(conn, xid, name, d)
                    store, mapped = d.get("_store", ([], False))
                    how = d.get("xml_unpack", "")
                    hc = ("p" if how.endswith("plain") else "z" if "zlib" in how else "d" if "deflate" in how else
                          "g" if "gzip" in how else "h" if "after" in how else "s" if how.endswith("text") else
                          "r" if "not readable" in how else ("?" + how.rsplit(" ", 1)[-1]) if "unknown" in how else "-")
                    tok = "X=%d%s%s" % (len(store), "m" if mapped else "u", hc)
                    raw = d.get("xml_raw")
                    if x is None:
                        out.append(tok + "0")
                    else:
                        res, err = _classify(x)
                        first_err = first_err or err
                        out.append("%s%s%d%s" % (tok, "b" if isinstance(x, (bytes, bytearray)) else "s", len(x), res))
                        if res not in ("+", "r", "t") and raw:         # not read: the raw document's shape
                            out.append("R=%d:%d:%s" % raw)
                continue
            vk = "b" if isinstance(v, (bytes, bytearray)) else ("s" if isinstance(v, str) else "o")
            v = DOM._as_text(v)
            res, err = _classify(v)
            first_err = first_err or err
            out.append("%d%s%d%s" % (k, vk, len(v), res))
    out.append("|")
    saved = dict(DOM._CACHE)
    DOM._CACHE.clear()
    try:
        res = DOM.load(conn, owner, table, cols)
        d = DOM.DIAG.get(owner + "." + table, {})
        out.append("L=%d F=%d S=%d K=%d/%d" % (len(res), d.get("fields_with_domain", 0), d.get("subtypes", 0),
                                               d.get("domains_loaded", 0), d.get("domains_requested", 0)))
    except Exception:
        out.append("L=e")
    finally:
        DOM._CACHE.update(saved)
    if first_err is not None:
        out.append("| E=" + first_err)
    return " ".join(out)


def run(layer=None):
    """Python console: print the code line for the selected (or given) ST Geometry layer."""
    from qgis.core import QgsDataSourceUri
    from . import backend as B
    from . import provider as P
    if layer is None:
        from qgis.utils import iface
        layer = iface.activeLayer()
    if layer is None or layer.providerType() != "stgeometry":
        print("Select an ST Geometry layer in the Layers panel first.")
        return None
    u = QgsDataSourceUri(layer.source())
    cols = [(f.name(), ("double" if f.typeName().upper() in ("FLOAT", "BINARY_DOUBLE") else "int64")
             if f.isNumeric() else "string")
            for f in layer.fields() if f.typeName() != "description"]
    be = B.get_backend(u)
    conn = be.acquire()
    try:
        line = code_line(conn, be.kind, u.schema().strip('"'), u.table().strip('"'), cols, P.PLUGIN_VERSION)
    finally:
        conn.close()
    print("\nType this line:\n\n" + line)
    return line
