# -*- coding: utf-8 -*-
"""
Esri coded-value domains and subtypes -> description fields.

Read once per layer from the geodatabase system table SDE.GDB_ITEMS (standard Esri XML):
  * the feature class item (DEFeatureClassInfo): field -> default domain (GPFieldInfoEx/DomainName),
    subtype field (SubtypeFieldName) and, per subtype (Subtype/SubtypeCode, SubtypeName), the domain
    of each field (SubtypeFieldInfo/FieldName + DomainName)
  * the domain items (GPCodedValueDomain2): CodedValue/Code -> CodedValue/Name

Per feature:  (subtype code, field) -> domain -> code -> description.
If a subtype defines no domain for a field, the field's default domain applies (as in ArcGIS).
"""

import re
import xml.etree.ElementTree as ET

NUMERIC = ("int", "int64", "double")
_CACHE = {}


def _ln(tag):
    return tag.rsplit("}", 1)[-1]


def _text(el, name):
    for c in el:
        if _ln(c.tag) == name:
            return (c.text or "").strip()
    return ""


def _iter(el, name):
    return (e for e in el.iter() if _ln(e.tag) == name)


_DECL = re.compile(r"^\s*<\?xml[^>]*\?>", re.I)


_BAD_CHARS = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]")
_LOOSE_AMP = re.compile(r"&(?!(?:amp|lt|gt|quot|apos|#[0-9]+|#x[0-9a-fA-F]+);)")
_TAG = re.compile(r"<(/?)([A-Za-z_][\w.\-]*:)?([A-Za-z_][\w.\-]*)(?:\s[^<>]*?)?(/?)>")
_FIRST_TAG = re.compile(r"<([A-Za-z_][\w.:\-]*)")
_XML_CACHE = {}          # text -> (root, note) : the same XML is parsed several times per layer


def _clean(t):
    """Remove what makes otherwise good XML unreadable: control characters, unescaped '&',
    anything after the root element (e.g. NUL padding, a second copy)."""
    t = _LOOSE_AMP.sub("&amp;", _BAD_CHARS.sub("", t)).strip()
    m = _FIRST_TAG.search(t)
    if m:
        end = t.rfind("</%s>" % m.group(1))
        if end >= 0:
            t = t[:end + len(m.group(1)) + 3]
    return t


def _bare_tags(t):
    """Element names only: no attributes, no namespace prefixes (all the parser needs are names and
    text) -> undeclared prefixes, duplicate or broken attributes no longer matter."""
    t = re.sub(r"<!DOCTYPE[^>]*>", "", t)
    return _TAG.sub(lambda m: "<%s%s%s>" % (m.group(1), m.group(3), m.group(4)), t)


def _offset(err, t):
    line, col = getattr(err, "position", (0, 0)) or (0, 0)
    return sum(len(x) + 1 for x in t.split("\n")[:max(line - 1, 0)]) + col, line, col


def _cut_off(err, t):
    """The parser ran out of text before the root element closed (cut off while being read)."""
    off = _offset(err, t)[0]
    return off >= len(t.rstrip()) - 2 or str(err).startswith(("no element found", "unclosed token"))


def _describe(err, t):
    """Parser error with its position and the text around it."""
    off, line, col = _offset(err, t)
    snip = t[max(0, off - 70):off + 70].replace("\n", "\\n").replace("\r", "\\r")
    msg = "%s (line %d, column %d) near ...%s..." % (str(err).split(":")[0], line, col, snip)
    if _cut_off(err, t):
        msg += " - the XML ends early at %d characters: it was probably cut off while being read" % len(t)
    return msg


def parse_xml(text):
    """(root element, repair note). Strict first; then cleaned; then element names only; then lxml's
    recovering parser if installed. Raises ValueError with the parser's error and the text around it."""
    if text is None:
        raise ValueError("DEFINITION is empty")
    if hasattr(text, "read"):
        text = text.read()
    key = text if isinstance(text, (str, bytes)) else None
    if key is not None and key in _XML_CACHE:
        hit = _XML_CACHE[key]
        if isinstance(hit, Exception):
            raise hit
        return hit
    try:
        res = _parse_xml(text)
    except ValueError as e:
        if key is not None and len(_XML_CACHE) < 2000:
            _XML_CACHE[key] = e
        raise
    if key is not None and len(_XML_CACHE) < 2000:
        _XML_CACHE[key] = res
    return res


def _parse_xml(text):
    if isinstance(text, (bytes, bytearray)):
        b = bytes(text)
        try:
            return ET.fromstring(b), ""
        except ET.ParseError:
            pass
        enc = "utf-16" if b[:2] in (b"\xff\xfe", b"\xfe\xff") else None
        for e in ([enc] if enc else []) + ["utf-8", "cp1255", "latin-1"]:
            try:
                text = b.decode(e)
                break
            except UnicodeDecodeError:
                continue
    # str: the declaration may name an encoding (e.g. UTF-16) the text no longer has -> drop it
    s = _DECL.sub("", str(text).lstrip("\ufeff"), count=1)
    last = None
    for note, fix in (("", lambda x: x),
                      ("repaired: control characters / unescaped & / text after the end removed", _clean),
                      ("repaired: attributes and namespace prefixes ignored", lambda x: _bare_tags(_clean(x)))):
        t = fix(s)
        try:
            return ET.fromstring(t.encode("utf-8")), note
        except ET.ParseError as e:
            if last is None:
                last = (e, t)                 # report the error of the original text
    if _cut_off(*last):
        # never "recover" a cut-off text: that silently drops fields and subtypes -> fail, read it another way
        raise ValueError(_describe(*last))
    try:
        return _soup(_clean(s)), "read tag by tag (not well-formed XML)"
    except Exception:
        pass
    raise ValueError(_describe(*last))


_TOKEN = re.compile(r"<!\[CDATA\[(.*?)\]\]>|<!--.*?-->|<\?.*?\?>|<![^>]*>"
                    r"|<(/?)(?:[A-Za-z_][\w.\-]*:)?([A-Za-z_][\w.\-]*)(?:\s[^<>]*?)?(/?)>", re.S)


def _soup(t):
    """Element tree from tag-shaped text, without needing well-formed XML: element names without
    prefixes, text with entities decoded, a closing tag closes the nearest open element of that name,
    stray closing tags and anything after the root are ignored. Used only for complete (not cut-off) text."""
    import html
    root, stack, pos = None, [], 0

    def text(s, raw=False):
        if not stack or not s:
            return
        s = s if raw else html.unescape(s)
        cur = stack[-1]
        if len(cur):
            cur[-1].tail = (cur[-1].tail or "") + s
        else:
            cur.text = (cur.text or "") + s

    for m in _TOKEN.finditer(t):
        text(t[pos:m.start()])
        pos = m.end()
        if m.group(0).startswith("<![CDATA["):
            text(m.group(1), raw=True)
            continue
        name = m.group(3)
        if name is None:                       # comment, processing instruction, DOCTYPE
            continue
        if m.group(2):                         # closing tag
            for k in range(len(stack) - 1, -1, -1):
                if stack[k].tag == name:
                    del stack[k:]
                    break
            continue
        if not stack and root is not None:     # after the root element: ignore
            continue
        el = ET.Element(name)
        if stack:
            stack[-1].append(el)
        else:
            root = el
        if not m.group(4):
            stack.append(el)
    if root is None:
        raise ValueError("no element found")
    return root


def _xml(text):
    if text is None:
        return None
    return parse_xml(text)[0]


def norm(v, numeric):
    """Comparable key for a code: numbers as int (if integral) or float, text as str."""
    if v is None:
        return None
    if numeric:
        if v.__class__ is int:
            return v
        try:
            f = float(v)
        except (TypeError, ValueError):
            return str(v).strip()
        return int(f) if f.is_integer() else f
    return str(v)


def _first_desc_text(el, name):
    for e in el.iter():
        if e is not el and _ln(e.tag) == name:
            return (e.text or "").strip()
    return ""


def _inline_codes(el):
    """{code text: description} of coded values written inline under el (or None)."""
    cvs = list(_iter(el, "CodedValue"))
    if not cvs:
        return None
    return {_text(cv, "Code"): _text(cv, "Name") for cv in cvs}


def parse_feature_class(xml_text, inline=None):
    """Field default domains, subtype field, subtypes and per-subtype domains from a feature class XML.
    Tolerant: fields as GPFieldInfoEx (10.x) or Field elements, DomainName directly or nested in a
    Domain element; coded values written inline are collected into `inline` {domain name: codes}."""
    root = _xml(xml_text)
    field_dom = {}
    holders = list(_iter(root, "GPFieldInfoEx")) + [f for f in _iter(root, "Field") if _text(f, "Name")]
    for fi in holders:
        n = _text(fi, "Name")
        d = _text(fi, "DomainName") or _first_desc_text(fi, "DomainName")
        if n and d and n.upper() not in field_dom:
            field_dom[n.upper()] = d
            if inline is not None:
                codes = _inline_codes(fi)
                if codes:
                    inline.setdefault(d, codes)
    sub_field = ""
    for e in _iter(root, "SubtypeFieldName"):
        sub_field = (e.text or "").strip().upper()
        break
    subtypes, sub_dom = {}, {}
    for st in _iter(root, "Subtype"):
        code = _text(st, "SubtypeCode")
        if code == "":
            continue
        subtypes[code] = _text(st, "SubtypeName")
        for sfi in _iter(st, "SubtypeFieldInfo"):
            fn = _text(sfi, "FieldName") or _text(sfi, "Name")
            dn = _text(sfi, "DomainName") or _first_desc_text(sfi, "DomainName")
            if fn and dn:
                sub_dom[(code, fn.upper())] = dn
                if inline is not None:
                    codes = _inline_codes(sfi)
                    if codes:
                        inline.setdefault(dn, codes)
    return field_dom, sub_field, subtypes, sub_dom


def is_class_definition(xml_text):
    try:
        t = _ln(_xml(xml_text).tag)
    except Exception:
        return False
    return t in ("DEFeatureClassInfo", "DETableInfo") or ("FeatureClass" in t or "TableInfo" in t)


def parse_domain(xml_text):
    """{code text: description} of a coded-value domain (None for other domain types)."""
    root = _xml(xml_text)
    if "CodedValue" not in _ln(root.tag):
        return None
    return {_text(cv, "Code"): _text(cv, "Name") for cv in _iter(root, "CodedValue")}


class DescField(object):
    """Domain/subtype descriptions of one raw column: its value map (descriptions shown instead of
    codes), the code -> descriptions lookup (query builder "code - description"), and optionally an
    output field '<FIELD>_DESC' computed from the raw column (+ the subtype column)."""
    __slots__ = ("name", "src", "sub", "fn", "values", "valuemap", "codes", "numeric", "exact")

    def __init__(self, name, src, sub, fn, values, valuemap, codes=None, numeric=False, exact=True):
        self.name, self.src, self.sub, self.fn = name, src, sub, fn
        self.values = values          # every description this field can show (for unique values)
        self.valuemap = valuemap      # [(description, code)]; meanings joined with " / " when they differ per subtype
        self.codes = codes or {}      # normalized code -> [description, ...]
        self.numeric = numeric        # codes are numbers
        self.exact = exact            # one meaning per code for every subtype

    def describe(self, v):
        """'description' (or 'a / b' when it differs per subtype) of a raw code, or None."""
        if v is None:
            return None
        ds = self.codes.get(v if v.__class__ is int else norm(v, self.numeric))
        return " / ".join(ds) if ds else None


def build(cols, field_dom, sub_field, subtypes, sub_dom, domains):
    """cols: [(NAME, kind)] of the layer's real columns. Returns [DescField]."""
    names = [c[0].upper() for c in cols]
    kinds = {c[0].upper(): c[1] for c in cols}
    out = []
    sub_idx = names.index(sub_field) if sub_field in names else None
    sub_numeric = kinds.get(sub_field) in NUMERIC
    taken = set(names)

    def out_name(base):
        n = base + "_DESC"
        k = 2
        while n.upper() in taken:
            n = "%s_DESC%d" % (base, k)
            k += 1
        taken.add(n.upper())
        return n

    def typed_map(codes, numeric):
        return {norm(c, numeric): d for c, d in codes.items()}

    # subtype names
    if sub_idx is not None and subtypes:
        smap = {norm(c, sub_numeric): n for c, n in subtypes.items()}
        sm_get = smap.get

        def sfn(v, s, g=sm_get, nm=sub_numeric):
            return g(v if v.__class__ is int else norm(v, nm))

        vm = [(n, norm(c, sub_numeric)) for c, n in subtypes.items()]
        out.append(DescField(out_name(cols[sub_idx][0]), sub_idx, None, sfn, sorted(set(smap.values())), vm,
                             {k: [n] for k, n in smap.items() if n}, sub_numeric, True))

    for i, (name, kind) in enumerate(cols):
        F = name.upper()
        if i == sub_idx:
            continue
        numeric = kind in NUMERIC
        default_name = field_dom.get(F)
        default = typed_map(domains[default_name], numeric) if default_name in domains else {}
        per_sub = {}
        per_sub_names = set()
        for (code, f), dn in sub_dom.items():
            if f == F and dn in domains:
                per_sub[norm(code, sub_numeric)] = typed_map(domains[dn], numeric)
                per_sub_names.add(dn)
        if not default and not per_sub:
            continue
        values = set(default.values())
        for m in per_sub.values():
            values.update(m.values())
        varying = bool(per_sub) and (len(per_sub_names) > 1 or (default_name and per_sub_names != {default_name})
                                     # no default domain and some subtypes without one: codes of those
                                     # subtypes have no description, a field-wide value map would invent one
                                     or (not default and sub_idx is not None and len(per_sub) < len(subtypes)))
        if per_sub and sub_idx is not None:
            def fn(v, s, ps=per_sub, d=default, nm=numeric, snm=sub_numeric):
                if v is None:
                    return None
                m = ps.get(s if s.__class__ is int else norm(s, snm), d)
                return m.get(v if v.__class__ is int else norm(v, nm))
            sub = sub_idx
        else:
            dget = default.get

            def fn(v, s, g=dget, nm=numeric):
                return None if v is None else g(v if v.__class__ is int else norm(v, nm))
            sub = None
        # every description each code can have (default domain first, then per subtype in code order)
        codes = {}
        for m in [default] + [per_sub[k] for k in sorted(per_sub, key=lambda x: (str(type(x)), x))]:
            for c, d in m.items():
                lst = codes.setdefault(c, [])
                if d and d not in lst:
                    lst.append(d)
        # value map (descriptions shown instead of codes): when the meaning differs per subtype, all
        # meanings joined ("Res-1 / Com-1"); the exact per-feature description is the _DESC field (option)
        vm = [(" / ".join(ds), c) for c, ds in codes.items() if ds]
        out.append(DescField(out_name(name), i, sub, fn, sorted(values), vm, codes, numeric, not varying))
    return out


DIAG = {}          # "OWNER.TABLE" -> what happened (used by Run tests and the log)
RAW = {}           # "OWNER.TABLE" -> (field_dom, sub_field, subtypes, sub_dom, domains) last read

_XML_EXPR = ("XMLSERIALIZE(CONTENT i.definition AS CLOB)", "i.definition.getClobVal()", "i.definition")


def _err(e):
    t = str(e)
    return (t.splitlines()[0][:150] if t else type(e).__name__)


def _as_text(x):
    """XML column value -> str/bytes (LOB objects read, Qt values converted)."""
    if x is None:
        return None
    if hasattr(x, "read"):
        x = x.read()
    if isinstance(x, (str, bytes, bytearray)):
        return x
    for m in ("toString", "getStringVal", "value"):        # driver-specific wrappers
        f = getattr(x, m, None)
        if callable(f):
            try:
                v = f()
                if isinstance(v, (str, bytes)):
                    return v
            except Exception:
                pass
    return str(x)


# ---------------------------------------------------------------- ArcSDE XML storage (SDE_XML)
# Geodatabases created with XML_COLUMN_STORAGE = SDE_XML keep in GDB_ITEMS.DEFINITION only a document
# ID; the document itself is in SDE.SDE_XML_DOC<n> (n = SDE.SDE_XML_COLUMNS.COLUMN_ID of that column),
# as text or compressed.

def _xml_id(x):
    """The document ID when an XML column holds a number instead of XML, else None."""
    if x is None or isinstance(x, bool):
        return None
    if isinstance(x, int):
        return x
    try:
        import decimal
        if isinstance(x, (float, decimal.Decimal)) and float(x).is_integer():
            return int(x)
    except Exception:
        pass
    if isinstance(x, str) and x.strip().isdigit() and len(x.strip()) < 19:
        return int(x.strip())
    return None


def _xml_store(conn, diag):
    """([(doc table, id column, document column)], mapped) - mapped: the table is the one registered
    for GDB_ITEMS.DEFINITION; otherwise every SDE_XML_DOC table is a candidate."""
    st = diag.get("_store")
    if st is not None:
        return st
    trace = diag.setdefault("trace", [])
    tables, mapped = [], False
    try:
        r = conn.fetchone("SELECT x.column_id FROM sde.sde_xml_columns x JOIN sde.table_registry t "
                          "ON t.registration_id = x.registration_id WHERE t.owner = 'SDE' "
                          "AND t.table_name = 'GDB_ITEMS' AND UPPER(x.column_name) = 'DEFINITION'")
        if r and r[0] is not None:
            tables, mapped = ["SDE_XML_DOC%d" % int(r[0])], True
    except Exception as e:
        trace.append("SDE.SDE_XML_COLUMNS not readable: %s" % _err(e))
    if not tables:
        try:
            tables = [x[0] for x in conn.fetchall(
                "SELECT table_name FROM all_tables WHERE owner = 'SDE' AND table_name LIKE 'SDE\\_XML\\_DOC%' "
                "ESCAPE '\\' ORDER BY table_name")]
        except Exception as e:
            trace.append("SDE_XML_DOC tables not listed: %s" % _err(e))
    store = []
    for t in tables:
        try:
            cols = conn.fetchall("SELECT column_name, data_type FROM all_tab_columns WHERE owner = 'SDE' "
                                 "AND table_name = :t ORDER BY column_id", {"t": t})
        except Exception:
            cols = []
        up = [(str(c).upper(), str(d or "").upper(), c) for c, d in cols]
        idc = (next((c for u, d, c in up if u == "SDE_XML_ID"), None)
               or next((c for u, d, c in up if d == "NUMBER" and "ID" in u), None))
        docc = (next((c for u, d, c in up if u == "XML_DOC"), None)
                or next((c for u, d, c in up if d in ("BLOB", "CLOB", "NCLOB", "LONG RAW")), None))
        if idc and docc:
            store.append((t, idc, docc))
    trace.append("DEFINITION holds document IDs (ArcSDE XML storage): document table(s) %s%s"
                 % (", ".join("SDE.%s" % s[0] for s in store) or "NONE VISIBLE",
                    " (registered in SDE.SDE_XML_COLUMNS)" if mapped else " (not registered/readable: each document must name its item)"))
    diag["_store"] = (store, mapped)
    return diag["_store"]


def _looks_xml(x):
    s = x.lstrip() if isinstance(x, (bytes, bytearray)) else b""
    return (s[:1] == b"<" or s[:3] == b"\xef\xbb\xbf" or s[:2] in (b"\xff\xfe", b"\xfe\xff")
            or s[:2] == b"<\x00" or s[:2] == b"\x00<")


def _inflate(b, wb):
    """Every compressed stream of kind `wb` in `b` (back to back, small gaps allowed), joined; None unless
    the first stream ends properly and gives XML. A stream that only half decodes is never accepted."""
    import zlib
    out, rest, n = b"", b, 0
    while rest:
        d = zlib.decompressobj(wb)
        try:
            part = d.decompress(rest) + d.flush()
        except zlib.error:
            part = None
        if part is None or not d.eof:
            if n == 0:
                return None
            nxt = None                               # a gap / small header before the next piece
            for i in range(1, min(len(rest), 32)):
                if wb > 0 and not (rest[i] == 0x78 and i + 1 < len(rest) and rest[i + 1] in (0x01, 0x5E, 0x9C, 0xDA)):
                    continue
                if _inflate_one(rest[i:], wb):
                    nxt = i
                    break
            if nxt is None:
                break
            rest = rest[nxt:]
            continue
        if n == 0 and not _looks_xml(part):
            return None
        out, rest, n = out + part, d.unused_data, n + 1
        rest = rest if rest.strip(b"\x00") else b""
    return (out, n) if n else None


def _inflate_one(b, wb):
    import zlib
    d = zlib.decompressobj(wb)
    try:
        d.decompress(b[:4096])
    except zlib.error:
        return False
    return True


def _unpack(b):
    """(XML text or bytes, how) from an SDE_XML document: plain, zlib/deflate/gzip (also after a small
    header and in several pieces). Only a result that really is XML is accepted."""
    import zlib
    if b is None:
        return None, "empty"
    if hasattr(b, "read"):
        b = b.read()
    if isinstance(b, str):
        return b, "text"
    b = bytes(b)
    if _looks_xml(b):
        return b, "plain"
    kinds = ((zlib.MAX_WBITS, "zlib"), (47, "gzip"), (-zlib.MAX_WBITS, "deflate"))
    for i in range(0, min(len(b) - 1, 64)):                   # i > 0: after a small header
        for wb, how in kinds:
            if wb == zlib.MAX_WBITS and not (b[i] == 0x78 and b[i + 1] in (0x01, 0x5E, 0x9C, 0xDA)):
                continue
            if wb == 47 and b[i:i + 2] != b"\x1f\x8b":
                continue
            r = _inflate(b[i:], wb)
            if r:
                x, n = r
                return x, "%s%s%s" % (how, " after %d bytes" % i if i else "", " in %d pieces" % n if n > 1 else "")
    k = b.find(b"<")
    if 0 < k < 64:
        return b[k:], "text after %d bytes" % k
    return b, "unknown format, %d bytes, starts %s" % (len(b), b[:8].hex())


def _sde_xml_doc(conn, xid, name, diag):
    """XML document `xid` of GDB_ITEMS item `name` from SDE.SDE_XML_DOC<n> (None if not found)."""
    store, mapped = _xml_store(conn, diag)
    part = str(name or "").replace("/", "\\").rsplit("\\", 1)[-1].rsplit(".", 1)[-1].upper()
    for t, idc, docc in store:
        try:
            rows = conn.fetchall('SELECT "%s" FROM SDE."%s" WHERE "%s" = :i' % (docc, t, idc), {"i": int(xid)})
        except Exception as e:
            diag["xml_unpack"] = "SDE.%s not readable: %s" % (t, _err(e))
            continue
        vals = []
        for r in rows or []:
            v = r[0].read() if hasattr(r[0], "read") else r[0]
            if v is not None:
                vals.append(v)
        if not vals:
            continue
        raw = vals[0] if len(vals) == 1 else (
            "".join(vals) if all(isinstance(v, str) for v in vals) else b"".join(bytes(v) for v in vals))
        diag["xml_raw"] = (len(vals), len(raw), bytes(raw[:8]).hex() if not isinstance(raw, str) else "s")
        x, how = _unpack(raw)
        diag["xml_unpack"] = "SDE.%s, %s%s" % (t, how, ", %d rows joined" % len(vals) if len(vals) > 1 else "")
        if not mapped and part:                      # unregistered: the document must name this item
            txt = x.decode("utf-8", "ignore") if isinstance(x, (bytes, bytearray)) else str(x)
            if part not in txt.upper():
                continue
        return x
    return None


_EXPR_OK = [None]        # the XML expression that worked last time: tried first


def _fetch_xml(conn, where, binds, diag, extra=""):
    """[(name, xml, extra cols...)] for the GDB_ITEMS rows matching `where`, trying the ways the XML
    column can be read; document IDs (ArcSDE XML storage) are resolved to their documents.
    Rows with an empty definition are kept (xml None) so they can be reported."""
    last = None
    exprs = ([_EXPR_OK[0]] if _EXPR_OK[0] else []) + [e for e in _XML_EXPR if e != _EXPR_OK[0]]
    for expr in exprs:
        try:
            rows = conn.fetchall("SELECT i.name, %s%s FROM sde.gdb_items i WHERE %s" % (expr, extra, where), binds)
        except Exception as e:
            last = e
            continue
        diag["xml_read"] = expr
        _EXPR_OK[0] = expr
        out = []
        for r in rows:
            v = r[1].read() if hasattr(r[1], "read") else r[1]
            xid = _xml_id(v)
            if xid is not None:
                diag["xml_read"] = expr + " -> document ID -> SDE_XML_DOC"
                v = _sde_xml_doc(conn, xid, r[0], diag)
                if v is None:
                    diag.setdefault("trace", []).append("   item %s: document ID %s not found in the document table(s) (%s)"
                                                        % (r[0], xid, diag.get("xml_unpack", "-")))
            else:
                v = _as_text(v)
            out.append((r[0], v) + tuple(r[2:]))
        return out
    raise RuntimeError(_err(last))


def _like(s):
    return s.replace("\\", "\\\\").replace("_", "\\_").replace("%", "\\%")


def _root_tag(xml_text):
    """(root element name, None) or (None, why the XML could not be read)."""
    if xml_text is None:
        return None, "DEFINITION is empty"
    try:
        return _ln(_xml(xml_text).tag), None
    except Exception as e:
        return None, "XML not parsable (%s, %d chars): %s" % (type(xml_text).__name__, len(xml_text),
                                                             str(e)[:400] or type(e).__name__)


# other ways to read one item's XML when the first one gives text the parser cannot read
# (character set conversion, truncation by the driver ...): UTF-8 bytes first
_XML_REREAD = ("XMLSERIALIZE(DOCUMENT i.definition AS BLOB ENCODING 'UTF-8')",
               "XMLSERIALIZE(CONTENT i.definition AS BLOB ENCODING 'UTF-8')",
               "XMLSERIALIZE(DOCUMENT i.definition AS CLOB)",
               "XMLSERIALIZE(CONTENT i.definition AS CLOB)",
               "i.definition.getClobVal()",
               "i.definition")


def _reread(conn, name, trace):
    """XML of the item NAME read in the other ways until one parses; None if none does."""
    for expr in _XML_REREAD:
        try:
            r = conn.fetchone("SELECT %s FROM sde.gdb_items i WHERE i.name = :n" % expr, {"n": name})
        except Exception as e:
            trace.append("      re-read with %s: query failed: %s" % (expr, _err(e)))
            continue
        v = r[0] if r else None
        v = v.read() if hasattr(v, "read") else v
        xid = _xml_id(v)
        if xid is not None:                    # ArcSDE XML storage: the column holds a document ID
            d = {"trace": trace}
            x = _sde_xml_doc(conn, xid, name, d)
            expr += " -> document %s (%s)" % (xid, d.get("xml_unpack", "-"))
        else:
            x = _as_text(v)
        tag, why = _root_tag(x)
        trace.append("      re-read with %s: %s" % (expr, ("OK, root <%s>" % tag) if tag else why))
        if tag:
            return x
    try:                                   # a driver that cuts long text: read it in 1000-character pieces
        x = _read_chunked(conn, name)
        tag, why = _root_tag(x)
        trace.append("      re-read in pieces (DBMS_LOB.SUBSTR, %d chars): %s"
                     % (len(x or ""), ("OK, root <%s>" % tag) if tag else why))
        if tag:
            return x
    except Exception as e:
        trace.append("      re-read in pieces: query failed: %s" % _err(e))
    return None


_CHUNK = 1000          # characters per piece: at most 4000 bytes in any character set (SQL VARCHAR2 limit)


def _read_chunked(conn, name):
    src = "XMLSERIALIZE(CONTENT i.definition AS CLOB)"
    r = conn.fetchone("SELECT DBMS_LOB.GETLENGTH(%s) FROM sde.gdb_items i WHERE i.name = :n" % src, {"n": name})
    n = int(r[0]) if r and r[0] is not None else 0
    parts = []
    for off in range(1, min(n, 2000 * _CHUNK) + 1, _CHUNK):
        p = conn.fetchone("SELECT DBMS_LOB.SUBSTR(%s, %d, :o) FROM sde.gdb_items i WHERE i.name = :n"
                          % (src, _CHUNK), {"o": off, "n": name})
        parts.append(_as_text(p[0]) if p and p[0] is not None else "")
    return "".join(parts) if parts else None


def _last_part(name):
    s = str(name or "").replace("/", "\\").rsplit("\\", 1)[-1]
    return s.rsplit(".", 1)[-1].upper()


def _parts(name):
    return [p.upper() for p in str(name or "").replace("/", "\\").replace("\\", ".").split(".") if p]


def find_feature_class(conn, owner, table, diag):
    """(xml, how found) of OWNER.TABLE in SDE.GDB_ITEMS (matching is case-insensitive).
    1) the usual names: OWNER.TABLE in PHYSICALNAME / NAME, <database>.OWNER.TABLE, the bare TABLE;
    2) else every item whose NAME, PHYSICALNAME or PATH contains TABLE: accepted when its last name part is
       exactly TABLE and the choice is unambiguous (the owner decides between several).
    Every step, every candidate and why it was rejected is written to diag['trace']."""
    pn = ("%s.%s" % (owner, table)).upper()
    t = table.upper()
    trace = diag.setdefault("trace", [])
    tries = (("PHYSICALNAME = OWNER.TABLE", "UPPER(i.physicalname) = :pn", {"pn": pn}),
             ("NAME = OWNER.TABLE", "UPPER(i.name) = :pn", {"pn": pn}),
             ("NAME = <database>.OWNER.TABLE", "UPPER(i.name) LIKE :pn ESCAPE '\\'", {"pn": "%." + _like(pn)}),
             ("NAME = TABLE", "UPPER(i.name) = :t", {"t": t}),
             ("PHYSICALNAME = TABLE", "UPPER(i.physicalname) = :t", {"t": t}))
    errors = []
    for how, where, binds in tries:
        try:
            rows = _fetch_xml(conn, where, binds, diag)
        except Exception as e:
            errors.append("%s: %s" % (how, _err(e)))
            trace.append("search %s -> query failed: %s" % (how, _err(e)))
            continue
        trace.append("search %s -> %d row(s)" % (how, len(rows)))
        for r in rows:
            tag, why = _root_tag(r[1])
            if tag is not None and is_class_definition(r[1]):
                return r[1], how
            trace.append("   row NAME=%s rejected: %s" % (r[0], why or "root element <%s> is not a feature class/table definition" % tag))
            if tag is None and r[1] is not None:              # right item, unreadable text: read it other ways
                x = _reread(conn, r[0], trace)
                if x is not None and is_class_definition(x):
                    return x, how + " (re-read)"
    diag["lookup_errors"] = errors

    # ---- 2) broad search: anything that mentions the table name
    cands, extra_cols = [], ""
    for extra in (", i.physicalname, i.path, (SELECT y.name FROM sde.gdb_itemtypes y WHERE y.uuid = i.type)",
                  ", i.physicalname, i.path, NULL", ", NULL, i.path, NULL", ", NULL, NULL, NULL"):
        cols = [c for c in ("i.name", "i.physicalname", "i.path") if c in extra or c == "i.name"]
        where = " OR ".join("UPPER(%s) LIKE :c ESCAPE '\\'" % c for c in cols)
        try:
            cands = _fetch_xml(conn, "(%s) AND ROWNUM <= 50" % where, {"c": "%" + _like(t) + "%"}, diag, extra)
            extra_cols = extra
            break
        except Exception as e:
            trace.append("broad search (%s) failed: %s" % (", ".join(cols), _err(e)))
    if not extra_cols and not cands:
        return None, None
    trace.append("broad search: %d item(s) whose NAME/PHYSICALNAME/PATH contains '%s'%s"
                 % (len(cands), t, " (first 50)" if len(cands) >= 50 else ""))
    good = []
    for name, xml_text, phys, path, typ in cands:
        tag, why = _root_tag(xml_text)
        names = [n for n in (name, phys, path) if n]
        exact = any(_last_part(n) == t for n in names)
        if tag is None and xml_text is not None and exact:     # likely the right item: read it other ways
            trace.append("   NAME=%s: %s" % (name, why))
            x = _reread(conn, name, trace)
            if x is not None:
                xml_text = x
                tag, why = _root_tag(x)
        if why is None and not is_class_definition(xml_text):
            why = "root element <%s> is not a feature class/table definition" % tag
        if why is None and not exact:
            why = "last name part is not exactly %s" % t
        trace.append("   NAME=%s | PHYSICALNAME=%s | PATH=%s | TYPE=%s | root=%s -> %s"
                     % (name, phys if phys is not None else "-", path if path is not None else "-",
                        typ if typ is not None else "-", tag or "-", why or "CANDIDATE"))
        if why is None:
            good.append((name, xml_text, any(owner.upper() in _parts(n) for n in names)))
    if len(good) > 1:
        own = [g for g in good if g[2]]
        if len(own) == 1:
            good = own
    if len(good) == 1:
        return good[0][1], "broad search (NAME '%s')" % good[0][0]
    if len(good) > 1:
        trace.append("   %d candidates and none names owner %s - not guessing" % (len(good), owner.upper()))
    return None, None


def xml_summary(xml_text):
    """What the parser sees in a feature class XML (to show where parsing stopped)."""
    try:
        root, note = parse_xml(xml_text)
    except Exception as e:
        return "XML not parsable: %s" % (str(e)[:400] or type(e).__name__)
    tags = {}
    for e in root.iter():
        n = _ln(e.tag)
        tags[n] = tags.get(n, 0) + 1
    keys = ("GPFieldInfoEx", "Field", "DomainName", "SubtypeFieldName", "Subtype", "SubtypeFieldInfo", "CodedValue")
    return "root <%s>, %d chars%s; %s" % (_ln(root.tag), len(xml_text), (" (%s)" % note) if note else "",
                                         ", ".join("%s=%d" % (k, tags.get(k, 0)) for k in keys))


def load(conn, owner, table, cols, cache_key=None, log=None):
    """Read and build the description fields of OWNER.TABLE ([] when it has none). Fills DIAG."""
    label = ("%s.%s" % (owner, table)).upper()
    if cache_key is not None and cache_key in _CACHE:
        return _CACHE[cache_key]
    diag = {"gdb_items": None, "found_by": None, "fields_with_domain": 0, "subtype_field": "", "subtypes": 0,
            "domains_requested": 0, "domains_loaded": 0, "desc": 0, "valuemaps": 0, "error": "", "trace": []}
    DIAG[label] = diag
    trace = diag["trace"]
    try:
        r = conn.fetchone("SELECT COUNT(*) FROM sde.gdb_items")
        diag["gdb_items"] = True
        trace.append("SDE.GDB_ITEMS readable, %s item(s) visible to this user" % (r[0] if r else "?"))
    except Exception as e:
        diag["gdb_items"] = False
        diag["error"] = "SDE.GDB_ITEMS not readable: %s" % _err(e)
        raise RuntimeError(diag["error"])
    fc_xml, how = find_feature_class(conn, owner, table, diag)
    diag["found_by"] = how
    result = []
    if not fc_xml:
        diag["error"] = ("feature class %s not found in SDE.GDB_ITEMS (searched NAME/PHYSICALNAME for %s, "
                         "<database>.%s, %s and every item mentioning %s - see the details)"
                         % (label, label, label, table.upper(), table.upper()))
        if diag.get("lookup_errors"):
            diag["error"] += "; failed lookups: " + " | ".join(diag["lookup_errors"])
        if log:
            log("%s: no domain descriptions - %s\n  %s" % (label, diag["error"], "\n  ".join(trace)), "warning")
    else:
        inline = {}
        diag["xml"] = xml_summary(fc_xml)
        trace.append("feature class found by %s; XML read with %s; parser sees: %s"
                     % (how, diag.get("xml_read"), diag["xml"]))
        field_dom, sub_field, subtypes, sub_dom = parse_feature_class(fc_xml, inline)
        trace.append("parsed: %d field(s) with a domain %s; subtype field %s; %d subtype(s); %d per-subtype domain(s)"
                     % (len(field_dom), sorted(field_dom.items())[:10], sub_field or "-", len(subtypes), len(sub_dom)))
        wanted = sorted(set(field_dom.values()) | set(sub_dom.values()))
        diag.update(fields_with_domain=len(field_dom), subtype_field=sub_field, subtypes=len(subtypes),
                    domains_requested=len(wanted))
        domains = dict(inline)
        missing = [n for n in wanted if n not in domains]
        for k in range(0, len(missing), 500):
            chunk = missing[k:k + 500]
            binds = {"d%d" % j: n.upper() for j, n in enumerate(chunk)}
            inlist = ", ".join(":d%d" % j for j in range(len(chunk)))
            try:
                rows = _fetch_xml(conn, "UPPER(i.name) IN (%s)" % inlist, binds, diag)
            except Exception as e:
                diag["error"] = "domain items not readable: %s" % _err(e)
                trace.append(diag["error"])
                rows = []
            by_upper = {n.upper(): n for n in chunk}
            for name, xml_text in rows:
                try:
                    codes = parse_domain(xml_text)
                except Exception as e:
                    codes = None
                    trace.append("domain item %s: %s" % (name, _root_tag(xml_text)[1] or _err(e)))
                    if xml_text is not None:                  # unreadable text: read this item other ways
                        x = _reread(conn, name, trace)
                        if x is not None:
                            xml_text = x
                            try:
                                codes = parse_domain(x)
                            except Exception:
                                codes = None
                if codes is not None:
                    domains[by_upper.get(str(name).upper(), name)] = codes
                elif xml_text is not None and _root_tag(xml_text)[0]:
                    trace.append("domain item %s is <%s>, not a coded-value domain - skipped"
                                 % (name, _root_tag(xml_text)[0]))
        RAW[label] = (field_dom, sub_field, subtypes, sub_dom, domains)
        result = build(cols, field_dom, sub_field, subtypes, sub_dom, domains)
        lost = [n for n in wanted if n not in domains]
        if lost:
            trace.append("domain(s) not found in SDE.GDB_ITEMS: %s" % ", ".join(lost[:20]))
        no_col = sorted(set(field_dom) - set(c[0].upper() for c in cols))
        if no_col:
            trace.append("field(s) in the XML but not in the layer: %s" % ", ".join(no_col[:20]))
        diag.update(domains_loaded=sum(1 for n in wanted if n in domains), desc=len(result),
                    valuemaps=sum(1 for d in result if d.valuemap))
        if log:
            log("%s: domains - feature class found by %s; %d field(s) with domain, subtype field %s (%d subtypes); "
                "%d/%d domain(s) read; %d description field(s), %d value map(s)"
                % (label, how, len(field_dom), sub_field or "-", len(subtypes), diag["domains_loaded"], len(wanted),
                   len(result), diag["valuemaps"]) + "\n  " + "\n  ".join(trace))
    if cache_key is not None:
        _CACHE[cache_key] = result
    return result


def read_model(conn, owner, table):
    """The geodatabase's raw domain model of OWNER.TABLE, read now from SDE.GDB_ITEMS (no cache):
    (field_dom, sub_field, subtypes, sub_dom, domains), or None when the feature class is not found."""
    label = ("%s.%s" % (owner, table)).upper()
    RAW.pop(label, None)
    load(conn, owner, table, [], cache_key=None)
    return RAW.get(label)
