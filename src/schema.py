# -*- coding: utf-8 -*-
"""
Geodatabase scheme browser data: feature classes / tables, their fields, subtypes and the domain of
every field in every subtype, and the values of each domain - read directly from the XML in
SDE.GDB_ITEMS (also ArcSDE XML storage, see domains.py).

Read lazily (the item list is names only; a table's or domain's XML is read when it is opened) and
cached per connection until the next project is opened or closed (data is live: people edit the scheme).
"""

from . import domains as DOM

KIND_FC, KIND_TABLE, KIND_DOMAIN = "Feature class", "Table", "Domain"
_TYPES = {"Feature Class": KIND_FC, "Table": KIND_TABLE, "Coded Value Domain": KIND_DOMAIN,
          "Range Domain": KIND_DOMAIN}

_CACHE = {}          # (backend id, what, name) -> result
GENERATION = [0]     # bumped whenever the cache is cleared (the dialog reloads what it shows)


def clear():
    _CACHE.clear()
    GENERATION[0] += 1


def _cached(key, fn):
    if key not in _CACHE:
        _CACHE[key] = fn()
    return _CACHE[key]


def list_items(conn, cache_id=None):
    """[(name, kind)] of the feature classes, tables and domains in SDE.GDB_ITEMS, sorted by kind, name."""
    def read():
        try:
            rows = conn.fetchall("SELECT i.name, y.name FROM sde.gdb_items i JOIN sde.gdb_itemtypes y "
                                 "ON y.uuid = i.type WHERE y.name IN ('Feature Class', 'Table', "
                                 "'Coded Value Domain', 'Range Domain')")
            out = [(str(n), _TYPES[str(t)]) for n, t in rows if n and str(t) in _TYPES]
        except Exception:
            # no SDE.GDB_ITEMTYPES: tell the kinds apart by the root element of each definition
            out = []
            for n, x in DOM._fetch_xml(conn, "i.definition IS NOT NULL", {}, {}):
                tag = DOM._root_tag(x)[0] or ""
                kind = (KIND_DOMAIN if "Domain" in tag else KIND_FC if "FeatureClass" in tag
                        else KIND_TABLE if "TableInfo" in tag else None)
                if kind and n:
                    out.append((str(n), kind))
        order = {KIND_FC: 0, KIND_TABLE: 1, KIND_DOMAIN: 2}
        return sorted(out, key=lambda r: (order.get(r[1], 3), r[0].upper()))
    return _cached((cache_id, "items", None), read)


def _item_xml(conn, name):
    diag = {"trace": []}
    rows = DOM._fetch_xml(conn, "i.name = :n", {"n": name}, diag)
    x = rows[0][1] if rows else None
    if x is not None and DOM._root_tag(x)[0] is None:          # unreadable as read: other ways
        x = DOM._reread(conn, name, diag["trace"]) or x
    if x is None:
        raise RuntimeError("%s: no definition in SDE.GDB_ITEMS" % name)
    return x


def _fields(root):
    """[(name, alias, type, default domain)] in table order."""
    out, seen = [], set()
    holders = list(DOM._iter(root, "GPFieldInfoEx")) + [f for f in DOM._iter(root, "Field") if DOM._text(f, "Name")]
    for fi in holders:
        n = DOM._text(fi, "Name")
        if not n or n.upper() in seen:
            continue
        seen.add(n.upper())
        t = DOM._text(fi, "FieldType") or DOM._text(fi, "Type")
        out.append((n, DOM._text(fi, "AliasName"), t.replace("esriFieldType", ""),
                    DOM._text(fi, "DomainName") or DOM._first_desc_text(fi, "DomainName")))
    return out


class TableScheme(object):
    """fields: [(name, alias, type, default domain)]; subtype_field; subtypes: [(code, name)];
    domain(field, subtype code or None) -> domain name or ''."""

    def __init__(self, name, fields, subtype_field, subtypes, sub_dom, default_subtype=""):
        self.name, self.fields, self.subtype_field = name, fields, subtype_field
        self.subtypes, self.sub_dom, self.default_subtype = subtypes, sub_dom, default_subtype
        self._default = {f[0].upper(): f[3] for f in fields}

    def domain(self, field, code=None):
        F = field.upper()
        if code is not None and (code, F) in self.sub_dom:
            return self.sub_dom[(code, F)]
        return self._default.get(F, "") or ""


def table_scheme(conn, name, cache_id=None):
    def read():
        x = _item_xml(conn, name)
        root = DOM._xml(x)
        field_dom, sub_field, subtypes, sub_dom = DOM.parse_feature_class(x)
        dflt = ""
        for e in DOM._iter(root, "DefaultSubtypeCode"):
            dflt = (e.text or "").strip()
            break

        def key(c):
            try:
                return (0, float(c), c)
            except ValueError:
                return (1, 0.0, c)
        subs = [(c, subtypes[c]) for c in sorted(subtypes, key=key)]
        return TableScheme(name, _fields(root), sub_field, subs, sub_dom, dflt)
    return _cached((cache_id, "table", name), read)


class DomainScheme(object):
    """kind 'coded' (values: [(code, description)]) or 'range' (values: [('min', v), ('max', v)])."""

    def __init__(self, name, kind, description, field_type, values):
        self.name, self.kind, self.description = name, kind, description
        self.field_type, self.values = field_type, values


def domain_scheme(conn, name, cache_id=None):
    def read():
        x = _item_xml(conn, name)
        root = DOM._xml(x)
        tag = DOM._ln(root.tag)
        desc = DOM._text(root, "Description")
        ftype = DOM._text(root, "FieldType").replace("esriFieldType", "")
        if "CodedValue" in tag:
            vals = [(DOM._text(cv, "Code"), DOM._text(cv, "Name")) for cv in DOM._iter(root, "CodedValue")]
            return DomainScheme(name, "coded", desc, ftype, vals)
        if "Range" in tag:
            return DomainScheme(name, "range", desc, ftype,
                                [("min", DOM._text(root, "MinValue")), ("max", DOM._text(root, "MaxValue"))])
        return DomainScheme(name, tag, desc, ftype, [])
    return _cached((cache_id, "domain", name.upper()), read)
