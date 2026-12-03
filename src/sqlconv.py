# -*- coding: utf-8 -*-
"""
SQL of a query layer / a layer filter between Oracle (Esri ST_Geometry) and PostgreSQL (PostGIS).

Only what differs in common SQL is rewritten; anything else is left as written and the target database
judges it (Change source > Check runs the result there, with no rows read):

  Oracle (ST_Geometry)                  PostgreSQL (PostGIS)
  t.SHAPE.len / .area / .minx ...       ST_Length(t.geom) / ST_Area / ST_XMin ...
  sde.st_intersects(a, b) = 1           ST_Intersects(a, b)            (= 0 -> NOT ...)
  sde.st_aggr_union(g)                  ST_Union(g)
  sde.st_symmetricdiff(a, b)            ST_SymDifference(a, b)
  sde.st_xxx(...)                       st_xxx(...)
  NVL(a, b)                             COALESCE(a, b)
  MINUS                                 EXCEPT
  SYSDATE                               CURRENT_TIMESTAMP
  FETCH FIRST n ROWS ONLY               (the same; LIMIT n -> FETCH FIRST n ROWS ONLY)
  "UPPER" quoted names                  "lower" quoted names

Oracle-only (ROWNUM, DECODE, CONNECT BY, (+), DUAL, SHAPE.entity) and PostgreSQL-only (:: casts, ILIKE,
ST_DWithin) constructs raise ConvError with the reason.
"""

import re

PREDICATES = ("intersects", "contains", "within", "touches", "crosses", "overlaps", "equals", "disjoint")
_PARTS = {"len": "ST_Length", "area": "ST_Area", "minx": "ST_XMin", "miny": "ST_YMin", "maxx": "ST_XMax",
          "maxy": "ST_YMax", "numpts": "ST_NPoints", "srid": "ST_SRID"}
_PART_OF = {v.upper(): k for k, v in _PARTS.items()}


class ConvError(ValueError):
    pass


# ------------------------------------------------------------------ text helpers
def _lit_mask(sql):
    """List: 1 where the character is inside a '...' string literal."""
    out, q = [], False
    for ch in sql:
        if q:
            out.append(1)
            if ch == "'":
                q = False
        elif ch == "'":
            q = True
            out.append(1)
        else:
            out.append(0)
    return out


def _code_mask(sql):
    """Same length: string literals and quoted names -> '_' (to search keywords and calls safely)."""
    out, q = [], None
    for ch in sql:
        if q:
            out.append("_")
            if ch == q:
                q = None
        elif ch in "'\"":
            q = ch
            out.append("_")
        else:
            out.append(ch)
    return "".join(out)


def _close(sql, i):
    """Index of the ')' matching the '(' at i (quotes respected), or -1."""
    depth, q = 0, None
    for j in range(i, len(sql)):
        ch = sql[j]
        if q:
            if ch == q:
                q = None
        elif ch in "'\"":
            q = ch
        elif ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                return j
    return -1


def _sub(sql, pattern, repl, flags=re.I):
    """re.sub outside string literals and quoted names."""
    m = _code_mask(sql)
    out, pos = [], 0
    for x in re.finditer(pattern, m, flags):
        out.append(sql[pos:x.start()])
        out.append(repl(x, sql[x.start():x.end()]) if callable(repl) else x.expand(repl))
        pos = x.end()
    out.append(sql[pos:])
    return "".join(out)


def _forbid(sql, items):
    m = _code_mask(sql)
    for pat, why in items:
        if re.search(pat, m, re.I):
            raise ConvError(why)


def case_names(sql, upper):
    """Quoted names: "ROADS" -> "roads" (to PostgreSQL) or "roads" -> "ROADS" (to Oracle); mixed case kept."""
    lit = _lit_mask(sql)

    def rep(x):
        if lit[x.start()]:
            return x.group(0)
        n = x.group(1)
        if upper and n == n.lower():
            return '"%s"' % n.upper()
        if not upper and n == n.upper():
            return '"%s"' % n.lower()
        return x.group(0)
    return re.sub(r'"([^"]+)"', rep, sql)


def rename(sql, old, new):
    """A column name (quoted or not, any case) -> new, written as a plain name."""
    if not old or not new or old.upper() == new.upper():
        return sql
    lit = _lit_mask(sql)
    pat = r'(?<![\w$#"])(?:"%s"|%s)(?![\w$#"])' % (re.escape(old), re.escape(old))

    def rep(x):
        if lit[x.start()]:
            return x.group(0)
        return new
    return re.sub(pat, rep, sql, flags=re.I)


def _args(sql, i, j):
    """Top-level arguments of the call whose parentheses are at i..j."""
    out, depth, q, st = [], 0, None, i + 1
    for k in range(i + 1, j):
        ch = sql[k]
        if q:
            if ch == q:
                q = None
        elif ch in "'\"":
            q = ch
        elif ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        elif ch == "," and depth == 0:
            out.append(sql[st:k])
            st = k + 1
    out.append(sql[st:j])
    return [a for a in out if a.strip()]


# ------------------------------------------------------------------ Oracle -> PostgreSQL
def ora_to_pg(sql, ora_geom="SHAPE", pg_geom="geom"):
    _forbid(sql, [(r"\bROWNUM\b", "ROWNUM (Oracle only)"), (r"\bDECODE\s*\(", "DECODE (Oracle only - use CASE)"),
                  (r"\bCONNECT\s+BY\b", "CONNECT BY (Oracle only)"), (r"\(\+\)", "(+) outer join (Oracle only)"),
                  (r"\bDUAL\b", "DUAL (Oracle only)"), (r"\.\s*entity\b", "SHAPE.entity (Esri only)"),
                  (r"\bsde\s*\.\s*st_envintersects\b", "sde.st_envintersects (Esri only - use st_intersects)")])
    # stored parts of the shape: t.SHAPE.len -> ST_Length(t.geom)
    sql = _sub(sql, r'((?:[A-Za-z_][\w$#]*|_+)\s*\.\s*)?([A-Za-z_][\w$#]*|_+)\s*\.\s*(len|area|minx|miny|maxx|maxy|numpts|srid)\b',
               lambda x, t: _part_pg(x, t, ora_geom, pg_geom))
    # Esri predicates return 1 / 0, PostGIS ones true / false
    m = _code_mask(sql)
    calls = [x for x in re.finditer(r"\bsde\s*\.\s*st_(%s)\s*\(" % "|".join(PREDICATES), m, re.I)]
    for x in reversed(calls):
        i = x.end() - 1
        j = _close(sql, i)
        if j < 0:
            continue
        tail = re.match(r"\s*(=|<>|!=)\s*([01])(?![\w.])", sql[j + 1:])
        call = "ST_%s%s" % (x.group(1).capitalize(), sql[i:j + 1])
        if tail:
            true = (tail.group(1) == "=") == (tail.group(2) == "1")
            sql = sql[:x.start()] + ("" if true else "NOT ") + call + sql[j + 1 + tail.end():]
        else:
            sql = sql[:x.start()] + call + sql[j + 1:]
    sql = _sub(sql, r"\bsde\s*\.\s*st_aggr_union\s*\(", "ST_Union(")
    sql = _sub(sql, r"\bsde\s*\.\s*st_symmetricdiff\s*\(", "ST_SymDifference(")
    sql = _sub(sql, r"\bsde\s*\.\s*(st_\w+)\s*\(", r"\1(")
    sql = _sub(sql, r"\bNVL\s*\(", "COALESCE(")
    sql = _sub(sql, r"\bMINUS\b", "EXCEPT")
    sql = _sub(sql, r"\bSYSDATE\b", "CURRENT_TIMESTAMP")
    sql = rename(sql, ora_geom, pg_geom)
    return case_names(sql, upper=False)


def _part_pg(x, text, ora_geom, pg_geom):
    col = text[x.start(2) - x.start():x.end(2) - x.start()].strip('"')
    if col.upper() != ora_geom.upper():
        return text                                        # owner.table.column etc.
    qual = text[:x.start(2) - x.start()] if x.group(1) else ""
    return "%s(%s%s)" % (_PARTS[x.group(3).lower()], qual, pg_geom)


# ------------------------------------------------------------------ PostgreSQL -> Oracle
_DBM = re.compile(r'^\s*SELECT\s+row_number\s*\(\s*\)\s*over\s*\(\s*\)\s*AS\s+"?_uid_"?\s*,\s*\*\s+FROM\s*\((.*)\)\s*'
                  r'(?:AS\s+)?"?_subq_\d+_"?\s*$', re.I | re.S)


def unwrap_dbmanager(sql):
    """QGIS DB Manager wraps a SQL layer as SELECT row_number() over () AS _uid_,* FROM (<sql>) AS _subq_1_ ->
    the user's own SQL (the plugin finds the key itself)."""
    m = _DBM.match(sql or "")
    return m.group(1).strip() if m else sql


_KW = {"SELECT", "LATERAL", "ONLY", "UNNEST", "VALUES", "WITH"}


def qualify(sql, owner):
    """Tables written without owner after FROM / JOIN -> owner.table (Oracle would look in the login schema)."""
    m = _code_mask(sql)

    def in_function(pos):
        """FROM inside a function call (EXTRACT(YEAR FROM d), TRIM(... FROM x), SUBSTRING(x FROM 1)), not in a
        sub-query or at the top level."""
        depth = 0
        for k in range(pos - 1, -1, -1):
            if m[k] == ")":
                depth += 1
            elif m[k] == "(":
                if depth == 0:
                    return not re.match(r"\(\s*(SELECT|WITH)\b", m[k:], re.I)
                depth -= 1
        return False

    def rep(x, t):
        name = x.group(2)
        if name.upper() in _KW or in_function(x.start()):
            return t
        return "%s%s.%s" % (t[:x.start(2) - x.start()], owner, t[x.start(2) - x.start():])
    return _sub(sql, r'\b(FROM|JOIN)\s+([A-Za-z_][\w$#]*)\b(?!\s*[.(])', rep)


def _drop_alias_as(sql):
    """Oracle refuses AS before a table alias: FROM a.roads AS t, JOIN (...) AS x -> without AS."""
    sql = _sub(sql, r'\b(FROM|JOIN)(\s+(?:_+|[A-Za-z_][\w$#]*)(?:\s*\.\s*(?:_+|[A-Za-z_][\w$#]*))?)\s+AS\s+',
               lambda x, t: t[:x.end(2) - x.start()] + " ")
    m = _code_mask(sql)
    for x in reversed(list(re.finditer(r'\)\s*AS\s+(?=[A-Za-z_"])', m, re.I))):
        depth, k = 0, x.start()                       # the matching '(' - a sub-query in FROM / JOIN?
        while k >= 0:
            if m[k] == ")":
                depth += 1
            elif m[k] == "(":
                depth -= 1
                if depth == 0:
                    break
            k -= 1
        before = m[:k].rstrip()
        if k > 0 and re.search(r"(\bFROM|\bJOIN|,)$", before, re.I) and re.match(r"\(\s*(SELECT|WITH)\b", m[k:], re.I):
            sql = sql[:x.start() + 1] + " " + sql[x.end():]
    return sql


def pg_to_ora(sql, pg_geom="geom", ora_geom="SHAPE", pg_key=None, ora_key=None, owner=None):
    sql = unwrap_dbmanager(sql)
    _forbid(sql, [(r"::", ":: cast (PostgreSQL only - use CAST(x AS type))"), (r"\bILIKE\b", "ILIKE (PostgreSQL only)"),
                  (r"\bst_dwithin\s*\(", "ST_DWithin (no Esri function - use sde.st_distance(a, b) < d)")])
    sql = _sub(sql, r"\bLIMIT\s+(\d+)\s*$", r"FETCH FIRST \1 ROWS ONLY")
    sql = _drop_alias_as(sql)
    sql = _sub(sql, r"\b(row_number|rank|dense_rank)\s*\(\s*\)\s*over\s*\(\s*\)", r"\1() OVER (ORDER BY NULL)")
    sql = _sub(sql, r"\bnow\s*\(\s*\)|\bCURRENT_TIMESTAMP\b", "SYSDATE")
    # a bare true / false condition (ON true, WHERE false) -> 1 = 1 / 1 = 0; compared (= true) -> 1 / 0
    sql = _sub(sql, r"\b(ON|WHERE|AND|OR|NOT|WHEN|HAVING)\s+(true|false)\b(?!\s*(?:=|<>|!=))",
               lambda x, t: "%s 1 = %s" % (t[:x.end(1) - x.start()], "1" if x.group(2).lower() == "true" else "0"))
    sql = _sub(sql, r"(?<![\w.])true\b", "1")
    sql = _sub(sql, r"(?<![\w.])false\b", "0")
    if owner:
        sql = qualify(sql, owner)
    # ST_Length(t.geom) -> t.SHAPE.len (Esri's stored value: no conversion of the shape)
    gq = r'(?:"%s"|%s)' % (re.escape(pg_geom), re.escape(pg_geom))
    sql = _sub(sql, r"\b(ST_Length|ST_Area|ST_XMin|ST_YMin|ST_XMax|ST_YMax|ST_NPoints|ST_SRID)\s*\(\s*((?:[A-Za-z_][\w$#]*|_+)\s*\.\s*)?(%s|_+)\s*\)"
               % gq, lambda x, t: _part_ora(x, t, pg_geom, ora_geom))
    # predicates: true / false -> = 1
    m = _code_mask(sql)
    calls = [x for x in re.finditer(r"(?<![\w$#.])st_(%s)\s*\(" % "|".join(PREDICATES), m, re.I)]
    for x in reversed(calls):
        i = x.end() - 1
        j = _close(sql, i)
        if j < 0:
            continue
        cmp_ = re.match(r"\s*(=|<>|!=|<|>)", sql[j + 1:])
        sql = sql[:x.start()] + "sde.st_%s" % x.group(1).lower() + sql[i:j + 1] + ("" if cmp_ else " = 1") + sql[j + 1:]
    # ST_Union(g) (aggregate) / ST_Union(a, b)
    m = _code_mask(sql)
    for x in reversed(list(re.finditer(r"(?<![\w$#.])st_union\s*\(", m, re.I))):
        i = x.end() - 1
        j = _close(sql, i)
        if j > 0:
            name = "sde.st_aggr_union" if len(_args(sql, i, j)) == 1 else "sde.st_union"
            sql = sql[:x.start()] + name + sql[i:]
    sql = _sub(sql, r"(?<![\w$#.])st_symdifference\s*\(", "sde.st_symmetricdiff(")
    sql = _sub(sql, r"(?<![\w$#.])(st_\w+)\s*\(", lambda x, t: "sde.%s(" % x.group(1).lower())
    sql = _sub(sql, r"\bEXCEPT\b", "MINUS")
    sql = rename(sql, pg_geom, ora_geom)
    if pg_key and ora_key:
        sql = rename(sql, pg_key, ora_key)
    return case_names(sql, upper=True)


_ESRI_FN = {"len": "st_length", "area": "st_area", "minx": "st_minx", "miny": "st_miny", "maxx": "st_maxx",
            "maxy": "st_maxy", "numpts": "st_numpoints", "srid": "st_srid"}


def _part_ora(x, text, pg_geom, ora_geom):
    part = _PART_OF[x.group(1).upper()]
    qual = text[x.start(2) - x.start():x.end(2) - x.start()].replace(" ", "") if x.group(2) else ""
    if not qual:                                   # Oracle reads t.SHAPE.len only with the table's alias
        return "sde.%s(%s)" % (_ESRI_FN[part], ora_geom)
    return "%s%s.%s" % (qual, ora_geom, part)


def filter_to(sql, to_pg):
    """A layer filter: only the case of quoted names differs (and the few functions above)."""
    if not sql:
        return sql
    return ora_to_pg(sql, "", "") if to_pg else pg_to_ora(sql, "", "")


def first_relation(sql):
    """(owner, table) of the first relation after FROM (owner.table) - the layer's table of a query."""
    m = _code_mask(sql)
    x = re.search(r'\bFROM\s+', m, re.I)
    if not x:
        return None
    r = re.match(r'\s*("[^"]+"|[A-Za-z_][\w$#]*)\s*\.\s*("[^"]+"|[A-Za-z_][\w$#]*)', sql[x.end():])
    if not r:
        return None
    return r.group(1), r.group(2)
