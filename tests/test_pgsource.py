"""Change source between PostgreSQL (PostGIS) and ST Geometry: a.bldg <-> GIS.BLDG, filters and query layers
translated, style kept, Undo; PostgreSQL is faked (no server needed)."""
import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
src = open(os.path.join(HERE, "test_integration.py"), encoding="utf-8").read()
src = src.replace("app = QgsApplication([], False)", "app = QgsApplication([], True)")
exec(src.split("# ------------------------------------------------------------------ tests")[0])
from qgis.core import QgsProject, QgsDataSourceUri, QgsSingleSymbolRenderer, QgsSymbol
from qgis.PyQt.QtGui import QColor
from src import changesource as CS, queryfields as QF, sqlconv as SC

res = []


def check(n, c, i=""):
    res.append(bool(c))
    print("%-72s %s %s" % (n, "PASS" if c else "FAIL", i))


P.register_provider()
B.set_parallel_degree(1)
B.config_connection_names = lambda: ["DEV", "PROD"]
B.oracle_connection_names = lambda: []

# ---- fake PostgreSQL: saved connection PGPROD, service gis_svc, table a.bldg / a.roads
PG_URI = "dbname='prod' host=pghost port=5432 user='u'"
CS.pg_connection_names = lambda: ["PGPROD"]
CS.pg_service_names = lambda: ["gis_svc"]
_uri = CS.pg_conn_uri
CS.pg_conn_uri = lambda c: QgsDataSourceUri(PG_URI) if tuple(c) == ("pg", "PGPROD") else _uri(c)
PG_SQL = []
PG_COLS = [("gid", "int4"), ("objectid", "int4"), ("name", "varchar"), ("height", "numeric"), ("created", "date"),
           ("geom", "geometry")]


def pg_exec(conn, sql):
    PG_SQL.append(sql)
    known = ("'a'" in sql and ("'bldg'" in sql or "'roads'" in sql)) or '"a"."bldg"' in sql
    if "information_schema.columns" in sql:
        return PG_COLS if known else []
    if "geometry_columns" in sql:
        return [("geom",)] if known else []
    if "pg_index" in sql:
        return [("gid",)] if known else []
    if '"NAME"' in sql or '"HEIGHT"' in sql or "sde." in sql:
        raise RuntimeError('ERROR: column "NAME" does not exist')
    return []


CS.pg_exec = pg_exec

lp = QgsVectorLayer(PG_URI + " key='gid' srid=2039 type=Polygon table=\"a\".\"bldg\" (geom) sql=\"height\" > 10",
                    "pg buildings", "postgres")
lps = QgsVectorLayer(PG_URI + " key='gid' table=\"(select b.gid, b.name, b.geom from a.bldg b "
                     "where st_intersects(b.geom, b.geom) and b.name <> 'a.x')\" (geom)", "pg query", "postgres")
for l in (lp, lps):
    QgsProject.instance().addMapLayer(l)
lp.setRenderer(QgsSingleSymbolRenderer(QgsSymbol.defaultSymbol(QgsWkbTypes.geometryType(QgsWkbTypes.parseType("Polygon")))))
lp.renderer().symbol().setColor(QColor("#654321"))

# ---- translator
o = ('SELECT t.NAME, SUM(t.SHAPE.len) AS L, NVL(t."ROAD_NO", 0) R FROM "GIS"."ROADS" t, GIS.SITES s '
     "WHERE sde.st_intersects(t.SHAPE, s.SHAPE) = 1 AND sde.st_touches(t.SHAPE, s.SHAPE) = 0 AND t.NAME <> 'SHAPE.len \"X\"' "
     "GROUP BY t.NAME")
p = SC.ora_to_pg(o, "SHAPE", "geom")
check("Oracle -> PostgreSQL: SHAPE.len -> ST_Length(geom), = 1 / = 0 predicates, NVL, quoted names lower; strings kept",
      'SUM(ST_Length(t.geom))' in p and "ST_Intersects(t.geom, s.geom) AND NOT ST_Touches" in p and "COALESCE(t.\"road_no\"" in p
      and '"gis"."roads"' in p and "'SHAPE.len \"X\"'" in p, p)
check("... and back to Oracle gives the same SQL (NVL now COALESCE, also valid in Oracle)",
      SC.pg_to_ora(p, "geom", "SHAPE") == o.replace("NVL(", "COALESCE(").replace("= 0", "= 1").replace(
          "AND sde.st_touches", "AND NOT sde.st_touches"), SC.pg_to_ora(p, "geom", "SHAPE"))
e = SC.pg_to_ora("select extract(year from created) y, trim(both ' ' from name) n from roads r join sites s on true "
                 "where active = true and gid in (select gid from roads2)", "geom", "SHAPE", owner="GIS")
check("PG -> Oracle: owner added to tables only (not EXTRACT / TRIM ... FROM), ON true -> 1 = 1, = true -> = 1",
      e == "select extract(year from created) y, trim(both ' ' from name) n from GIS.roads r join GIS.sites s on 1 = 1 "
           "where active = 1 and gid in (select gid from GIS.roads2)", e)
bad = []
for sql, f in (("SELECT ROWNUM FROM x", SC.ora_to_pg), ("SELECT DECODE(a, 1, 2) FROM x", SC.ora_to_pg),
               ("select x::int from y", SC.pg_to_ora), ("select 1 from y where a ilike 'b'", SC.pg_to_ora)):
    try:
        f(sql)
    except SC.ConvError as e:
        bad.append(str(e))
check("Oracle-only / PostgreSQL-only SQL -> a clear reason", len(bad) == 4 and "ROWNUM" in bad[0] and "::" in bad[2], str(bad))

# ---- From / To
g = CS.connections_in_project()
check("PostgreSQL layers grouped by their saved connection", len(g.get(("pg", "PGPROD"), [])) == 2, str(list(g)))
check("owner names follow the target's case by default (a -> A, GIS -> gis), same kind unchanged",
      CS.default_owner("a", ("pg", "PGPROD"), ("cfg", "DEV")) == "A"
      and CS.default_owner("GIS", ("cfg", "DEV"), ("pgsvc", "gis_svc")) == "gis"
      and CS.default_owner("GIS", ("cfg", "DEV"), ("cfg", "PROD")) == "GIS")

check("owners: also the one written after FROM in a SQL layer", CS.owners([lps]) == ["a"], str(CS.owners([lps])))
# ---- PostgreSQL -> ST Geometry
r = CS.check([lp, lps], ("cfg", "DEV"), {"a": "GIS"}, ("pg", "PGPROD"))
by = {x[0].id(): x for x in r}
u = QgsDataSourceUri(by[lp.id()][1])
check("PG -> ST: a.bldg -> GIS.BLDG (SHAPE from Esri's catalog), filter in Oracle case, OK",
      by[lp.id()][2] == CS.OK and u.param("stcfg") == "DEV" and (u.schema(), u.table(), u.geometryColumn()) == ("GIS", "BLDG", "SHAPE")
      and u.sql() == '"HEIGHT" > 10', "%s %s" % (by[lp.id()][2:], by[lp.id()][1][-120:]))
uq = QgsDataSourceUri(by[lps.id()][1])
qs = QF.decode(uq.param("stquery")) if uq.hasParam("stquery") else ""
check("PG SQL layer -> plugin query layer: owner, gid -> OBJECTID, geom -> SHAPE, st_intersects -> sde. ... = 1",
      by[lps.id()][2] == CS.OK and qs.startswith("select b.OBJECTID, b.name, b.SHAPE from GIS.bldg b")
      and "sde.st_intersects(b.SHAPE, b.SHAPE) = 1" in qs and "'a.x'" in qs and uq.table() == "BLDG",
      "%s | %s" % (by[lps.id()][2:], qs))
check("PG -> ST: versioned view and domain / subtype descriptions on (like Add), for plain and query layers",
      all(QgsDataSourceUri(x[1]).param("stevw") == "1" and QgsDataSourceUri(x[1]).param("stdomains") == "1" for x in r))


class _PgSql(object):
    def __init__(self, sql):
        self._s = PG_URI + " key='_uid_' table=\"(%s)\" (geom)" % sql.replace('"', '\\"')

    def source(self):
        return self._s

    def providerType(self):
        return "postgres"

    def id(self):
        return "pgstub-%d" % id(self)

    def fields(self):
        return []


dbm = ('SELECT row_number() over () AS _uid_,* FROM (select r.gid, r.name, r.geom, '
       'sum(st_length(r.geom)) over (partition by r.name) as l from a.bldg as r where r.name is not null '
       'and r.active = true) AS _subq_1_\n')
rd = CS.check([_PgSql(dbm)], ("cfg", "DEV"), {"a": "GIS"}, ("pg", "PGPROD"))[0]
qd = QF.decode(QgsDataSourceUri(rd[1]).param("stquery")) if rd[1] else ""
check("DB Manager SQL layer (row_number _uid_ wrapper, AS alias, = true, ST_Length) -> Oracle query layer",
      rd[2] == CS.OK and qd == "select r.OBJECTID, r.name, r.SHAPE, sum(r.SHAPE.len) over (partition by r.name) as l "
      "from GIS.bldg r where r.name is not null and r.active = 1", "%s | %s" % (rd[2:], qd))
rj = CS.check([_PgSql('select r.*, x.l from bldg r join (select name, sum(st_length(geom)) l from bldg group by name) '
                      'as x on r.name = x.name')], ("cfg", "DEV"), {"": "GIS"}, ("pg", "PGPROD"))[0]
qj = QF.decode(QgsDataSourceUri(rj[1]).param("stquery")) if rj[1] else ""
check("total length per name as a join (tables without owner, AS x, st_length(geom)) -> Oracle query layer",
      rj[2] == CS.OK and qj == "select r.*, x.l from GIS.bldg r join (select name, sum(sde.st_length(SHAPE)) l "
      "from GIS.bldg group by name) x on r.name = x.name", "%s | %s" % (rj[2:], qj))
undo, done = CS.apply([x for x in r if x[0] is lp])
check("PG -> ST change: same layer (id, name), ST Geometry, valid; style and filter kept",
      lp.providerType() == "stgeometry" and lp.isValid() and lp.name() == "pg buildings"
      and lp.renderer().symbol().color().name() == "#654321" and lp.subsetString() == '"HEIGHT" > 10',
      "%s %s %s %s %s" % (lp.providerType(), lp.isValid(), lp.renderer().symbol().color().name(), lp.subsetString(),
                          [(x[2], x[3]) for x in done]))
n = CS.revert(undo)
check("undo: back on PostgreSQL with the old source", n == 1 and lp.providerType() == "postgres"
      and QgsDataSourceUri(lp.source()).table() == "bldg" and QgsDataSourceUri(lp.source()).sql() == '"height" > 10',
      lp.source()[-80:])

# ---- ST Geometry -> PostgreSQL
QSQL = 'SELECT t.OBJECTID, t.NAME FROM "GIS"."BLDG" t WHERE t.NAME <> \'GIS.x\''
l1 = QgsVectorLayer("stcfg='DEV' table=\"GIS\".\"BLDG\" (SHAPE) sql=\"HEIGHT\" > 10", "buildings", "stgeometry")
lq = QgsVectorLayer("stcfg='DEV' table=\"GIS\".\"BLDG\" (SHAPE) stquery='%s'" % QF.encode(QSQL), "names", "stgeometry")
for l in (l1, lq):
    QgsProject.instance().addMapLayer(l)
rf = CS.check([l1], ("cfg", "DEV"), {"GIS": "GIS"}, ("cfg", "DEV"))
check("same connection: a layer without the fixed options gets them (repair of layers moved by 1.8)",
      CS.needs_fixed(l1) and rf[0][2] == CS.OK and QgsDataSourceUri(rf[0][1]).param("stdomains") == "1"
      and QgsDataSourceUri(rf[0][1]).param("stevw") == "1", str(rf[0][2:]))
r = CS.check([l1, lq], ("pg", "PGPROD"), {"GIS": "a"}, ("cfg", "DEV"))
by = {x[0].id(): x for x in r}
u = QgsDataSourceUri(by[l1.id()][1])
check("ST -> PG: GIS.BLDG -> a.bldg on PGPROD, geometry geom, key gid (primary key), filter in lower case, OK",
      by[l1.id()][2] == CS.OK and CS.provider_of(by[l1.id()][1]) == "postgres" and u.host() == "pghost"
      and (u.schema(), u.table(), u.geometryColumn(), u.keyColumn()) == ("a", "bldg", "geom", "gid")
      and u.sql() == '"height" > 10', "%s %s" % (by[l1.id()][2:], by[l1.id()][1]))
uq = QgsDataSourceUri(by[lq.id()][1])
check("ST query layer -> PG SQL layer: the table's features joined to the SQL (by OBJECTID), literals kept",
      by[lq.id()][2] == CS.OK and uq.keyColumn() == "gid" and uq.geometryColumn() == "geom"
      and uq.table().startswith('(SELECT t."gid", t."objectid", t."name", t."geom" FROM "a"."bldg" t JOIN (')
      and "'GIS.x'" in uq.table() and 'q ON t."objectid" = q."objectid"' in uq.table(), "%s %s" % (by[lq.id()][2:], uq.table()))


class _P(object):
    _key = "OBJECTID"


class _L(object):
    def __init__(self, sql, q):
        self._s, self._p = "stcfg='DEV' table=\"GIS\".\"ROADS\" (SHAPE) stquery='%s'" % QF.encode(sql), _P()
        self._p._q = q

    def source(self):
        return self._s

    def dataProvider(self):
        return self._p

    def providerType(self):
        return "stgeometry"

    def id(self):
        return "stub-%d" % id(self)

    def fields(self):
        return []


q = QF.Query()
q.mode, q.sql = "fast", 'SELECT t.NAME, SUM(t.SHAPE.len) AS L FROM "GIS"."ROADS" t WHERE t.NAME IS NOT NULL GROUP BY t.NAME'
q.names, q.plain, q.join, q._jpos, q.qpos, q.qnames = ["NAME", "L"], ["NAME", "TYPE"], ["NAME"], [0], [1], ["L"]
q.where = '(t.NAME IS NOT NULL) AND t."NAME" IS NOT NULL'
cols = dict(PG_COLS + [("type", "varchar")])
sql, key, geom = CS._st_query_to_pg(_L(q.sql, q), ("pg", "PGPROD"), {"GIS": "a"}, "a", "roads", cols, "geom", "gid")
check("ST GROUP BY query (total per name + TYPE of each road) -> PG: roads joined to the totals by name",
      sql == 'SELECT t."gid", t."objectid", t."name", t."type", q."l" AS "l", t."geom" FROM "a"."roads" t JOIN '
             '(SELECT t.NAME, SUM(ST_Length(t.geom)) AS L FROM "a"."roads" t WHERE t.NAME IS NOT NULL GROUP BY t.NAME) q '
             'ON t."name" = q."name" WHERE (t.NAME IS NOT NULL) AND t."name" IS NOT NULL' and key == "gid", sql)
q2 = QF.Query()
q2.mode, q2.sql = "fast", 'SELECT t.OBJECTID FROM "GIS"."ROADS" t WHERE ROWNUM < 5'
q2.names, q2.plain, q2.join, q2._jpos, q2.qpos, q2.qnames = ["OBJECTID"], [], [], [0], [], []
r2 = CS.check([_L(q2.sql, q2)], ("pg", "PGPROD"), {"GIS": "a"}, ("cfg", "DEV"))
check("Oracle-only query (ROWNUM) -> FAILED with the reason, nothing moved", r2[0][2] == CS.FAIL and "ROWNUM" in r2[0][3], str(r2[0][2:]))
stub2 = _L(q2.sql, q2)
r2e = CS.check([stub2], ("pg", "PGPROD"), {"GIS": "a"}, ("cfg", "DEV"),
               edits={stub2.id(): {"sql": 'SELECT t.gid, t.geom FROM a.bldg t LIMIT 5'}})
u2e = QgsDataSourceUri(r2e[0][1])
check("ROWNUM query fixed by hand (LIMIT) -> PG SQL layer with that SQL, key / geometry from a.bldg, OK",
      r2e[0][2] == CS.OK and u2e.table() == "(SELECT t.gid, t.geom FROM a.bldg t LIMIT 5)"
      and (u2e.keyColumn(), u2e.geometryColumn()) == ("gid", "geom"), "%s %s" % (r2e[0][2:], r2e[0][1][-90:]))
r4 = CS.check([l1], ("pg", "PGPROD"), {"GIS": "nope"}, ("cfg", "DEV"), edits={l1.id(): {"table": "a.bldg"}})
u4 = QgsDataSourceUri(r4[0][1])
check("PG table typed by hand (a.bldg for nope.bldg) -> geometry and primary key read from it, OK",
      r4[0][2] == CS.OK and (u4.schema(), u4.table(), u4.geometryColumn(), u4.keyColumn()) == ("a", "bldg", "geom", "gid"),
      str(r4[0][2:]))
r3 = CS.check([l1], ("pgsvc", "gis_svc"), {"GIS": "nope"}, ("cfg", "DEV"))
check("table missing in PostgreSQL -> FAILED; a service target is written as service=", r3[0][2] == CS.FAIL
      and "not found" in r3[0][3] and QgsDataSourceUri(r3[0][1]).service() == "gis_svc", str(r3[0][1:]))
src0 = l1.source()
undo, done = CS.apply([x for x in r if x[0] is l1])
check("PG not reachable at Change -> the layer is put back as it was (ST Geometry, valid), FAILED shown",
      not undo and l1.providerType() == "stgeometry" and l1.source() == src0 and l1.isValid() and done[0][2] == CS.FAIL,
      str(done[0][2:]))

# ---- the tab
from src import dialog as DL


class Iface(object):
    def mapCanvas(self):
        return None


dlg = DL.AddLayerDialog(Iface())
dlg.tabs.setCurrentIndex(dlg.SOURCE_TAB)
tos = [dlg.cs_to.itemText(i) for i in range(dlg.cs_to.count())]
froms = [dlg.cs_from.itemText(i) for i in range(dlg.cs_from.count())]
check("tab: To lists ST connections, saved PostgreSQL connections and pg_service.conf services; From the PG one",
      "PGPROD   [PostgreSQL]" in tos and "service gis_svc   [PostgreSQL]" in tos and any("DEV" in t for t in tos)
      and any("PGPROD" in t and "(2 layers)" in t for t in froms), "%s %s" % (tos, froms))
L0, TT, TF, RES = dlg.CS_LAYER, dlg.CS_TTAB, dlg.CS_TFILT, dlg.CS_RES


def set_dst(name):
    i = dlg.cs_dst_scheme.findData(name)
    if i < 0:
        dlg.cs_dst_scheme.addItem(name, name)
        i = dlg.cs_dst_scheme.count() - 1
    dlg.cs_dst_scheme.setCurrentIndex(i)


dlg.cs_from.setCurrentIndex(dlg.cs_find(dlg.cs_from, ("cfg", "DEV")))
dlg.cs_to.setCurrentIndex(dlg.cs_find(dlg.cs_to, ("pg", "PGPROD")))
o1 = dlg.cs_dst_scheme.currentData()
dlg.cs_to.setCurrentIndex(dlg.cs_find(dlg.cs_to, ("cfg", "PROD")))
o2 = dlg.cs_dst_scheme.currentData()
check("tab: target scheme follows the target's case (GIS -> gis -> GIS)", o1 == "gis" and o2 == "GIS", "%s %s" % (o1, o2))
dlg.cs_to.setCurrentIndex(dlg.cs_find(dlg.cs_to, ("pg", "PGPROD")))
set_dst("a")
row = next(it for it in dlg._cs_items() if it.text(L0) == "buildings")
check("tab: Oracle -> PostgreSQL translated live (before Check): table a.bldg, filter in PostgreSQL's case",
      row.text(TT) == "a.bldg" and row.text(TF) == '"height" > 10' and row.text(RES) == "",
      "%s | %s | %s" % (row.text(TT), row.text(TF), row.text(RES)))
for it in dlg._cs_items():
    if it.text(L0) != "buildings":
        it.setCheckState(L0, DL.C.qenum(DL.Qt, "CheckState", "Unchecked"))
dlg.cs_check()
row = next(it for it in dlg._cs_items() if it.text(L0) == "buildings")
check("tab: Check ST -> PostgreSQL shows the new table a.bldg and OK; Apply enabled",
      row.text(TT) == "a.bldg" and row.text(RES).startswith("OK") and dlg.btn_cs_apply.isEnabled(),
      "%s %s" % (row.text(TT), row.text(RES)))
dlg.cs_from.setCurrentIndex(dlg.cs_find(dlg.cs_from, ("pg", "PGPROD")))
dlg.cs_to.setCurrentIndex(dlg.cs_find(dlg.cs_to, ("cfg", "DEV")))
q = next(it for it in dlg._cs_items() if it.text(L0) == "pg query")
check("tab: PostgreSQL -> Oracle: a SQL layer's query translated live into the target table column",
      [dlg.cs_src_scheme.itemText(i) for i in range(dlg.cs_src_scheme.count())] == ["a (2 layers)"]
      and dlg.cs_dst_scheme.currentData() == "A" and "from A.bldg" in q.text(TT).replace('"', ""),
      "%s | %s" % (q.text(TT), dlg.cs_dst_scheme.currentData()))
set_dst("GIS")
dlg.cs_check()
dlg.cs_apply()
check("tab: PostgreSQL -> ST Geometry: Check + Apply moves the PG layers (plain + SQL), Undo enabled",
      lp.providerType() == "stgeometry" and lp.isValid() and dlg.btn_cs_undo.isEnabled(), dlg.status.text())
dlg.cs_undo()
check("tab: Undo -> back on PostgreSQL", lp.providerType() == "postgres" and lps.providerType() == "postgres")
print("\n%d/%d passed" % (sum(res), len(res)))
app.exitQgis()
