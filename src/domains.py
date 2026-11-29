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


def _xml(text):
    if text is None:
        return None
    if hasattr(text, "read"):
        text = text.read()
    if isinstance(text, (bytes, bytearray)):
        try:
            return ET.fromstring(bytes(text))
        except ET.ParseError:
            for enc in ("utf-8", "utf-16"):
                try:
                    text = bytes(text).decode(enc)
                    break
                except UnicodeDecodeError:
                    continue
            else:
                raise
    # str: the declaration may name an encoding (e.g. UTF-16) the text no longer has -> drop it
    text = _DECL.sub("", str(text).lstrip("﻿"), count=1)
    return ET.fromstring(text.encode("utf-8"))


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
    """One output field '<FIELD>_DESC' computed from a raw column (+ the subtype column)."""
    __slots__ = ("name", "src", "sub", "fn", "values", "valuemap")

    def __init__(self, name, src, sub, fn, values, valuemap):
        self.name, self.src, self.sub, self.fn = name, src, sub, fn
        self.values = values          # every description this field can show (for unique values)
        self.valuemap = valuemap      # [(description, code)] when unambiguous (same for all subtypes), else None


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
        out.append(DescField(out_name(cols[sub_idx][0]), sub_idx, None, sfn, sorted(set(smap.values())), vm))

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
        if varying:
            vm = None                                   # differs per subtype: only the _DESC field is exact
        else:
            src_map = default or next(iter(per_sub.values()))
            vm = [(d, c) for c, d in src_map.items()]
        out.append(DescField(out_name(name), i, sub, fn, sorted(values), vm))
    return out


DIAG = {}          # "OWNER.TABLE" -> what happened (used by Run tests and the log)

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


def _fetch_xml(conn, where, binds, diag, extra=""):
    """[(name, xml, extra cols...)] for the GDB_ITEMS rows matching `where`, trying the ways the XML
    column can be read. Rows with an empty definition are kept (xml None) so they can be reported."""
    last = None
    for expr in _XML_EXPR:
        try:
            rows = conn.fetchall("SELECT i.name, %s%s FROM sde.gdb_items i WHERE %s" % (expr, extra, where), binds)
            diag["xml_read"] = expr
            return [(r[0], _as_text(r[1])) + tuple(r[2:]) for r in rows]
        except Exception as e:
            last = e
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
        return None, "XML not parsable (%s, %d chars): %s" % (type(xml_text).__name__, len(xml_text), _err(e))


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
        root = _xml(xml_text)
    except Exception as e:
        return "XML not parsable: %s" % _err(e)
    tags = {}
    for e in root.iter():
        n = _ln(e.tag)
        tags[n] = tags.get(n, 0) + 1
    keys = ("GPFieldInfoEx", "Field", "DomainName", "SubtypeFieldName", "Subtype", "SubtypeFieldInfo", "CodedValue")
    return "root <%s>, %d chars; %s" % (_ln(root.tag), len(xml_text), ", ".join("%s=%d" % (k, tags.get(k, 0)) for k in keys))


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
                if codes is not None:
                    domains[by_upper.get(str(name).upper(), name)] = codes
                elif xml_text is not None and _root_tag(xml_text)[0]:
                    trace.append("domain item %s is <%s>, not a coded-value domain - skipped"
                                 % (name, _root_tag(xml_text)[0]))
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
