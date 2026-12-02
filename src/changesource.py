# -*- coding: utf-8 -*-
"""
Change source: move every ST Geometry layer of the project from one connection to another (e.g. dev ->
prod), optionally with other owner (schema) names. Each layer keeps everything but its connection: id,
name, style, labels, filter, query SQL, joins, forms and its place in the Layers panel.

Check first (nothing changes): on the target database the table and its geometry and key columns exist,
the columns the layer has exist, the layer's filter and a query layer's SQL are valid (parsed only, no
rows read). Change switches the layers that passed; Undo puts the previous sources back.
"""

import re

from qgis.core import QgsDataSourceUri, QgsProject, QgsDataProvider, QgsWkbTypes

from . import backend as B
from . import queryfields as QF

PROVIDER_KEY = "stgeometry"
# measured on the old database: recomputed on the new one
_MEASURED = ("stdec", "stext", "strows", "stkeys", "stcrs", "stcurve")
OK, WARN, FAIL = "OK", "WARNING", "FAILED"


def conn_of(source):
    """(kind, name) of a layer source: ('cfg', name) connections.json, ('qgis', name) QGIS Oracle connection,
    ('uri', host/database user) written in the source."""
    u = QgsDataSourceUri(source)
    if u.hasParam("stcfg") and u.param("stcfg"):
        return "cfg", u.param("stcfg")
    if u.hasParam("stconn") and u.param("stconn"):
        return "qgis", u.param("stconn")
    return "uri", "%s/%s %s" % (u.host(), u.database(), u.username())


def label(conn):
    kind, name = conn
    return "%s   [connections.json]" % name if kind == "cfg" else name


def st_layers():
    return [l for l in QgsProject.instance().mapLayers().values()
            if getattr(l, "providerType", lambda: "")() == PROVIDER_KEY]


def connections_in_project():
    """{conn: [layers]} of the ST Geometry layers in the project."""
    out = {}
    for l in st_layers():
        out.setdefault(conn_of(l.source()), []).append(l)
    return out


def owners(layers):
    return sorted({QgsDataSourceUri(l.source()).schema().strip('"') for l in layers} - {""})


def map_owner_sql(sql, mapping):
    """Owner names in a query layer's SQL (OWNER. or "OWNER".) -> their new names; text in quotes kept."""
    pairs = [(a, b) for a, b in mapping.items() if b and a.upper() != b.upper()]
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


def new_source(layer, to_conn, mapping):
    """The layer's source on the other connection (and owner)."""
    u = QgsDataSourceUri(layer.source())
    for p in ("stcfg", "stconn") + _MEASURED:
        u.removeParam(p)
    kind, name = to_conn
    u.setParam("stcfg" if kind == "cfg" else "stconn", name)
    owner = u.schema().strip('"')
    new_owner = mapping.get(owner) or owner
    u.setDataSource(new_owner, u.table().strip('"'), u.geometryColumn(), u.sql(), u.keyColumn())
    u.setWkbType(QgsWkbTypes.Unknown if hasattr(QgsWkbTypes, "Unknown") else 0)
    u.removeParam("stcalcext")
    u.setParam("stcalcext", "1")                  # exact extent of the new table
    if u.hasParam("stquery") and u.param("stquery"):
        sql = map_owner_sql(QF.decode(u.param("stquery")), mapping)
        u.removeParam("stquery")
        u.setParam("stquery", QF.encode(sql))
    return u.uri(False)


def _target_conn_uri(to_conn):
    u = QgsDataSourceUri()
    u.setParam("stcfg" if to_conn[0] == "cfg" else "stconn", to_conn[1])
    return u


def check(layers, to_conn, mapping):
    """-> [(layer, new source, status, reason)] - nothing is changed."""
    be = B.get_backend(_target_conn_uri(to_conn))
    conn = be.acquire()
    out = []
    try:
        for l in layers:
            src = new_source(l, to_conn, mapping)
            u = QgsDataSourceUri(src)
            owner, table, geom = u.schema().strip('"'), u.table().strip('"'), u.geometryColumn().strip('"')
            try:
                cols = {r[0]: r[1] for r in conn.fetchall(
                    "SELECT column_name, data_type FROM all_tab_columns WHERE owner = :o AND table_name = :t",
                    {"o": owner, "t": table})}
                if not cols:
                    out.append((l, src, FAIL, "table %s.%s not found (or no SELECT privilege)" % (owner, table)))
                    continue
                if geom and str(cols.get(geom, "")).upper() != "ST_GEOMETRY":
                    out.append((l, src, FAIL, "no ST_GEOMETRY column %s in %s.%s" % (geom, owner, table)))
                    continue
                key = u.keyColumn().strip('"')
                if key and key not in cols:
                    out.append((l, src, FAIL, "key column %s missing" % key))
                    continue
                rel = '"%s"."%s"' % (owner, table)
                if u.sql():
                    try:
                        conn.fetchone("SELECT 1 FROM %s t WHERE (%s) AND 1 = 0" % (rel, u.sql()))
                    except Exception as e:
                        out.append((l, src, FAIL, "filter not valid there: %s" % str(e).splitlines()[0][:150]))
                        continue
                if u.hasParam("stquery") and u.param("stquery"):
                    try:
                        conn.fetchone("SELECT 1 FROM (%s) q WHERE 1 = 0" % QF.decode(u.param("stquery")))
                    except Exception as e:
                        out.append((l, src, FAIL, "query SQL fails there: %s" % str(e).splitlines()[0][:150]))
                        continue
                    out.append((l, src, OK, ""))
                    continue
                missing = [f.name() for f in l.fields()
                           if f.typeName() not in ("description", "query") and f.name() not in cols]
                if missing:
                    out.append((l, src, WARN, "columns not in the new table: %s" % ", ".join(missing[:8])))
                else:
                    out.append((l, src, OK, ""))
            except Exception as e:
                out.append((l, src, FAIL, str(e).splitlines()[0][:200]))
    finally:
        conn.close()
    return out


def apply(results):
    """Switch the layers that passed the check. -> (undo list [(layer id, old source)], results updated)."""
    undo, done = [], []
    opts = QgsDataProvider.ProviderOptions()
    for l, src, status, reason in results:
        if status == FAIL:
            done.append((l, src, status, reason))
            continue
        old = l.source()
        l.setDataSource(src, l.name(), PROVIDER_KEY, opts)
        if l.isValid():
            undo.append((l.id(), old))
            _after(l)
            done.append((l, src, status, reason or "changed"))
        else:
            from .provider import LAST_ERRORS
            u = QgsDataSourceUri(src)
            err = LAST_ERRORS.get("%s.%s" % (u.schema().strip('"'), u.table().strip('"')), "invalid layer")
            l.setDataSource(old, l.name(), PROVIDER_KEY, opts)
            done.append((l, src, FAIL, err.splitlines()[0][:200]))
    return undo, done


def revert(undo):
    opts = QgsDataProvider.ProviderOptions()
    n = 0
    for lid, old in undo:
        l = QgsProject.instance().mapLayer(lid)
        if l is not None:
            l.setDataSource(old, l.name(), PROVIDER_KEY, opts)
            _after(l)
            n += 1
    return n


def _after(layer):
    try:
        from .valuemaps import apply_value_maps
        apply_value_maps(layer)
    except Exception:
        pass
    layer.triggerRepaint()
