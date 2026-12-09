# -*- coding: utf-8 -*-
"""
Change source: move the project's layers from one connection to another, optionally with other owner (schema)
names. Each layer keeps everything but its connection: id, name, style, labels, filter, query, joins, forms
and its place in the Layers panel.

  ST Geometry -> ST Geometry   (e.g. dev -> prod)
  PostgreSQL  -> ST Geometry   (a.buildings -> B.BUILDINGS: upper case, geometry / key from Esri's catalog)
  ST Geometry -> PostgreSQL    (B.BUILDINGS -> a.buildings: lower case, geometry / key from PostGIS)
  PostgreSQL  -> PostgreSQL

PostgreSQL connections: QGIS's saved ones and the services of pg_service.conf. Filters and query layers are
translated (sqlconv.py); a plugin query layer becomes a PostgreSQL SQL layer that returns the same features
and columns (and back).

Check first (nothing changes): on the target database the table and its geometry column exist, the layer's
filter and query run there (no rows read). Change switches the layers that passed; Undo puts back the
previous sources.
"""

import os
import re

from qgis.core import QgsDataSourceUri, QgsProject, QgsDataProvider, QgsWkbTypes, QgsProviderRegistry

from . import backend as B
from . import queryfields as QF
from . import sqlconv as SC

PROVIDER_KEY = "stgeometry"
PG_KEY = "postgres"
PG_KINDS = ("pg", "pgsvc", "pguri")
# measured on the old database: recomputed on the new one
_MEASURED = ("stdec", "stext", "strows", "stkeys", "stcrs", "stcurve")
OK, WARN, FAIL = "OK", "WARNING", "FAILED"
# options every ST Geometry layer gets from the Add dialog: read through the versioned view (DEFAULT) when
# there is one, domain / subtype descriptions
FIXED = ("stevw", "stdomains")


def _set_fixed(u):
    for p in FIXED:
        u.removeParam(p)
        u.setParam(p, "1")


def needs_fixed(layer):
    """An ST Geometry layer without the fixed options (moved by 1.8 from PostgreSQL, or older)."""
    if _provider(layer) != PROVIDER_KEY:
        return False
    u = QgsDataSourceUri(layer.source())
    return any(not (u.hasParam(p) and u.param(p) == "1") for p in FIXED)


def is_pg(conn):
    return conn is not None and tuple(conn)[0] in PG_KINDS


# ------------------------------------------------------------------ PostgreSQL connections
def _pg_md():
    return QgsProviderRegistry.instance().providerMetadata(PG_KEY)


def pg_connection_names():
    """QGIS's saved PostgreSQL connections."""
    try:
        return sorted(_pg_md().connections().keys())
    except Exception:
        return []


def _service_files():
    env = os.environ
    files = []
    if env.get("PGSERVICEFILE"):
        files.append(env["PGSERVICEFILE"])
    if os.name == "nt" and env.get("APPDATA"):
        files.append(os.path.join(env["APPDATA"], "postgresql", ".pg_service.conf"))
    files.append(os.path.expanduser("~/.pg_service.conf"))
    if env.get("PGSYSCONFDIR"):
        files.append(os.path.join(env["PGSYSCONFDIR"], "pg_service.conf"))
    return files


def pg_service_names():
    """The services of pg_service.conf ([name] sections)."""
    names = set()
    for f in _service_files():
        try:
            with open(f, encoding="utf-8", errors="replace") as fh:
                for line in fh:
                    m = re.match(r"\s*\[([^\]]+)\]", line)
                    if m:
                        names.add(m.group(1).strip())
        except Exception:
            pass
    return sorted(names)


def pg_conn_uri(conn):
    """QgsDataSourceUri with only the connection part of a PostgreSQL target."""
    kind, name = tuple(conn)
    if kind == "pgsvc":
        return QgsDataSourceUri("service='%s'" % name.replace("'", "\\'"))
    if kind == "pg":
        return QgsDataSourceUri(_pg_md().findConnection(name).uri())
    raise ValueError("not a PostgreSQL connection that can be chosen: %s" % name)


def pg_exec(conn, sql):
    """Rows of a SQL run on a PostgreSQL target (QGIS's own connection API)."""
    c = _pg_md().createConnection(pg_conn_uri(conn).uri(False), {})
    return c.executeSql(sql)


def _pg_lit(s):
    return "'%s'" % s.replace("'", "''")


# ------------------------------------------------------------------ live preview (the tab, before Check)
_PREVIEW = [False]      # check() without test queries on the target: only catalog reads (cached)
_CAT = {}               # catalog cache while previewing: cleared when the target changes and by Check


def clear_cache():
    _CAT.clear()


def preview(layers, to_conn, mapping, from_conn=None, edits=None, domains=None):
    """What Check would give - target table, query SQL, filter, domain values - without running anything on the
    target (catalog reads only, cached). -> [(layer, new source, status, reason)]; status is not final."""
    _PREVIEW[0] = True
    try:
        return check(layers, to_conn, mapping, from_conn, edits, domains)
    finally:
        _PREVIEW[0] = False


def _cached(key, fn):
    if not _PREVIEW[0]:
        return fn()
    if key not in _CAT:
        _CAT[key] = fn()
    return _CAT[key]


def _ora_cols(conn, owner, table):
    """{column: data type} of an Oracle table (cached while previewing)."""
    return _cached(("ora", owner, table), lambda: {r[0]: r[1] for r in conn.fetchall(
        "SELECT column_name, data_type FROM all_tab_columns WHERE owner = :o AND table_name = :t",
        {"o": owner, "t": table})})


def _pg_table_info(to, schema, table):
    """-> (columns {name: type}, geometry column or None, primary key column or None)."""
    return _cached(("pg", tuple(to), schema, table), lambda: _pg_table_info_read(to, schema, table))


def _pg_table_info_read(to, schema, table):
    cols = {r[0]: r[1] for r in pg_exec(to, "SELECT column_name, udt_name FROM information_schema.columns "
                                          "WHERE table_schema = %s AND table_name = %s" % (_pg_lit(schema), _pg_lit(table)))}
    geom = None
    try:
        rows = pg_exec(to, "SELECT f_geometry_column FROM geometry_columns WHERE f_table_schema = %s AND f_table_name = %s"
                       % (_pg_lit(schema), _pg_lit(table)))
        geom = rows[0][0] if rows else None
    except Exception:
        pass
    if geom is None:
        geom = next((c for c, t in cols.items() if str(t).lower() in ("geometry", "geography")), None)
    pk = None
    try:
        rows = pg_exec(to, "SELECT a.attname FROM pg_index i JOIN pg_attribute a ON a.attrelid = i.indrelid "
                           "AND a.attnum = ANY(i.indkey) WHERE i.indisprimary AND i.indrelid = "
                           "to_regclass(%s)" % _pg_lit('"%s"."%s"' % (schema, table)))
        if len(rows) == 1:
            pk = rows[0][0]
    except Exception:
        pass
    return cols, geom, pk


# ------------------------------------------------------------------ layers and connections
def _saved_pg():
    out = []
    for n in pg_connection_names():
        try:
            c = pg_conn_uri(("pg", n))
        except Exception:
            continue
        out.append((n, (c.host(), c.port() or "5432", c.database())))
    return out


def conn_of(source, provider=PROVIDER_KEY, saved=None):
    """(kind, name) of a layer source: ('cfg', name) connections.json, ('qgis', name) QGIS Oracle connection,
    ('uri', ...) written in the source; PostgreSQL: ('pg', saved connection), ('pgsvc', service), ('pguri', ...)."""
    u = QgsDataSourceUri(source)
    if provider == PG_KEY:
        if u.service():
            return "pgsvc", u.service()
        for n, hpd in (saved if saved is not None else _saved_pg()):
            if hpd == (u.host(), u.port() or "5432", u.database()):
                return "pg", n
        return "pguri", "%s/%s %s" % (u.host(), u.database(), u.username())
    if u.hasParam("stcfg") and u.param("stcfg"):
        return "cfg", u.param("stcfg")
    if u.hasParam("stconn") and u.param("stconn"):
        return "qgis", u.param("stconn")
    return "uri", "%s/%s %s" % (u.host(), u.database(), u.username())


def label(conn):
    kind, name = tuple(conn)
    if kind == "cfg":
        return "%s   [connections.json]" % name
    if kind == "pgsvc":
        return "service %s   [PostgreSQL]" % name
    if kind in PG_KINDS:
        return "%s   [PostgreSQL]" % name
    return name


def _provider(l):
    return getattr(l, "providerType", lambda: "")()


def st_layers():
    return [l for l in QgsProject.instance().mapLayers().values() if _provider(l) == PROVIDER_KEY]


def movable_layers():
    """ST Geometry and PostgreSQL vector layers of the project."""
    return [l for l in QgsProject.instance().mapLayers().values() if _provider(l) in (PROVIDER_KEY, PG_KEY)]


def connections_in_project():
    """{conn: [layers]} of the project's ST Geometry and PostgreSQL layers."""
    out = {}
    layers = movable_layers()
    saved = _saved_pg() if any(_provider(l) == PG_KEY for l in layers) else []
    for l in layers:
        out.setdefault(conn_of(l.source(), _provider(l), saved), []).append(l)
    return out


def owners(layers):
    """Owners (schemas) of the layers, also the one after FROM in PostgreSQL SQL layers / query layers."""
    out = set()
    for l in layers:
        u = QgsDataSourceUri(l.source())
        out.add(u.schema().strip('"'))
        sql = SC.unwrap_dbmanager(u.table()[1:-1]) if u.table().startswith("(") else (
            QF.decode(u.param("stquery")) if u.hasParam("stquery") and u.param("stquery") else "")
        rel = SC.first_relation(sql) if sql else None
        if rel:
            out.add(rel[0].strip('"'))
    return sorted(out - {""})


def layer_scheme(l):
    """The scheme (owner) of a layer's table; for a PostgreSQL SQL layer the one after its first FROM."""
    u = QgsDataSourceUri(l.source())
    s = u.schema().strip('"')
    if not s and u.table().startswith("("):
        rel = SC.first_relation(SC.unwrap_dbmanager(u.table()[1:-1]))
        s = rel[0].strip('"') if rel else ""
    return s


def db_schemes(conn):
    """Schemes of a database that hold spatial tables (Oracle: ST_GEOMETRY columns; PostgreSQL: PostGIS
    geometry columns), sorted. [] when the database cannot be read (e.g. a connection written in a source)."""
    kind = tuple(conn)[0]
    if kind in ("uri", "pguri"):
        return []
    if is_pg(conn):
        try:
            rows = pg_exec(conn, "SELECT DISTINCT f_table_schema FROM geometry_columns ORDER BY 1")
        except Exception:
            rows = []
        if not rows:
            rows = pg_exec(conn, "SELECT schema_name FROM information_schema.schemata WHERE schema_name NOT LIKE "
                                 "'pg\\_%' AND schema_name <> 'information_schema' ORDER BY 1")
        return [r[0] for r in rows if r and r[0]]
    c = B.get_backend(_target_conn_uri(conn)).acquire()
    try:
        rows = c.fetchall("SELECT DISTINCT owner FROM all_tab_columns WHERE data_type = 'ST_GEOMETRY' "
                          "AND owner NOT IN ('SDE', 'SYS', 'SYSTEM', 'MDSYS') ORDER BY 1")
    finally:
        c.close()
    return [r[0] for r in rows if r and r[0]]


def default_owner(owner, from_conn, to_conn):
    """Same name; between Oracle and PostgreSQL in the other's case (GIS <-> gis)."""
    if from_conn is None or to_conn is None or is_pg(from_conn) == is_pg(to_conn):
        return owner
    return owner.lower() if is_pg(to_conn) else owner.upper()


def _cased(name, to_conn, cross):
    if not cross:
        return name
    return name.lower() if is_pg(to_conn) else name.upper()


def map_owner_sql(sql, mapping):
    """Owner names in a query layer's SQL (OWNER. or "OWNER".) -> their new names; text in quotes kept."""
    pairs = [(a, b) for a, b in mapping.items() if b and a != b]
    if not pairs:
        return sql
    lit = []
    q = None
    for ch in sql:                                  # 1 = inside a string literal
        if q:
            lit.append(1)
            if ch == q:
                q = None
        elif ch == "'":
            q = ch
            lit.append(1)
        else:
            lit.append(0)
    hits = []
    for old, new in pairs:
        for pat, rep in ((r'(?<![\w$#"])"%s"(?=\s*\.)' % re.escape(old), '"%s"' % new),
                         (r'(?<![\w$#"])%s(?=\s*\.)' % re.escape(old), new)):
            for m in re.finditer(pat, sql, 0 if pat.startswith('(?<![\\w$#"])"') else re.I):
                if not lit[m.start()]:
                    hits.append((m.start(), m.end(), rep))
    hits.sort()
    out, pos = [], 0
    for a, b, rep in hits:
        if a < pos:
            continue
        out.append(sql[pos:a] + rep)
        pos = b
    out.append(sql[pos:])
    return "".join(out)


def _full_mapping(layers, mapping, from_conn, to_conn):
    """Every owner of the layers -> its target name (in the target's case)."""
    cross = from_conn is not None and is_pg(from_conn) != is_pg(to_conn)
    m = {}
    for o in owners(layers):
        new = mapping.get(o) or default_owner(o, from_conn, to_conn)
        m[o] = _cased(new, to_conn, cross)
    for o, new in mapping.items():                    # owners named in the tab but not found in the sources
        if o not in m and new:
            m[o] = _cased(new, to_conn, cross)
    return m


# ------------------------------------------------------------------ ST Geometry -> ST Geometry
def new_source(layer, to_conn, mapping):
    """The layer's source on the other ST Geometry connection (and owner)."""
    u = QgsDataSourceUri(layer.source())
    for p in ("stcfg", "stconn") + _MEASURED:
        u.removeParam(p)
    kind, name = tuple(to_conn)
    u.setParam("stcfg" if kind == "cfg" else "stconn", name)
    owner = u.schema().strip('"')
    new_owner = mapping.get(owner) or owner
    u.setDataSource(new_owner, u.table().strip('"'), u.geometryColumn(), u.sql(), u.keyColumn())
    u.setWkbType(QgsWkbTypes.Unknown if hasattr(QgsWkbTypes, "Unknown") else 0)
    u.removeParam("stcalcext")
    u.setParam("stcalcext", "1")                  # exact extent of the new table
    _set_fixed(u)
    if u.hasParam("stquery") and u.param("stquery"):
        sql = map_owner_sql(QF.decode(u.param("stquery")), mapping)
        u.removeParam("stquery")
        u.setParam("stquery", QF.encode(sql))
    return u.uri(False)


def _target_conn_uri(to_conn):
    u = QgsDataSourceUri()
    u.setParam("stcfg" if to_conn[0] == "cfg" else "stconn", to_conn[1])
    return u


def _first_line(e, n=None):
    """The message of an error on one line (whole: the tab shows it in full)."""
    return " ".join(x.strip() for x in str(e).splitlines() if x.strip())


def _missing(layer, cols):
    up = {c.upper() for c in cols}
    return [f.name() for f in layer.fields() if f.typeName() not in ("description", "query")
            and f.comment() != "query column" and f.name().upper() not in up]


def _st_validate(conn, l, src):
    """Check an ST Geometry source on the target. -> (source, status, reason)."""
    u = QgsDataSourceUri(src)
    owner, table, geom = u.schema().strip('"'), u.table().strip('"'), u.geometryColumn().strip('"')
    cols = _ora_cols(conn, owner, table)
    if not cols:
        return src, FAIL, "table %s.%s not found (or no SELECT privilege)" % (owner, table)
    if not geom:                                       # from PostgreSQL: the ST_GEOMETRY column of the table
        sts = [c for c, t in cols.items() if str(t).upper() == "ST_GEOMETRY"]
        if not sts:
            return src, FAIL, "no ST_GEOMETRY column in %s.%s" % (owner, table)
        geom = "SHAPE" if "SHAPE" in sts else sts[0]
        u.setDataSource(owner, table, geom, u.sql(), u.keyColumn())
        src = u.uri(False)
    if str(cols.get(geom, "")).upper() != "ST_GEOMETRY":
        return src, FAIL, "no ST_GEOMETRY column %s in %s.%s" % (geom, owner, table)
    key = u.keyColumn().strip('"')
    if key and key not in cols:
        return src, FAIL, "key column %s missing" % key
    if _PREVIEW[0]:
        return src, OK, ""
    rel = '"%s"."%s"' % (owner, table)
    if u.sql():
        try:
            conn.fetchone("SELECT 1 FROM %s t WHERE (%s) AND 1 = 0" % (rel, u.sql()))
        except Exception as e:
            if not (u.hasParam("stquery") and u.param("stquery")):   # a query layer's filter may use its columns
                return src, FAIL, "filter not valid there: %s" % _first_line(e, 150)
    if u.hasParam("stquery") and u.param("stquery"):
        try:
            conn.fetchone("SELECT 1 FROM (%s) q WHERE 1 = 0" % QF.decode(u.param("stquery")))
        except Exception as e:
            return src, FAIL, "query SQL fails there: %s" % _first_line(e, 150)
        return src, OK, ""
    missing = _missing(l, cols)
    if missing:
        return src, WARN, "columns not in the new table: %s" % ", ".join(missing[:8])
    return src, OK, ""


def _ora_key(conn, owner, table, cols):
    try:
        r = conn.fetchone("SELECT rowid_column FROM sde.table_registry WHERE owner = :o AND table_name = :t",
                          {"o": owner, "t": table})
        if r and r[0]:
            return r[0]
    except Exception:
        pass
    return "OBJECTID" if "OBJECTID" in cols else None


# ------------------------------------------------------------------ PostgreSQL -> ST Geometry
def _pg_to_st(conn, l, to, mapping):
    old = QgsDataSourceUri(l.source())
    u = _target_conn_uri(to)
    filt = SC.filter_to(old.sql(), to_pg=False)
    table = old.table()
    if table.startswith("("):                          # PostgreSQL SQL layer -> plugin query layer
        sql = SC.case_names(SC.unwrap_dbmanager(table[1:-1].strip()), upper=True)
        sql = map_owner_sql(sql, dict({k.upper(): v for k, v in mapping.items()}, **mapping))   # gis -> GIS too
        targets = sorted(set(v for v in mapping.values() if v))
        if len(targets) == 1 and not re.search(r"\bWITH\b", sql, re.I):
            sql = SC.qualify(sql, targets[0])          # tables without owner (PostgreSQL search_path)
        rel = SC.first_relation(sql)
        if rel is None:
            return u.uri(False), FAIL, "the query has no FROM scheme.table - write the scheme in its SQL"
        owner, tbl = (x.strip('"') for x in rel)
        owner, tbl = owner.upper() if owner == owner.lower() else owner, tbl.upper() if tbl == tbl.lower() else tbl
        cols = _ora_cols(conn, owner, tbl)
        geom = next((c for c, t in cols.items() if str(t).upper() == "ST_GEOMETRY"), None)
        if not cols or geom is None:
            return u.uri(False), FAIL, "table %s.%s with an ST_GEOMETRY column not found" % (owner, tbl)
        key = _ora_key(conn, owner, tbl, cols)
        # PostgreSQL's key column (gid, id ...) -> Esri's row id, when the Oracle table has no such column
        pkey = None
        for cand in [old.keyColumn().strip('"'), "gid", "fid", "ogc_fid", "id", "objectid"]:
            if cand and cand.upper() not in cols and re.search(r'(?<![\w$#])"?%s"?(?![\w$#])' % re.escape(cand),
                                                              SC._code_mask(sql), re.I):
                pkey = cand
                break
        sql = SC.pg_to_ora(sql, old.geometryColumn() or "geom", geom, pkey, key)
        u.setDataSource(owner, tbl, geom, filt, "")
        u.setParam("stquery", QF.encode(sql))
    else:
        owner = mapping.get(old.schema().strip('"')) or old.schema().upper()
        u.setDataSource(owner, table.strip('"').upper(), "", filt, "")
    u.setParam("stcalcext", "1")
    _set_fixed(u)
    return _st_validate(conn, l, u.uri(False))


# ------------------------------------------------------------------ ST Geometry / PostgreSQL -> PostgreSQL
def _pgq(n):
    return '"%s"' % n.replace('"', '""')


def _out_pg(name):
    """An Oracle output name as PostgreSQL names it (unquoted upper case -> lower case)."""
    return name.lower() if name == name.upper() else name


def _st_query_to_pg(l, to, mapping, schema, table, cols, geom, pk):
    """A plugin query layer -> (SQL of a PostgreSQL SQL layer, key column, geometry column)."""
    p = l.dataProvider()
    q = getattr(p, "_q", None)
    if q is None:
        raise SC.ConvError("the query layer is not loaded (open it once first)")
    u = QgsDataSourceUri(l.source())
    ora_geom = u.geometryColumn().strip('"') or "SHAPE"
    # q.sql: the SQL Oracle runs (columns of each feature next to a GROUP BY already left out)
    inner = SC.ora_to_pg(map_owner_sql(q.sql, mapping), ora_geom, geom)
    if q.mode == "result":
        g = _out_pg(q.geom)
        if q.key:
            return "SELECT * FROM (%s) s" % inner, _out_pg(q.key), g
        return "SELECT row_number() OVER () AS qgis_id, s.* FROM (%s) s" % inner, "qgis_id", g
    if not pk:
        raise SC.ConvError("%s.%s has no primary key" % (schema, table))
    up = {c.upper(): c for c in cols}
    okey = p._key
    sel = ["t.%s" % _pgq(pk)]
    if okey and okey.upper() in up and up[okey.upper()] != pk:
        sel.append("t.%s" % _pgq(up[okey.upper()]))
    for c in q.plain:
        if c.upper() not in up:
            raise SC.ConvError("column %s not in %s.%s" % (c, schema, table))
        if up[c.upper()] != pk:
            sel.append("t.%s" % _pgq(up[c.upper()]))
    for i, n in zip(q.qpos, q.qnames):
        sel.append("q.%s AS %s" % (_pgq(_out_pg(q.names[i])), _pgq(_out_pg(n))))
    sel.append("t.%s" % _pgq(geom))
    if q.join:
        on = " AND ".join("t.%s = q.%s" % (_pgq(up.get(c.upper(), c.lower())), _pgq(_out_pg(q.names[i])))
                          for c, i in zip(q.join, q._jpos))
        where = SC.ora_to_pg(q.where, ora_geom, geom) if q.where else ""
    else:
        if okey.upper() not in up:
            raise SC.ConvError("key column %s not in %s.%s" % (okey, schema, table))
        on = "t.%s = q.%s" % (_pgq(up[okey.upper()]), _pgq(_out_pg(q.names[q._jpos[0]])))
        where = ""
    sql = "SELECT %s FROM %s.%s t JOIN (%s) q ON %s%s" % (
        ", ".join(sel), _pgq(schema), _pgq(table), inner, on, (" WHERE %s" % where) if where else "")
    return sql, pk, geom


def _to_pg(l, to, mapping, from_pg):
    old = QgsDataSourceUri(l.source())
    u = pg_conn_uri(to)
    schema = mapping.get(old.schema().strip('"')) or old.schema().strip('"')
    table = old.table()
    is_sql = table.startswith("(")
    if not from_pg:
        schema = schema.lower() if schema == schema.upper() else schema
        table = table.strip('"').lower()
    elif not is_sql:
        table = table.strip('"')
    srcq = not from_pg and old.hasParam("stquery") and old.param("stquery")
    filt = SC.filter_to(old.sql(), to_pg=True) if not from_pg else old.sql()
    if from_pg and is_sql:                           # PostgreSQL SQL layer -> same SQL, other owner
        sql = map_owner_sql(table[1:-1].strip(), mapping)
        u.setDataSource("", "(%s)" % sql, old.geometryColumn(), filt, old.keyColumn())
        test = "SELECT * FROM (%s) s LIMIT 0" % sql
    else:
        cols, geom, pk = _pg_table_info(to, schema, table)
        if not cols or geom is None:
            u.setDataSource(schema, table, "", filt, "")      # the name it looked for, to edit
            return u.uri(False), FAIL, ("table %s.%s not found (or no SELECT privilege)" if not cols
                                        else "no geometry column in %s.%s") % (schema, table)
        if srcq:
            sql, key, g = _st_query_to_pg(l, to, mapping, schema, table, cols, geom, pk)
            u.setDataSource("", "(%s)" % sql, g, filt, key)
            test = "SELECT * FROM (%s) s LIMIT 0" % sql
        else:
            key = old.keyColumn() if from_pg else (pk or "")
            u.setDataSource(schema, table, geom, filt, key)
            test = "SELECT 1 FROM %s.%s LIMIT 0" % (_pgq(schema), _pgq(table))
            if filt:
                test = "SELECT 1 FROM %s.%s WHERE (%s) LIMIT 0" % (_pgq(schema), _pgq(table), filt)
    if from_pg:
        u.setWkbType(old.wkbType())
        if old.srid():
            u.setSrid(old.srid())
    src = u.uri(False)
    if _PREVIEW[0]:
        return src, OK, ""
    try:
        pg_exec(to, test)
    except Exception as e:
        return src, FAIL, ("query fails there: " if (is_sql or srcq) else "not valid there: ") + _first_line(e, 150)
    if filt and (is_sql or srcq):
        try:
            pg_exec(to, "SELECT 1 FROM (%s) s WHERE (%s) LIMIT 0" % (QgsDataSourceUri(src).table()[1:-1], filt))
        except Exception as e:
            return src, FAIL, "filter not valid there: %s" % _first_line(e, 150)
    if not (is_sql or srcq):
        missing = _missing(l, cols)
        if missing:
            return src, WARN, "columns not in the new table: %s" % ", ".join(missing[:8])
    return src, OK, ""


# ------------------------------------------------------------------ manual edits of the results
def split_table(text):
    """'OWNER.TABLE' (quotes allowed) -> (owner, table), or None."""
    m = re.match(r'\s*(?:"([^"]+)"|([^".\s]+))\s*\.\s*(?:"([^"]+)"|([^".\s]+))\s*$', text or "")
    if not m:
        return None
    return (m.group(1) or m.group(2)), (m.group(3) or m.group(4))


def edit_values(layer, src):
    """What the edit window shows for a layer: {table, sql (query layers), filter} of its new source - or of
    its current one when the check could not build one."""
    u = QgsDataSourceUri(src or layer.source())
    t = u.table()
    if t.startswith("("):
        return {"table": "", "sql": SC.unwrap_dbmanager(t[1:-1].strip()), "filter": u.sql(), "query": True}
    if u.hasParam("stquery") and u.param("stquery"):
        return {"table": "%s.%s" % (u.schema(), u.table()), "sql": QF.decode(u.param("stquery")), "filter": u.sql(),
                "query": True}
    return {"table": "%s.%s" % (u.schema(), t) if u.schema() else t, "sql": "", "filter": u.sql(), "query": False}


def _with_edit(l, to, src, ov, conn):
    """The layer's new source with the user's edits (table, query SQL, filter), checked again on the target."""
    pg = is_pg(to)
    if src:
        u = QgsDataSourceUri(src)
    elif pg:
        u = pg_conn_uri(to)
    else:
        u = _target_conn_uri(to)
        u.setParam("stcalcext", "1")
        _set_fixed(u)
    sql, table, filt = (ov.get("sql") or "").strip(), (ov.get("table") or "").strip(), ov.get("filter")
    if filt is not None:
        u.setSql(filt.strip())
    if table and split_table(table) is None:
        return u.uri(False), FAIL, "write the table as SCHEME.TABLE"
    if pg:
        if sql:
            geom, key = u.geometryColumn(), u.keyColumn()
            if not geom or not key:
                rel = SC.first_relation(sql)
                if rel is None:
                    return u.uri(False), FAIL, "the query has no FROM scheme.table"
                cols, g, pk = _pg_table_info(to, rel[0].strip('"'), rel[1].strip('"'))
                geom, key = geom or g or "", key or pk or ""
            u.setDataSource("", "(%s)" % sql, geom, u.sql(), key)
        elif table:
            sch, tb = split_table(table)
            u.setDataSource(sch, tb, u.geometryColumn(), u.sql(), u.keyColumn())
            cols, geom, pk = _pg_table_info(to, sch, tb)
            if not cols:
                return u.uri(False), FAIL, "table %s.%s not found (or no SELECT privilege)" % (sch, tb)
            if geom is None:
                return u.uri(False), FAIL, "no geometry column in %s.%s" % (sch, tb)
            u.setDataSource(sch, tb, geom, u.sql(), pk or "")
        return _pg_validate(l, to, u)
    if table:
        own, tb = split_table(table)
        u.setDataSource(own, tb, "", u.sql(), "")         # geometry column found again on the new table
    if sql:
        u.removeParam("stquery")
        u.setParam("stquery", QF.encode(sql))
        if not u.table():
            rel = SC.first_relation(sql)
            if rel is None:
                return u.uri(False), FAIL, "the query has no FROM scheme.table"
            own, tb = (x.strip('"') for x in rel)
            u.setDataSource(own.upper() if own == own.lower() else own, tb.upper() if tb == tb.lower() else tb,
                            "", u.sql(), "")
    return _st_validate(conn, l, u.uri(False))


def _pg_validate(l, to, u):
    """A PostgreSQL source run on the target (no rows read)."""
    src = u.uri(False)
    if _PREVIEW[0]:
        return src, OK, ""
    is_sql = u.table().startswith("(")
    if is_sql:
        body = u.table()[1:-1]
        test = "SELECT * FROM (%s) s LIMIT 0" % body
    else:
        test = "SELECT 1 FROM %s.%s LIMIT 0" % (_pgq(u.schema()), _pgq(u.table()))
    try:
        pg_exec(to, test)
    except Exception as e:
        return src, FAIL, ("query fails there: " if is_sql else "not valid there: ") + _first_line(e, 150)
    if u.sql():
        try:
            pg_exec(to, "SELECT 1 FROM %s WHERE (%s) LIMIT 0"
                    % ("(%s) s" % body if is_sql else "%s.%s" % (_pgq(u.schema()), _pgq(u.table())), u.sql()))
        except Exception as e:
            return src, FAIL, "filter not valid there: %s" % _first_line(e, 150)
    if not is_sql:
        cols = _pg_table_info(to, u.schema(), u.table())[0]
        missing = _missing(l, cols)
        if missing:
            return src, WARN, "columns not in the new table: %s" % ", ".join(missing[:8])
    return src, OK, ""


# ------------------------------------------------------------------ domain codes <-> descriptions
DESC_PARAM = "stdescvals"          # fields of an ST Geometry layer whose values are descriptions (no value maps)


def domain_fields(layers):
    """{FIELD: [layer names]} of the domain / subtype fields the plugin already knows (loaded ST Geometry layers)."""
    out = {}
    for l in layers:
        info = getattr(getattr(l, "dataProvider", lambda: None)(), "_dom_info", None) or []
        flds = l.fields()
        for d in info:
            try:
                n = flds.at(d.src).name().upper() if d.src < flds.count() else None
            except Exception:
                n = None
            if n:
                out.setdefault(n, [])
                if l.name() not in out[n]:
                    out[n].append(l.name())
    return out


def _layer_model(l, src, to_conn, tconn, ctx):
    """The domain model for a layer: from its own geodatabase (ST Geometry layer) or the target's."""
    from . import domains as DOM, domconv as DC
    if _provider(l) == PROVIDER_KEY:
        u = QgsDataSourceUri(l.source())
        ck = conn_of(l.source())
        conn = ctx["conns"].get(ck)
        if conn is None:
            conn = B.get_backend(u).acquire()
            ctx["conns"][ck] = conn
            ctx["close"].append(conn)
    elif not is_pg(to_conn) and tconn is not None:
        u, ck, conn = QgsDataSourceUri(src), tuple(to_conn), tconn
    else:
        return None
    owner, table = u.schema().strip('"'), u.table().strip('"')
    if not table or table.startswith("("):
        return None
    key = (ck, owner.upper(), table.upper())
    if key not in ctx["models"]:
        raw = DOM.read_model(conn, owner, table)
        ctx["models"][key] = DC.Model(raw) if raw else None
    return ctx["models"][key]


def _edited_parts(ov):
    """Parts of a layer typed by the user (final - not translated again): table, sql, filter."""
    ov = ov or {}
    return {k for k in ("table", "sql") if (ov.get(k) or "").strip()} | ({"filter"} if ov.get("filter") is not None else set())


def _domain_step(l, src, st, why, to_conn, tconn, domains, edited, ctx):
    """Codes <-> descriptions for one checked layer: its filter / query SQL in the new source (checked again
    on the target), and a preview of its style. Keeps the plan in domains['plans']. edited: the parts typed by
    the user (their values are final)."""
    from . import domconv as DC
    if not src:
        return src, st, why
    # a FAIL may be the filter / query SQL still holding the old values (codes in a WHERE run on a table of
    # descriptions): translate it anyway, then check it again - the new result replaces the failure
    failed = st == FAIL
    ticked = bool(domains.get("fields"))
    if not ticked and _provider(l) == PROVIDER_KEY:
        return src, st, why                            # nothing to change; its fields are listed already
    try:
        model = _layer_model(l, src, to_conn, tconn, ctx)
    except Exception as e:
        if not ticked or failed:                       # only listing fields: a plain move is not affected
            return src, st, why
        return src, (WARN if st == OK else st), _join(why, "domains not read: %s" % _first_line(e, 120))
    if model is None:
        return src, st, why
    for f in model.fields:
        domains["found"].setdefault(f, [])
        if l.name() not in domains["found"][f]:
            domains["found"][f].append(l.name())
        if f == model.sub:
            domains["subtype"].add(f)
    lf = [f.name() for f in l.fields()]
    # every ticked field of the table: a query layer's SQL uses table columns the layer does not show
    conv = DC.Converter(model, domains.get("fields", ()), domains.get("dir", DC.C2D), lf)
    if not conv.fields:
        return src, st, why
    n, warns = 0, []
    u = QgsDataSourceUri(src)
    sql_changed = False
    # values typed by the user are final: only the other parts are translated
    if u.sql() and "filter" not in edited:
        new, k, w = conv.text(u.sql(), sql=True)
        n, warns, sql_changed = n + k, warns + w, sql_changed or bool(k)
        if k:
            u.setSql(new)
    if u.hasParam("stquery") and u.param("stquery") and "sql" not in edited:
        new, k, w = conv.text(QF.decode(u.param("stquery")), sql=True)
        n, warns = n + k, warns + w
        if k:
            u.removeParam("stquery")
            u.setParam("stquery", QF.encode(new))
            sql_changed = True
    if u.table().startswith("(") and "sql" not in edited:
        new, k, w = conv.text(u.table()[1:-1], sql=True)
        n, warns = n + k, warns + w
        if k:
            u.setDataSource(u.schema(), "(%s)" % new, u.geometryColumn(), u.sql(), u.keyColumn())
            sql_changed = True
    if provider_of(src) == PROVIDER_KEY:              # value maps only where the field keeps codes
        cur = set(x for x in (u.param(DESC_PARAM).split(",") if u.hasParam(DESC_PARAM) else []) if x)
        cur = (cur | conv.fields) if conv.dir == DC.C2D else (cur - conv.fields)
        u.removeParam(DESC_PARAM)
        if cur:
            u.setParam(DESC_PARAM, ",".join(sorted(cur)))
    new_src = u.uri(False)
    if failed and not sql_changed:                     # the failure is not about domain values
        return src, st, why
    if new_src != src and sql_changed:
        new_src, st2, why2 = (_pg_validate(l, to_conn, QgsDataSourceUri(new_src)) if is_pg(to_conn)
                              else _st_validate(tconn, l, new_src))
        if st2 == FAIL:
            return new_src, FAIL, "after domain values: " + why2
        if failed:                                     # the translated filter / SQL works there
            st, why = st2, why2
    try:
        k, w, rules = DC.preview(l, conv)
        n, warns = n + k, warns + w
        if rules:
            warns.append("categorized style becomes rule-based (codes mean different things per subtype)")
    except Exception as e:
        warns.append("style not read: %s" % _first_line(e, 100))
    domains["plans"][l.id()] = conv
    note = "domains: %d value(s) changed" % n
    if warns:
        note += " - check: " + "; ".join(DC.dedupe(warns))
        if st == OK:
            st = WARN
    return new_src, st, _join(why, note)


def _join(a, b):
    return "%s; %s" % (a, b) if a else b


# ------------------------------------------------------------------ check / apply / undo
def check(layers, to_conn, mapping, from_conn=None, edits=None, domains=None):
    """-> [(layer, new source, status, reason)] - nothing is changed. edits: {layer id: {table, sql, filter}}
    typed in the results (they replace what was found or translated). domains: {"dir": "c2d" | "d2c",
    "fields": [FIELD, ...]} - filled with "plans" (for apply), "found" {FIELD: [layer names]} and "subtype"."""
    edits = edits or {}
    if domains is not None:
        domains["plans"], domains["found"], domains["subtype"] = {}, {}, set()
    ctx = {"conns": {}, "close": [], "models": _CAT.setdefault("models", {}) if _PREVIEW[0] else {}}
    try:
        return _check(layers, to_conn, mapping, from_conn, edits, domains, ctx)
    finally:
        for c in ctx["close"]:
            try:
                c.close()
            except Exception:
                pass


def _check(layers, to_conn, mapping, from_conn, edits, domains, ctx):
    to_conn = tuple(to_conn)
    if from_conn is None and layers:
        from_conn = conn_of(layers[0].source(), _provider(layers[0]))
    full = _full_mapping(layers, mapping, from_conn, to_conn)
    out = []
    if is_pg(to_conn):
        for l in layers:
            try:
                src, st, why = _to_pg(l, to_conn, full, _provider(l) == PG_KEY)
            except Exception as e:
                src, st, why = "", FAIL, _first_line(e)
            if l.id() in edits:
                try:
                    src, st, why = _with_edit(l, to_conn, src, edits[l.id()], None)
                except Exception as e:
                    st, why = FAIL, _first_line(e)
            if domains is not None:
                src, st, why = _domain_step(l, src, st, why, to_conn, None, domains, _edited_parts(edits.get(l.id())), ctx)
            out.append((l, src, st, why))
        return out
    be = B.get_backend(_target_conn_uri(to_conn))
    conn = be.acquire()
    try:
        for l in layers:
            src = ""
            try:
                if _provider(l) == PG_KEY:
                    src, st, why = _pg_to_st(conn, l, to_conn, full)
                else:
                    src = new_source(l, to_conn, full)
                    src, st, why = _st_validate(conn, l, src)
            except Exception as e:
                st, why = FAIL, _first_line(e)
            if l.id() in edits:
                try:
                    src, st, why = _with_edit(l, to_conn, src, edits[l.id()], conn)
                except Exception as e:
                    st, why = FAIL, _first_line(e)
            if domains is not None:
                src, st, why = _domain_step(l, src, st, why, to_conn, conn, domains, _edited_parts(edits.get(l.id())), ctx)
            out.append((l, src, st, why))
    finally:
        conn.close()
    return out


def provider_of(src):
    """Provider of a new source: ST Geometry sources name their connection (stcfg / stconn)."""
    u = QgsDataSourceUri(src)
    return PROVIDER_KEY if (u.hasParam("stcfg") or u.hasParam("stconn")) else PG_KEY


def _field_conf(l):
    """Aliases and form widgets by upper-case field name (kept when only the case of the name changes)."""
    out = {}
    for i, f in enumerate(l.fields()):
        try:
            out[f.name().upper()] = (f.alias(), l.editorWidgetSetup(i))
        except Exception:
            pass
    return out


def _restore_conf(l, conf):
    for i, f in enumerate(l.fields()):
        c = conf.get(f.name().upper())
        if c is None:
            continue
        alias, ws = c
        try:
            if alias and not f.alias():
                l.setFieldAlias(i, alias)
            if ws is not None and ws.type() and l.editorWidgetSetup(i).type() in ("", "TextEdit") and ws.type() != "TextEdit":
                l.setEditorWidgetSetup(i, ws)
        except Exception:
            pass


def _style(l):
    """Renderer and labels (QGIS resets the renderer when the old source could not be opened)."""
    try:
        r = l.renderer().clone() if l.renderer() is not None else None
    except Exception:
        r = None
    try:
        lab = l.labeling().clone() if l.labeling() is not None else None
    except Exception:
        lab = None
    return r, lab, l.labelsEnabled()


def _fits(renderer, layer):
    """The renderer's symbols are for the layer's geometry type (fill / line / marker)."""
    from qgis.core import QgsRenderContext, QgsSymbol
    try:
        syms = renderer.symbols(QgsRenderContext())
    except Exception:
        return False
    if not syms:
        return True
    want = {0: "Marker", 1: "Line", 2: "Fill"}.get(int(getattr(layer.geometryType(), "value", layer.geometryType())))
    T = getattr(QgsSymbol, "SymbolType", None)
    names = {}
    for n in ("Marker", "Line", "Fill"):
        v = getattr(T, n, None) if T is not None else None
        if v is None:
            v = getattr(QgsSymbol, n, None)
        names[n] = v
    return want is not None and all(sy.type() == names[want] for sy in syms)


def _restore_style(l, st):
    r, lab, on = st
    if r is not None and _fits(r, l):
        l.setRenderer(r)
    if lab is not None and l.labeling() is None:
        l.setLabeling(lab)
        l.setLabelsEnabled(on)


def _set(l, src, provider):
    l.setDataSource(src, l.name(), provider, QgsDataProvider.ProviderOptions())


def apply(results, domains=None):
    """Switch the layers that passed the check. -> (undo list [(layer id, old source, old provider, old style
    or None)], results). domains: the dict check() filled - the layers' styles get the new domain values."""
    from . import domconv as DC
    plans = (domains or {}).get("plans") or {}
    undo, done = [], []
    for l, src, status, reason in results:
        if status == FAIL:
            done.append((l, src, status, reason))
            continue
        old, oldp = l.source(), _provider(l)
        newp = provider_of(src)
        conf, st = _field_conf(l), _style(l)
        plan = plans.get(l.id())
        old_xml = DC.style_text(l) if plan is not None else None
        _set(l, src, newp)
        if l.isValid():
            undo.append((l.id(), old, oldp, old_xml))
            _restore_conf(l, conf)
            _restore_style(l, st)
            if plan is not None:
                try:
                    DC.apply_style(l, plan)
                except Exception as e:
                    reason = _join(reason, "style values not changed: %s" % _first_line(e, 100))
            _after(l)
            done.append((l, src, status, reason or "changed"))
        else:
            err = "invalid layer"
            if newp == PROVIDER_KEY:
                from .provider import LAST_ERRORS
                u = QgsDataSourceUri(src)
                err = LAST_ERRORS.get("%s.%s" % (u.schema().strip('"'), u.table().strip('"')), err)
            else:
                try:
                    err = l.error().summary() or err
                except Exception:
                    pass
            _set(l, old, oldp)
            _restore_style(l, st)
            done.append((l, src, FAIL, _first_line(err)))
    return undo, done


def revert(undo):
    n = 0
    for item in undo:
        lid, old = item[0], item[1]
        prov = item[2] if len(item) > 2 else PROVIDER_KEY
        l = QgsProject.instance().mapLayer(lid)
        if l is not None:
            conf, st = _field_conf(l), _style(l)
            _set(l, old, prov)
            _restore_conf(l, conf)
            if l.isValid():
                _restore_style(l, st)
            elif st[0] is not None:                       # old source not reachable: its style as it was
                l.setRenderer(st[0])
            if len(item) > 3 and item[3]:                 # domain values were changed: the style before
                try:
                    from . import domconv as DC
                    DC.restore_style_text(l, item[3])
                except Exception:
                    pass
            _after(l)
            n += 1
    return n


def _after(layer):
    if _provider(layer) == PROVIDER_KEY:
        try:
            from .valuemaps import apply_value_maps
            apply_value_maps(layer)
        except Exception:
            pass
    layer.triggerRepaint()
