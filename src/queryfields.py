# -*- coding: utf-8 -*-
"""
Query layer: an ST Geometry layer plus extra columns from the user's own SQL.

The SQL returns one row per feature: the layer's key column and any extra columns, e.g. the total length
of all roads with the same name:

    SELECT t.OBJECTID, SUM(t.SHAPE.len) OVER (PARTITION BY t.NAME) AS TOTAL_LEN FROM "GIS"."ROADS_EVW" t

It runs ONCE when the layer loads (and when it is reloaded); the values are kept by key, so drawing,
panning and the attribute table cost nothing extra (unlike a QGIS virtual field with an aggregate, which is
evaluated again for every feature on every redraw). Geometry and the other columns come from the normal
fast read. Stored in the layer source as stquery='<base64 SQL>'.
"""

import base64
import datetime
import decimal


def encode(sql):
    return base64.urlsafe_b64encode(clean(sql).encode("utf-8")).decode("ascii")


def decode(text):
    t = (text or "").strip()
    return base64.urlsafe_b64decode(t + "=" * (-len(t) % 4)).decode("utf-8")


def clean(sql):
    s = (sql or "").strip()
    while s.endswith(";") or s.endswith("/"):
        s = s[:-1].rstrip()
    return s


class QueryField(object):
    """One extra column: looks like a description field to the iterator (value computed from the key)."""
    __slots__ = ("name", "src", "sub", "fn", "values", "valuemap", "codes", "numeric", "exact", "kind")

    def __init__(self, name, src, fn, kind):
        self.name, self.src, self.sub, self.fn, self.kind = name, src, None, fn, kind
        self.values = []
        self.valuemap, self.codes, self.numeric, self.exact = [], {}, False, True


def _kind(vals):
    k = None
    for v in vals:
        if v is None:
            continue
        if isinstance(v, bool):
            t = "int"
        elif isinstance(v, int):
            t = "int64"
        elif isinstance(v, (float, decimal.Decimal)):
            t = "double"
        elif isinstance(v, datetime.datetime):
            t = "datetime"
        elif isinstance(v, datetime.date):
            t = "date"
        else:
            t = "string"
        if k is None or k == t:
            k = t
        elif {k, t} <= {"int", "int64", "double"}:
            k = "double" if "double" in (k, t) else "int64"
        else:
            return "string"
    return k or "string"


def _norm(v, kind):
    if v is None:
        return None
    if kind == "double":
        return float(v)
    if kind in ("int", "int64"):
        return int(v)
    if kind == "string" and not isinstance(v, str):
        return str(v)
    return v


def run(conn, sql, key):
    """-> (names, kinds, {key: (values...)}). Raises ValueError with a plain reason."""
    rows = conn.query(clean(sql))
    try:
        names = list(rows.names)
        if key.upper() not in names:
            raise ValueError("the query must return the key column %s" % key)
        ki = names.index(key.upper())
        others = [i for i in range(len(names)) if i != ki]
        if not others:
            raise ValueError("the query returns no column besides %s" % key)
        raw = {}
        for r in rows:
            k = r[ki]
            if k is not None:
                raw[int(k)] = tuple(r[i] for i in others)
    finally:
        rows.close()
    kinds = [_kind(v[j] for v in raw.values()) for j in range(len(others))]
    data = {k: tuple(_norm(v[j], kinds[j]) for j in range(len(others))) for k, v in raw.items()}
    return [names[i] for i in others], kinds, data


def make_fields(names, kinds, data, taken, key_index):
    """QueryField objects reading `data` (kept by reference: a reload refreshes it in place)."""
    out = []
    used = set(n.upper() for n in taken)
    for j, (n, k) in enumerate(zip(names, kinds)):
        name = n
        while name.upper() in used:
            name += "_Q"
        used.add(name.upper())

        def fn(key, _sub, j=j, d=data):
            if key is None:
                return None
            v = d.get(int(key))
            return v[j] if v is not None else None
        f = QueryField(name, key_index, fn, k)
        out.append(f)
    refresh_values(out, data)
    return out


def refresh_values(fields, data, limit=10000):
    for j, f in enumerate(fields):
        vals = set()
        for v in data.values():
            if v[j] is not None:
                vals.add(v[j])
                if len(vals) >= limit:
                    break
        try:
            f.values = sorted(vals)
        except TypeError:
            f.values = list(vals)
