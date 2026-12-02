# -*- coding: utf-8 -*-
"""
Query layer: an ST Geometry layer defined by the user's own Oracle SQL, like a QGIS SQL query layer.

The layer has exactly the columns the SQL returns and exactly its records. Two ways to read it:

* fast (the SQL returns the layer table's key, or columns of the table to join on, and no computed
  geometry) - e.g.
      SELECT t.OBJECTID, t.NAME FROM "GIS"."ROADS_EVW" t WHERE t.NAME IS NOT NULL
      SELECT b.OBJECTID, s.SITE_NAME FROM "GIS"."BLDG_EVW" b, "GIS"."SITES" s
        WHERE sde.st_intersects(b.SHAPE, s.SHAPE) = 1
      SELECT t.NAME, SUM(t.SHAPE.len) AS TOTAL_LEN FROM "GIS"."ROADS_EVW" t GROUP BY t.NAME
  The SQL runs once (and on reload); its rows are kept by key (or by the join columns). Shapes and plain
  table columns come from the plugin's fast reader (spatial index, parallel sessions, local decoder), and
  only features in the SQL's result are shown. A simple one-table WHERE is also sent with every read, so
  rows the SQL left out are not even fetched.
* result (the SQL computes a geometry, e.g. sde.st_buffer / st_intersection, or returns no key): the SQL
  runs once, shapes are converted by Esri (sde.st_asbinary) and kept in memory.

Stored in the layer source as stquery='<base64 SQL>'.
"""

import base64
import datetime
import decimal
import re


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


def qi(name):
    return '"%s"' % name.replace('"', '""')


class QueryField(object):
    """One SQL column kept in memory: looks like a description field to the layer (after the real columns)."""
    __slots__ = ("name", "src", "sub", "fn", "values", "valuemap", "codes", "numeric", "exact", "kind", "qj")

    def __init__(self, name, qj, kind):
        self.name, self.src, self.sub, self.fn, self.kind, self.qj = name, None, None, None, kind, qj
        self.values = []
        self.valuemap, self.codes, self.numeric, self.exact = [], {}, False, True


# ------------------------------------------------------------------ values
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


def type_name(kind):
    return {"int": "NUMBER", "int64": "NUMBER", "double": "NUMBER", "date": "DATE",
            "datetime": "TIMESTAMP"}.get(kind, "VARCHAR2")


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


def jk(v):
    """Join value of a non-key column: the same text on both sides (table read and SQL)."""
    if v is None:
        return None
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    elif isinstance(v, decimal.Decimal) and v == v.to_integral_value():
        v = int(v)
    return str(v)


# ------------------------------------------------------------------ SQL text
def _strip_comments(s):
    out, i, q, n = [], 0, None, len(s)
    while i < n:
        ch = s[i]
        if q:
            out.append(ch)
            if ch == q:
                q = None
        elif ch in "'\"":
            q = ch
            out.append(ch)
        elif s.startswith("--", i):
            j = s.find("\n", i)
            i = n if j < 0 else j
            continue
        elif s.startswith("/*", i):
            j = s.find("*/", i + 2)
            out.append(" ")
            i = n if j < 0 else j + 2
            continue
        else:
            out.append(ch)
        i += 1
    return "".join(out)


def _mask(s):
    """Same length: quoted text and everything inside parentheses -> '_' (top level kept)."""
    out, depth, q = [], 0, None
    for ch in s:
        if q:
            out.append("_")
            if ch == q:
                q = None
            continue
        if ch in "'\"":
            q = ch
            out.append("_")
        elif ch == "(":
            depth += 1
            out.append("(" if depth == 1 else "_")
        elif ch == ")":
            depth -= 1
            out.append(")" if depth == 0 else "_")
        else:
            out.append(ch if depth == 0 else "_")
    return "".join(out)


_ID = r'(?:"[^"]+"|[A-Za-z_][\w$#]*)'
_ITEM = re.compile(r'^(?:(%s)\.)?(%s)(?:\s+(?:AS\s+)?(%s))?$' % (_ID, _ID, _ID), re.I | re.S)
_REL = re.compile(r'^\s*(?:(?:INNER|LEFT|RIGHT|FULL|CROSS|NATURAL|OUTER)\s+)*(%s(?:\.%s)?)(?:\s+(?!(?:ON|USING|WHERE)\b)(%s))?'
                  % (_ID, _ID, _ID), re.I | re.S)
_END = re.compile(r"\b(WHERE|GROUP\s+BY|ORDER\s+BY|HAVING|CONNECT\s+BY|START\s+WITH|UNION|INTERSECT|MINUS|FETCH|OFFSET)\b")


def _ident(t):
    if t is None:
        return None
    return t[1:-1] if t.startswith('"') else t.upper()


def analyze(sql, owner, table, colnames):
    """What the SELECT list and FROM say: {items: [(output name, layer column or None)] or None,
    where: one-table WHERE that may be sent with every read, or None}."""
    res = {"items": None, "where": None, "exact": False, "extra": [], "sql": None}
    s = _strip_comments(clean(sql))
    m = _mask(s)
    mu = m.upper()
    mm = re.match(r"\s*SELECT\s+((?:DISTINCT|UNIQUE|ALL)\s+)?", mu)
    if not mm:
        return res
    f = re.search(r"\bFROM\b", mu[mm.end():])
    if not f:
        return res
    a, b = mm.end(), mm.end() + f.start()
    sel, selm = s[a:b], m[a:b]
    raw, st = [], 0
    for i, ch in enumerate(selm + ","):
        if ch == ",":
            raw.append(sel[st:i].strip())
            st = i + 1
    rest, restm = s[b + 4:], mu[b + 4:]
    e = _END.search(restm)
    fend = e.start() if e else len(rest)
    # relations of the FROM clause: (name, alias); which of them is the layer's table
    rels, st = [], 0
    fm = restm[:fend]
    cuts = [0] + [x.end() for x in re.finditer(r",|\bJOIN\b", fm)]
    for k, c in enumerate(cuts):
        piece = rest[c:(cuts[k + 1] if k + 1 < len(cuts) else fend)]
        piece = re.sub(r",\s*$|\bJOIN\s*$", "", piece, flags=re.I)
        r = _REL.match(piece)
        if r:
            rels.append((r.group(1), _ident(r.group(2))))
    names = {n.upper(): n for n in colnames}
    tbl = {table.upper(), (table + "_EVW").upper()}

    def is_layer(rel):
        parts = [_ident(p) for p in re.findall(_ID, rel)]
        if not parts or parts[-1].upper() not in tbl:
            return False
        return len(parts) == 1 or parts[0].upper() == owner.upper()
    layer_alias = set()
    for rel, al in rels:
        if is_layer(rel):
            layer_alias.add(al or _ident(re.findall(_ID, rel)[-1]))
    only_layer = len(rels) == 1 and bool(layer_alias)
    items = []
    for it in raw:
        im = _ITEM.match(it)
        if not im or it.endswith("*"):
            if "*" in it:
                return res                                  # t.* / *: output columns not known from the text
            items.append((None, None))
            continue
        qual, col, alias = _ident(im.group(1)), _ident(im.group(2)), _ident(im.group(3))
        out = alias or col
        real = names.get(col.upper()) if not col.startswith('"') else None
        real = col if col in names.values() else real
        plain = real is not None and (alias is None or alias.upper() == real.upper()) and (
            (qual is not None and qual in layer_alias) or (qual is None and only_layer))
        items.append((out, real if plain else None))
    res["items"] = items
    # a one-table WHERE (alias t or none) - sent with every read: those rows only (a superset of the
    # result, so the kept keys still decide); never with ROWNUM or set operations
    if only_layer and e and e.group(1) == "WHERE":
        al = rels[0][1]
        w0 = e.end()
        e2 = _END.search(restm, w0)
        wtext = rest[w0:e2.start() if e2 else len(rest)].strip()
        bad = re.search(r"\b(UNION|INTERSECT|MINUS)\b", restm) or re.search(r"\bROWNUM\b|\bLEVEL\b|\bPRIOR\b", s.upper())
        if wtext and not bad:
            quals = {al} if al else {_ident(p) for p in re.findall(_ID, rels[0][0])[-1:]}
            if al != "T":
                if re.search(r"\bSELECT\b", wtext, re.I):
                    wtext = None                               # sub-queries: their own aliases, not rewritten
                else:
                    wtext = _requalify(wtext, quals)
            if wtext:
                res["where"] = wtext
    # every row of the table that passes the WHERE is in the result (one table, no HAVING / limits):
    # the layer's count is a plain COUNT(*) with that WHERE
    simple = only_layer and not re.search(
        r"\b(UNION|INTERSECT|MINUS|HAVING|FETCH|OFFSET|CONNECT\s+BY|START\s+WITH)\b", restm) \
        and not re.search(r"\bROWNUM\b|\bLEVEL\b|\bPRIOR\b", s.upper())
    res["exact"] = bool(simple and (not (e and e.group(1) == "WHERE") or res["where"]))
    # GROUP BY on the layer's table: plain table columns selected but not grouped (Oracle: ORA-00979) are
    # columns of each feature - read with the feature, not sent to Oracle (e.g. t.TYPE next to a total per name)
    g = re.search(r"\bGROUP\s+BY\b", restm)
    if only_layer and g and not re.search(r"\b(UNION|INTERSECT|MINUS)\b", restm):
        g2 = _END.search(restm, g.end())
        gtext = rest[g.end():g2.start() if g2 else len(rest)]
        grouped = {_ident(x).upper() for x in re.findall(r'(?:%s\.)?(%s)' % (_ID, _ID), gtext)}
        extra = [i for i, (o, r) in enumerate(items) if r is not None and r.upper() not in grouped]
        keep = [i for i in range(len(items)) if i not in extra]
        if extra and any(items[i][1] is not None for i in keep):     # still joined on a grouped column
            res["extra"] = [items[i][1] for i in extra]
            res["items"] = [items[i] for i in keep]
            res["sql"] = s[:a] + ", ".join(raw[i] for i in keep) + " " + s[b:]
    return res


def _requalify(text, quals):
    """Column qualifiers of the layer's table (its alias or name) -> t. (the alias of every read);
    text inside quotes is left alone."""
    qm = []
    q = None
    for ch in text:                                    # 1 = inside a string literal
        if q:
            qm.append(1)
            if ch == q:
                q = None
        elif ch == "'":
            q = ch
            qm.append(1)
        else:
            qm.append(0)
    out = []
    for qual in quals:
        pat = r'(?<![\w$#"])%s\s*\.' % (re.escape(qual) if qual.isupper() else re.escape('"%s"' % qual))
        for m in re.finditer(pat, text, re.I if qual.isupper() else 0):
            if not qm[m.start()]:
                out.append((m.start(), m.end()))
    res, pos = [], 0
    for a, b in sorted(out):
        res.append(text[pos:a] + "t.")
        pos = b
    res.append(text[pos:])
    return "".join(res)


# ------------------------------------------------------------------ running it
class Query(object):
    """The query layer's state: mode, columns, kept rows."""

    def __init__(self):
        self.mode = "fast"            # or "result"
        self.sql = ""
        self.names = []               # every output column (no geometry)
        self.plain = []               # fast: layer columns read by the fast reader, in SQL order
        self.join = []                # fast: [] = by key, else the layer columns joined on
        self.qnames, self.qkinds = [], []
        self.qpos = []                # output index of each kept column
        self.data = {}                # fast: key / join tuple -> (values of the kept columns)
        self.fields = []              # QueryField objects (fast)
        self.where = ""               # sent with every read (fast)
        self.exact = False            # fast: COUNT(*) with `where` is the layer's count
        self.count_cond = ""          # fast: otherwise this condition (the SQL as a sub-query) counts it
        self.geom = None              # result: output name of the geometry
        self.feats = []               # result: [fid, attrs, geometry, box]
        self.kinds = []               # result: kind of every output column
        self.srid = None
        self.key = None               # result: output column used as feature id when its values are unique


def _probe_geom(conn, sql, name):
    try:
        conn.fetchone("SELECT sde.st_srid(q.%s) FROM (%s) q WHERE 1 = 0" % (qi(name), sql))
        return True
    except Exception:
        return False


def prepare(conn, sql, owner, table, geom, colnames, key, st_cols):
    """Analyse and run the user's SQL once. Raises ValueError with a plain reason."""
    q = Query()
    q.sql = clean(sql)
    an = analyze(q.sql, owner, table, colnames)
    if an.get("sql"):
        q.sql = an["sql"]                    # columns of each feature (not grouped) left out of Oracle's SQL
    try:
        rows = conn.query("SELECT * FROM (%s) q WHERE 1 = 0" % q.sql)
        try:
            outs = list(rows.names)
        finally:
            rows.close()
    except Exception:
        # a driver that cannot describe a shape column: the names written in the SQL (a real SQL error is
        # raised again by the probe below)
        if not an["items"] or not all(n for n, _c in an["items"]):
            raise
        outs = [n for n, _c in an["items"]]
        conn.fetchone("SELECT 1 FROM (%s) q WHERE 1 = 0" % q.sql)
    items = an["items"] if an["items"] is not None and len(an["items"]) == len(outs) else None
    if items is None:                                          # not readable from the text: by name
        up = {c.upper(): c for c in colnames}
        items = [(n, up.get(n.upper())) for n in outs]
    plain = [items[i][1] for i in range(len(outs))]
    geoms = []
    for i, n in enumerate(outs):
        p = plain[i]
        if p is not None and (p.upper() == geom.upper() or p.upper() in set(c.upper() for c in st_cols)):
            geoms.append(i)
        elif p is not None:
            continue
        elif _probe_geom(conn, q.sql, n):
            geoms.append(i)
    computed = [i for i in geoms if not (plain[i] is not None and plain[i].upper() == geom.upper())]
    keyi = next((i for i in range(len(outs)) if plain[i] is not None and plain[i] == key), -1)
    if keyi < 0:
        keyi = next((i for i in range(len(outs)) if outs[i].upper() == key.upper() and i not in geoms), -1)
    joins = [i for i in range(len(outs)) if plain[i] is not None and i not in geoms]
    if not computed and (keyi >= 0 or joins):
        _fast(conn, q, outs, plain, geoms, keyi, joins, key, an)
        for c in an.get("extra") or []:
            if c != key and c not in q.plain and c not in q.join:
                q.plain.append(c)
    elif computed:
        q.mode = "result"
        q.geom = outs[computed[0]]
        q.names = [n for i, n in enumerate(outs) if i not in geoms]
        q.key = outs[keyi] if keyi >= 0 else None
    else:
        raise ValueError("the query must return the key column %s, a column of the table or a geometry" % key)
    return q


def _fast(conn, q, outs, plain, geoms, keyi, joins, key, an):
    q.mode = "fast"
    cols = [i for i in range(len(outs)) if i not in geoms]
    q.plain = []
    for i in cols:
        if plain[i] is not None and plain[i] != key and plain[i] not in q.plain:
            q.plain.append(plain[i])
    if keyi >= 0:
        q.join, jpos = [], [keyi]
        if an["where"] and plain[keyi] == key:
            q.where = an["where"]
    else:
        q.join, jpos = [plain[i] for i in joins], joins
        nn = " AND ".join("t.%s IS NOT NULL" % qi(c) for c in q.join)      # never joins: not even read
        # one-table SQL on the layer's table (e.g. totals per name): its WHERE also decides which features
        # get the joined values - exactly the features that passed it
        q.where = "(%s) AND %s" % (an["where"], nn) if an["where"] else nn
    q.qpos = [i for i in cols if plain[i] is None and i not in jpos]
    q.exact = bool(an.get("exact")) and (keyi < 0 or plain[keyi] == key)
    tcols = [key] if keyi >= 0 else q.join
    left = ", ".join("t." + qi(c) for c in tcols)
    q.count_cond = "%s IN (SELECT %s FROM (%s) q)" % (left if len(tcols) == 1 else "(%s)" % left,
                                                    ", ".join("q." + qi(outs[i]) for i in jpos), q.sql)
    taken = set(c.upper() for c in [key] + q.plain)
    q.qnames = []
    for i in q.qpos:
        n = outs[i]
        while n.upper() in taken:
            n += "_Q"
        taken.add(n.upper())
        q.qnames.append(n)
    q.names = outs
    q._jpos, q._sel = jpos, cols
    fetch_fast(conn, q)
    q.fields = [QueryField(n, j, k) for j, (n, k) in enumerate(zip(q.qnames, q.qkinds))]
    refresh_values(q.fields, q.data)


def _select(q, cols):
    return "SELECT %s FROM (%s) q" % (", ".join("q." + qi(q.names[i]) for i in cols), q.sql)


def fetch_fast(conn, q):
    """(Re)run the SQL: kept values by key / join tuple. Refreshes q.data in place."""
    jpos, qpos = q._jpos, q.qpos
    sel = list(jpos) + list(qpos)
    rows = conn.query(_select(q, sel), None, 10000)
    raw = {}
    nj = len(jpos)
    try:
        for r in rows:
            if not q.join:
                k = r[0]
                if k is None:
                    continue
                k = int(k)
            else:
                k = tuple(jk(v) for v in r[:nj])
                if None in k:
                    continue
            raw[k] = tuple(r[nj:])
    finally:
        rows.close()
    if not q.qkinds:
        q.qkinds = [_kind(v[j] for v in raw.values()) for j in range(len(qpos))]
    kinds = q.qkinds
    q.data.clear()
    q.data.update((k, tuple(_norm(v[j], kinds[j]) for j in range(len(qpos)))) for k, v in raw.items())
    if q.fields:
        refresh_values(q.fields, q.data)


def fetch_result(conn, q, subset="", wkb_to_geometry=None):
    """Result mode: run the SQL, keep every feature (Esri converts the shapes). -> list of features."""
    names = q.names
    sql = "SELECT %s, sde.st_asbinary(t.%s), sde.st_srid(t.%s) FROM (%s) t%s" % (
        ", ".join("t." + qi(n) for n in names) if names else "NULL", qi(q.geom), qi(q.geom), q.sql,
        (" WHERE (%s)" % subset) if subset else "")
    rows = conn.query(sql, None, 5000)
    out, n = [], len(names) if names else 1
    try:
        raw = [tuple(r) for r in rows]
    finally:
        rows.close()
    if not q.kinds:
        q.kinds = [_kind(r[j] for r in raw) for j in range(len(names))]
    srid = None
    ki = names.index(q.key) if q.key in names else -1
    ids = None
    if ki >= 0:
        ids = [r[ki] for r in raw]
        if None in ids or len(set(ids)) != len(ids):
            ids = None
    for i, r in enumerate(raw):
        g = wkb_to_geometry(r[n]) if r[n] is not None else None
        if srid is None and r[n + 1] is not None:
            srid = int(r[n + 1])
        attrs = [_norm(r[j], q.kinds[j]) for j in range(len(names))]
        out.append([int(ids[i]) if ids else i + 1, attrs, g])
    q.srid = srid
    return out


# ------------------------------------------------------------------ layer filter of a query layer
_AND = re.compile(r"\bAND\b", re.I)
_BETWEEN = re.compile(r"\bBETWEEN\b", re.I)
_STR = re.compile(r"'(?:[^']|'')*'")
_IDENT = re.compile(r'"([^"]+)"|([A-Za-z_][\w$#]*)')


def _unwrap(p):
    """(a OR b) -> a OR b when the parentheses enclose the whole text."""
    while p.startswith("(") and p.endswith(")"):
        m = _mask(p)
        if m.find(")") != len(p) - 1:
            break
        p = p[1:-1].strip()
    return p


def conjuncts(text):
    """The parts of a filter joined by AND at its top level (BETWEEN x AND y kept whole)."""
    text = _unwrap(_strip_comments(text or "").strip())
    m = _mask(text)
    parts, start = [], 0
    for a in _AND.finditer(m):
        piece = m[start:a.start()]
        if len(_BETWEEN.findall(piece)) > len(_AND.findall(piece)):
            continue                                       # the AND of a BETWEEN
        parts.append(text[start:a.start()].strip())
        start = a.end()
    parts.append(text[start:].strip())
    return [_unwrap(x) for x in parts if x]


def refs(text):
    """Upper-case names (quoted or not) written in a filter, outside strings."""
    return {(a or b).upper() for a, b in _IDENT.findall(_STR.sub("''", text))}


def _and(parts):
    return " AND ".join("(%s)" % x for x in parts) if len(parts) > 1 else (parts[0] if parts else "")


def split_filter(text, qnames, colnames):
    """Layer filter of a query layer -> (Oracle part, part on query columns only, part on both).
    The table has no query columns: the second part is applied to the SQL's rows in memory, the third to each
    feature read."""
    qs = {n.upper() for n in qnames}
    cs = {c.upper() for c in colnames}
    sql, qonly, mixed = [], [], []
    for x in conjuncts(text):
        r = refs(x)
        if not r & qs:
            sql.append(x)
        elif r & cs:
            mixed.append(x)
        else:
            qonly.append(x)
    return _and(sql), _and(qonly), _and(mixed)


def refresh_values(fields, data, limit=10000):
    for f in fields:
        j = f.qj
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
