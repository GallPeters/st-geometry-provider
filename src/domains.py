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


def _xml(text):
    if text is None:
        return None
    if hasattr(text, "read"):
        text = text.read()
    if isinstance(text, str):
        text = text.encode("utf-8")       # ElementTree refuses str with an encoding declaration
    return ET.fromstring(text)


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


def _fetch_xml(conn, where, binds, diag):
    """[(name, xml)] for the GDB_ITEMS rows matching `where`, trying the ways the XML column can be read."""
    last = None
    for expr in _XML_EXPR:
        try:
            rows = conn.fetchall("SELECT i.name, %s FROM sde.gdb_items i WHERE %s" % (expr, where), binds)
            diag["xml_read"] = expr
            return [(n, x.read() if hasattr(x, "read") else x) for n, x in rows if x]
        except Exception as e:
            last = e
    raise RuntimeError(str(last))


def _like(s):
    return s.replace("\\", "\\\\").replace("_", "\\_").replace("%", "\\%")


def find_feature_class(conn, owner, table, diag):
    """(xml, how found) of OWNER.TABLE in SDE.GDB_ITEMS.
    Geodatabases name items differently (OWNER.TABLE, DATABASE.OWNER.TABLE, or the bare TABLE), so the
    qualified forms are tried first, then the bare table name. Each lookup runs on its own: one that
    fails (e.g. no PHYSICALNAME column in an older geodatabase) does not stop the others."""
    pn = ("%s.%s" % (owner, table)).upper()
    t = table.upper()
    tries = (("PHYSICALNAME = OWNER.TABLE", "UPPER(i.physicalname) = :pn", {"pn": pn}, False),
             ("NAME = OWNER.TABLE", "UPPER(i.name) = :pn", {"pn": pn}, False),
             ("NAME = <database>.OWNER.TABLE", "UPPER(i.name) LIKE :pn ESCAPE '\\'", {"pn": "%." + _like(pn)}, False),
             ("NAME = TABLE", "UPPER(i.name) = :t", {"t": t}, False),
             ("PHYSICALNAME = TABLE", "UPPER(i.physicalname) = :t", {"t": t}, False),
             # any qualifier: accepted only when exactly one feature class matches (no other owner's table)
             ("NAME = <any>.TABLE", "UPPER(i.name) LIKE :t ESCAPE '\\'", {"t": "%." + _like(t)}, True))
    errors = []
    for how, where, binds, unique in tries:
        try:
            rows = _fetch_xml(conn, where, binds, diag)
        except Exception as e:
            errors.append("%s: %s" % (how, str(e).splitlines()[0][:120] if str(e) else e))
            continue
        hits = [x for _n, x in rows if is_class_definition(x)]
        if hits and (not unique or len(hits) == 1):
            return hits[0], how
    diag["lookup_errors"] = errors
    return None, None


def load(conn, owner, table, cols, cache_key=None, log=None):
    """Read and build the description fields of OWNER.TABLE ([] when it has none). Fills DIAG."""
    label = ("%s.%s" % (owner, table)).upper()
    if cache_key is not None and cache_key in _CACHE:
        return _CACHE[cache_key]
    diag = {"gdb_items": None, "found_by": None, "fields_with_domain": 0, "subtype_field": "", "subtypes": 0,
            "domains_requested": 0, "domains_loaded": 0, "desc": 0, "valuemaps": 0, "error": ""}
    DIAG[label] = diag
    try:
        conn.fetchone("SELECT COUNT(*) FROM sde.gdb_items WHERE ROWNUM = 1")
        diag["gdb_items"] = True
    except Exception as e:
        diag["gdb_items"] = False
        diag["error"] = "SDE.GDB_ITEMS not readable: %s" % str(e).splitlines()[0][:160]
        raise RuntimeError(diag["error"])
    fc_xml, how = find_feature_class(conn, owner, table, diag)
    diag["found_by"] = how
    result = []
    if not fc_xml:
        diag["error"] = ("feature class %s not found in SDE.GDB_ITEMS (searched NAME/PHYSICALNAME for %s, "
                         "<database>.%s and %s)" % (label, label, label, table.upper()))
        if diag.get("lookup_errors"):
            diag["error"] += "; failed lookups: " + " | ".join(diag["lookup_errors"])
        if log:
            log("%s: no domain descriptions - %s" % (label, diag["error"]), "warning")
    else:
        inline = {}
        field_dom, sub_field, subtypes, sub_dom = parse_feature_class(fc_xml, inline)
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
                diag["error"] = "domain items not readable: %s" % str(e)[:160]
                rows = []
            by_upper = {n.upper(): n for n in chunk}
            for name, xml_text in rows:
                try:
                    codes = parse_domain(xml_text)
                except Exception:
                    codes = None
                if codes is not None:
                    domains[by_upper.get(str(name).upper(), name)] = codes
        result = build(cols, field_dom, sub_field, subtypes, sub_dom, domains)
        diag.update(domains_loaded=sum(1 for n in wanted if n in domains), desc=len(result),
                    valuemaps=sum(1 for d in result if d.valuemap))
        if log:
            log("%s: domains - feature class found by %s; %d field(s) with domain, subtype field %s (%d subtypes); "
                "%d/%d domain(s) read; %d description field(s), %d value map(s)"
                % (label, how, len(field_dom), sub_field or "-", len(subtypes), diag["domains_loaded"], len(wanted),
                   len(result), diag["valuemaps"]))
    if cache_key is not None:
        _CACHE[cache_key] = result
    return result
