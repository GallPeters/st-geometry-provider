"""Query layer, like a QGIS SQL query layer: the layer has exactly the columns and the records the user's SQL
returns (key, join by name, joins / spatial tests, computed shapes); the SQL runs once; Edit query changes it."""
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
src = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "test_integration.py"), encoding="utf-8").read()
exec(src.split("# ------------------------------------------------------------------ tests")[0])
from qgis.core import QgsFeatureRequest, QgsDataSourceUri, QgsExpression, QgsMapSettings, QgsMapRendererSequentialJob
from qgis.core import QgsRectangle, QgsWkbTypes
from qgis.PyQt.QtCore import QSize
from src import queryfields as QF

res = []


def check(n, c, i=""):
    res.append(bool(c))
    print("%-70s %s %s" % (n, "PASS" if c else "FAIL", i))


# ---- the user's SQL statements and what Oracle would return for them
KEY_SQL = ('SELECT t.OBJECTID, t.NAME,\n       SUM(t.HEIGHT) OVER (PARTITION BY t.NAME) AS TOTAL_H,\n'
           "       t.NAME || '!' AS TAG\nFROM \"GIS\".\"BLDG\" t\nWHERE t.HEIGHT > 10;")
GROUP_SQL = 'SELECT t.NAME, SUM(t.HEIGHT) AS TOTAL_H FROM "GIS"."BLDG" t WHERE t.HEIGHT > 20 GROUP BY t.NAME'
SPATIAL_SQL = ('SELECT b.OBJECTID, s.SITE FROM "GIS"."BLDG_EVW" b, "GIS"."SITES" s\n'
               'WHERE sde.st_intersects(b.SHAPE, s.SHAPE) = 1')
RESULT_SQL = 'SELECT t.OBJECTID, sde.st_buffer(t.SHAPE, 0.001) AS BUF FROM "GIS"."BLDG" t WHERE t.OBJECTID <= 20'
NOKEY_SQL = 'SELECT SUM(t.HEIGHT) AS S FROM "GIS"."BLDG" t'
BONUS = [0.0]


def _key_rows():
    return [dict(OBJECTID=r["oid"], NAME=r["name"], TOTAL_H=r["height"] + BONUS[0], TAG=r["name"] + "!")
            for r in ROWS if r["height"] > 10]


def _buf(r):
    return bytes(QgsGeometry.fromWkb(r["wkb"]).buffer(0.001, 2).asWkb()) if hasattr(QgsGeometry, "fromWkb") else None


def _wkb_buf(r):
    g = QgsGeometry()
    g.fromWkb(r["wkb"])
    return bytes(g.buffer(0.001, 2).asWkb())


KNOWN = {
    QF.clean(KEY_SQL): (["OBJECTID", "NAME", "TOTAL_H", "TAG"], [], _key_rows),
    GROUP_SQL: (["NAME", "TOTAL_H"], [], lambda: [dict(NAME=r["name"], TOTAL_H=r["height"]) for r in ROWS if r["height"] > 20]),
    SPATIAL_SQL: (["OBJECTID", "SITE"], [], lambda: [dict(OBJECTID=r["oid"], SITE="site %d" % (r["oid"] % 3))
                                                    for r in ROWS if r["oid"] % 7 == 0]),
    RESULT_SQL: (["OBJECTID", "BUF"], ["BUF"], lambda: [dict(OBJECTID=r["oid"], BUF=_wkb_buf(r)) for r in ROWS if r["oid"] <= 20]),
    NOKEY_SQL: (["S"], [], lambda: [dict(S=1.0)]),
}
RUNS = []
_q = FakeConn.query


KNOWN[GROUP_SQL + " ORDER BY t.NAME"] = KNOWN[GROUP_SQL]          # with columns of each feature left out
COUNTS = []


def query(self, sql, params=None, arraysize=1000):
    inner = next((k for k in KNOWN if "(%s)" % k in sql), None)
    if " ".join(sql.split()).upper().startswith(("SELECT COUNT(*)", "SELECT (SELECT COUNT(*)")) and "WHERE" in sql:
        COUNTS.append(sql)                                   # counted by Oracle
        rows = ROWS
        m = re.search(r"t\.HEIGHT > (\d+)", sql)
        if m:
            rows = [r for r in rows if r["height"] > int(m.group(1))]
        if inner is not None:                                # the SQL as a sub-query
            outs, geoms, mk = KNOWN[inner]
            col = re.search(r't\."(\w+)" IN \(SELECT', sql).group(1)
            keys = set(d[col] for d in mk())
            rows = [r for r in rows if {"OBJECTID": r["oid"], "NAME": r["name"]}[col] in keys]
        return FakeRows(["C"], [(len(rows),)])
    if inner is None:
        if "t.HEIGHT, t.CREATED, SUM(" in sql:
            raise RuntimeError("ORA-00979: not a GROUP BY expression")
        if "BAD SQL" in sql.upper():
            raise RuntimeError("ORA-00923: FROM keyword not found where expected")
        return _q(self, sql, params, arraysize)
    outs, geoms, rows = KNOWN[inner]
    head = sql[:sql.index("(%s)" % inner)]
    if "WHERE 1 = 0" in sql:
        m = re.search(r'st_srid\(q\."(\w+)"\)', head)
        if m and m.group(1) not in geoms:
            raise RuntimeError("ORA-06553: PLS-306: wrong number or types of arguments in call to 'ST_SRID'")
        return FakeRows(outs, [])
    RUNS.append(inner)
    if "st_asbinary" in head:                                        # result mode
        cols = re.findall(r't\."(\w+)"', head)
        g = cols[-1]
        names = cols[:-2]
        return FakeRows(names + ["W", "S"], [tuple(d[n] for n in names) + (d[g], 123456) for d in rows()])
    cols = re.findall(r'q\."(\w+)"', head)
    return FakeRows(cols, [tuple(d[c] for c in cols) for d in rows()])


FakeConn.query = query
P.register_provider()
B.set_parallel_degree(4)
B.set_overview(True)


def layer(sql, name="q"):
    return QgsVectorLayer("stcfg='X' table=\"GIS\".\"BLDG\" (SHAPE) stcalcext='1' stevw='1' stquery='%s'"
                          % QF.encode(sql), name, "stgeometry")


check("SQL stored safely in the source (newlines, quotes, trailing ';')",
      QF.decode(QF.encode(KEY_SQL)) == KEY_SQL.rstrip(";")
      and QF.decode(QgsDataSourceUri(QgsDataSourceUri("table=\"A\".\"B\" (S) stquery='%s'" % QF.encode(KEY_SQL))
                                     .uri(False)).param("stquery")) == KEY_SQL.rstrip(";"))

# ---- 1. key + WHERE: only the SQL's columns and records
want = {r["oid"]: r for r in ROWS if r["height"] > 10}
n0 = len(RUNS)
lyr = layer(KEY_SQL)
flds = lyr.fields()
check("only the SQL's columns (OBJECTID, NAME, TOTAL_H, TAG - no HEIGHT/CREATED)",
      lyr.isValid() and flds.names() == ["OBJECTID", "NAME", "TOTAL_H", "TAG"] and flds.field("TOTAL_H").isNumeric(),
      str(flds.names()))
feats = list(lyr.getFeatures())
check("only the SQL's records (WHERE t.HEIGHT > 10), each with its values and shape",
      sorted(f.id() for f in feats) == sorted(want) and all(
          f["TOTAL_H"] == want[f.id()]["height"] and f["TAG"] == want[f.id()]["name"] + "!" and f.hasGeometry()
          for f in feats), "%d of %d" % (len(feats), len(ROWS)))
check("feature count = the SQL's records, one COUNT(*) with its WHERE (no sub-query)",
      lyr.featureCount() == len(want) and COUNTS and "t.HEIGHT > 10" in COUNTS[-1] and "IN (SELECT q." not in COUNTS[-1],
      "%d %s" % (lyr.featureCount(), COUNTS[-1][-80:] if COUNTS else ""))
reads = [s for s in SQL_LOG if "ST_ASBINARY" in s.upper() or ".points" in s]
check("the simple WHERE is sent with every read (rows left out are not fetched)",
      reads and "t.HEIGHT > 10" in reads[-1], reads[-1][-160:] if reads else "")
ms = QgsMapSettings(); ms.setLayers([lyr]); ms.setDestinationCrs(lyr.crs()); ms.setExtent(lyr.extent())
ms.setOutputSize(QSize(400, 300))
job = QgsMapRendererSequentialJob(ms); job.start(); job.waitForFinished()
check("SQL ran once: drawing (parallel + overview), reads and count do not run it again",
      len(RUNS) == n0 + 1, "%d run(s)" % (len(RUNS) - n0))
oid = sorted(want)[0]
got = [f.id() for f in lyr.getFeatures(QgsFeatureRequest(QgsExpression('"TOTAL_H" = %r' % want[oid]["height"])))]
check("filter on a SQL column", sorted(got) == sorted(k for k, r in want.items() if r["height"] == want[oid]["height"]),
      "%d" % len(got))
i = flds.indexOf("TOTAL_H")
check("min / max of a SQL column", lyr.minimumValue(i) == min(r["height"] for r in want.values())
      and lyr.maximumValue(i) == max(r["height"] for r in want.values()))
check("a feature left out by the SQL is not found by id",
      not list(lyr.getFeatures(QgsFeatureRequest(next(r["oid"] for r in ROWS if r["height"] <= 10)))))
BONUS[0] = 1000.0
lyr.reload()
check("reload runs the SQL again (fresh values)", len(RUNS) == n0 + 2
      and next(lyr.getFeatures(QgsFeatureRequest(oid)))["TOTAL_H"] == want[oid]["height"] + 1000)
BONUS[0] = 0.0

# ---- 2. one row per name (GROUP BY), joined by NAME
gl = layer(GROUP_SQL)
gf = list(gl.getFeatures())
gw = {r["oid"]: r for r in ROWS if r["height"] > 20}
check("GROUP BY name: OBJECTID, NAME, TOTAL_H; only names the SQL returned",
      gl.isValid() and gl.fields().names() == ["OBJECTID", "NAME", "TOTAL_H"]
      and sorted(f.id() for f in gf) == sorted(gw) and all(f["TOTAL_H"] == gw[f.id()]["height"] for f in gf),
      "%s %d" % (gl.fields().names(), len(gf)))
check("GROUP BY name: count = one COUNT(*) with its WHERE", gl.featureCount() == len(gw) and "t.HEIGHT > 20" in COUNTS[-1]
      and "IN (SELECT q." not in COUNTS[-1], str(gl.featureCount()))
fld = gl.fields().field("TOTAL_H")
check("SQL column has a type (numeric, type name NUMBER)", fld.isNumeric() and fld.typeName() == "NUMBER", fld.typeName())
dp = gl.dataProvider()
ok = gl.setSubsetString('"TOTAL_H" > 25')
f50 = sorted(f.id() for f in gl.getFeatures())
check("layer Filter on a SQL column (TOTAL_H > 25): accepted, only those features, right count",
      ok and f50 == sorted(k for k, r in gw.items() if r["height"] > 25)
      and "TOTAL_H" not in dp._read_where(), "%s %d %s" % (ok, len(f50), dp._read_where()))
nc = len(COUNTS)
gl.dataProvider()._count = None
gl.featureCount()
cn = COUNTS[-1] if COUNTS else ""
check("count with a Filter on a SQL column: one Oracle COUNT(*) (both parts of the versioned view) with the passing names",
      len(COUNTS) == nc + 1 and cn.count('t."NAME" IN (') == 2 and len(re.findall(r"'bldg \d+'", cn)) == 2 * len(f50),
      "%d names" % len(re.findall(r"'bldg \d+'", cn)))
ok = gl.setSubsetString('"TOTAL_H" > 28 OR "OBJECTID" < 40')
fm = sorted(f.id() for f in gl.getFeatures())
check("layer Filter mixing a SQL column and a table column (OR): tested per feature",
      ok and fm == sorted(k for k, r in gw.items() if r["height"] > 28 or k < 40) and gl.featureCount() == len(fm),
      "%s %d" % (ok, len(fm)))
check("those filters really select some features, not all", 0 < len(f50) < len(gw) and 0 < len(fm) < len(gw), "%d %d" % (len(f50), len(fm)))
ok = gl.setSubsetString('"TOTAL_H" >>> 5')
check("layer Filter with a wrong expression on a SQL column -> refused, previous filter kept",
      not ok and gl.subsetString() == '"TOTAL_H" > 28 OR "OBJECTID" < 40')
gl.setSubsetString("")
check("layer Filter cleared -> all the SQL's features again", gl.featureCount() == len(gw)
      and len(list(gl.getFeatures())) == len(gw))
from qgis.core import QgsSimplifyMethod
rq = QgsFeatureRequest().setSubsetOfAttributes(["TOTAL_H"], gl.fields())
sm = QgsSimplifyMethod()
sm.setMethodType(QgsSimplifyMethod.MethodType.OptimizeForRendering if hasattr(QgsSimplifyMethod, "MethodType")
                 else QgsSimplifyMethod.OptimizeForRendering)
sm.setTolerance(1e9)                                   # every feature small: merged per cell + style values
sm.setForceLocalOptimization(False)
rq.setSimplifyMethod(sm)
vals = {f["TOTAL_H"] for f in gl.getFeatures(rq)}
check("data-defined style on a SQL column: its values reach the renderer (also when small features are merged)",
      vals == {r["height"] for r in gw.values()}, "%d of %d" % (len(vals), len(gw)))
ex = sorted(f.id() for f in gl.getFeatures(QgsFeatureRequest(QgsExpression('"TOTAL_H" * 2 > 54'))))
check("expression on a SQL column (select by expression / attribute table filter)",
      ex == sorted(k for k, r in gw.items() if r["height"] * 2 > 54), str(len(ex)))
from qgis.core import QgsExpressionContext, QgsExpressionContextScope, QgsRuleBasedRenderer, QgsSymbol, QgsRenderContext
gl.setSubsetString('"NAME" IS NOT NULL')
rule = """case
when @map_scale > 50000 then total_h > 28
when @map_scale > 5000 then total_h > 26
else total_h > 24
end"""
got = {}
for scale in (100000, 10000, 1000):
    sc = QgsExpressionContextScope()
    sc.setVariable("map_scale", scale)
    ctx = QgsExpressionContext()
    ctx.appendScope(sc)
    rq = QgsFeatureRequest(QgsExpression(rule))
    rq.setExpressionContext(ctx)
    got[scale] = sorted(f.id() for f in gl.getFeatures(rq))
check("rule with CASE WHEN @map_scale on a SQL column + Filter NAME IS NOT NULL: right features per scale",
      got[100000] == sorted(k for k, r in gw.items() if r["height"] > 28 and r["name"] is not None)
      and got[1000] == sorted(k for k, r in gw.items() if r["height"] > 24 and r["name"] is not None)
      and got[10000] == sorted(k for k, r in gw.items() if r["height"] > 26 and r["name"] is not None)
      and len(got[100000]) < len(got[10000]) < len(got[1000]), "%d %d %d" % (len(got[100000]), len(got[10000]), len(got[1000])))
reads = [x for x in SQL_LOG if "ST_ASBINARY" in x.upper() or ".points" in x]
inl = re.findall(r"'bldg \d+'", reads[-1]) if reads else []
check("renderer rule on a SQL column: tested once per name; only the passing names are read (NAME IN, sent to Oracle)",
      't."NAME" IN (' in reads[-1] and len(inl) == len(got[1000]), "%d names in the read, %d features" % (len(inl), len(got[1000])))
root = QgsRuleBasedRenderer.Rule(None)
root.appendChild(QgsRuleBasedRenderer.Rule(QgsSymbol.defaultSymbol(gl.geometryType()), 0, 0, rule))
gl.setRenderer(QgsRuleBasedRenderer(root))
drawn = {}
for scale in (100000, 1000):
    ms = QgsMapSettings(); ms.setLayers([gl]); ms.setDestinationCrs(gl.crs()); ms.setExtent(gl.extent())
    ms.setOutputSize(QSize(400, 300))
    rc = QgsRenderContext.fromMapSettings(ms)
    rc.setRendererScale(scale)
    rc.expressionContext().lastScope().setVariable("map_scale", scale) if rc.expressionContext().scopeCount() else None
    r = gl.renderer().clone()
    r.startRender(rc, gl.fields())
    drawn[scale] = r.filter(gl.fields())
    r.stopRender(rc)
check("rule-based renderer: its filter (sent to the provider) is the CASE rule", "@map_scale" in drawn[1000], drawn[1000])
job = QgsMapRendererSequentialJob(ms); job.start(); job.waitForFinished()
check("rule-based renderer with the CASE rule draws without errors", not job.errors(), str(list(job.errors())))
gl.setSubsetString("")
sp = QF.split_filter("(t.HEIGHT BETWEEN 1 AND 9) AND \"TOTAL_H\" > 5 AND (TOTAL_H < 9 OR NAME = 'x AND TOTAL_H')",
                     ["TOTAL_H"], ["OBJECTID", "NAME", "HEIGHT"])
check("filter split: table part -> Oracle, SQL-column part -> memory, both -> per feature",
      sp == ("t.HEIGHT BETWEEN 1 AND 9", '"TOTAL_H" > 5', "TOTAL_H < 9 OR NAME = 'x AND TOTAL_H'"), str(sp))
xl = layer('SELECT t.NAME, t.HEIGHT, t.CREATED, SUM(t.HEIGHT) AS TOTAL_H FROM "GIS"."BLDG" t '
           'WHERE t.HEIGHT > 20 GROUP BY t.NAME ORDER BY t.NAME')
xf = list(xl.getFeatures())
xq = xl.dataProvider()._q.sql if xl.isValid() else ""
check("GROUP BY + more table columns (not grouped, ORA-00979): read per feature, left out of Oracle's SQL",
      xl.isValid() and xl.fields().names() == ["OBJECTID", "NAME", "HEIGHT", "CREATED", "TOTAL_H"]
      and sorted(f.id() for f in xf) == sorted(gw) and all(f["HEIGHT"] == gw[f.id()]["height"] for f in xf)
      and "t.HEIGHT," not in xq and "t.CREATED" not in xq and "SUM(t.HEIGHT) AS TOTAL_H" in xq and "ORDER BY" in xq,
      "%s | %s" % (xl.fields().names(), xq))
hv = QF.analyze("SELECT t.NAME, SUM(t.LEN) S FROM GIS.BLDG t GROUP BY t.NAME HAVING SUM(t.LEN) > 5", "GIS", "BLDG", ["NAME", "LEN"])
check("HAVING: count not by WHERE alone (exact = False)", hv["exact"] is False)

check("GROUP BY name: its WHERE also filters the features (roads that failed it never get a total)",
      "t.HEIGHT > 20" in gl.dataProvider()._read_where() and 'NAME" IS NOT NULL' in gl.dataProvider()._read_where(),
      gl.dataProvider()._read_where())

# ---- 3. join with another table + spatial test (buildings intersecting sites)
sl = layer(SPATIAL_SQL)
sf = list(sl.getFeatures())
check("spatial join (st_intersects with SITES): those buildings, with the site's column",
      sl.isValid() and sl.fields().names() == ["OBJECTID", "SITE"]
      and sorted(f.id() for f in sf) == [r["oid"] for r in ROWS if r["oid"] % 7 == 0]
      and all(f["SITE"] == "site %d" % (f.id() % 3) and f.hasGeometry() for f in sf), "%d" % len(sf))
reads = [s for s in SQL_LOG if "ST_ASBINARY" in s.upper() or ".points" in s]
check("few features: only their keys are read", '"OBJECTID" IN (' in reads[-1])
nc, nr = len(COUNTS), len(RUNS)
check("count of a join (spatial): Oracle counts with the SQL as a sub-query, no rows read",
      sl.featureCount() == len(sf) and len(COUNTS) == nc + 1 and "IN (SELECT q.\"OBJECTID\" FROM (" in COUNTS[-1]
      and len(RUNS) == nr, "%d %s" % (sl.featureCount(), COUNTS[-1][-90:] if COUNTS else ""))

# ---- 4. computed shape (st_buffer): result mode
rl = layer(RESULT_SQL)
rf = list(rl.getFeatures())
check("computed shape (st_buffer): drawn from the SQL, id = OBJECTID, polygons",
      rl.isValid() and rl.fields().names() == ["OBJECTID"] and sorted(f.id() for f in rf) == list(range(1, 21))
      and all(f.hasGeometry() and f.geometry().area() > 0 for f in rf)
      and QgsWkbTypes.geometryType(rl.wkbType()) == QgsWkbTypes.geometryType(QgsWkbTypes.parseType("Polygon")),
      "%d %s" % (len(rf), QgsWkbTypes.displayString(rl.wkbType())))
b = rf[0].geometry().boundingBox()
inview = [f.id() for f in rl.getFeatures(QgsFeatureRequest().setFilterRect(b))]
check("computed shape: map view filter, extent and count", rf[0].id() in inview and len(inview) < 20
      and rl.extent().contains(b) and rl.featureCount() == 20, "%d in view" % len(inview))
n1 = len(RUNS)
rl.reload()
check("computed shape: reload runs the SQL again", len(RUNS) == n1 + 1 and rl.featureCount() == 20)

# ---- errors
bad = layer(NOKEY_SQL, "b")
check("no key, no table column, no shape -> clear message", not bad.isValid()
      and "must return the key column OBJECTID" in P.LAST_ERRORS.get("GIS.BLDG", ""), P.LAST_ERRORS.get("GIS.BLDG", ""))
bad = layer("BAD SQL", "b")
check("SQL error -> Oracle's reason", not bad.isValid() and "ORA-00923" in P.LAST_ERRORS.get("GIS.BLDG", ""))

# ---- the SQL text
an = QF.analyze(SPATIAL_SQL, "GIS", "BLDG", ["OBJECTID", "NAME", "SHAPE"])
check("analysis: b.OBJECTID is the layer's column, s.SITE is not; no WHERE pushed for a join",
      an["items"] == [("OBJECTID", "OBJECTID"), ("SITE", None)] and an["where"] is None, str(an))
an = QF.analyze("select t.objectid, t.name from gis.bldg t -- c\nwhere t.name like 'a,b' and rownum < 5",
                "GIS", "BLDG", ["OBJECTID", "NAME"])
check("analysis: lower case, comments, commas in strings; ROWNUM never pushed",
      [x[1] for x in an["items"]] == ["OBJECTID", "NAME"] and an["where"] is None, str(an))

an = QF.analyze("SELECT r.NAME, SUM(r.SHAPE.len) AS L FROM GIS.ROADS r WHERE r.KIND = 'r.x' AND r.LEN > 2 "
                "GROUP BY r.NAME ORDER BY 2", "GIS", "ROADS", ["OBJECTID", "NAME", "KIND", "LEN", "SHAPE"])
check("analysis: another alias -> rewritten to t. (not inside strings); ORDER BY not in the WHERE",
      an["where"] == "t.KIND = 'r.x' AND t.LEN > 2" and an["items"][0] == ("NAME", "NAME"), str(an))

# ---- dialog: Query layer button, template, Edit query
from qgis.PyQt.QtWidgets import QTreeWidgetItem
from qgis.core import QgsProject
from src import dialog as DL


class Iface(object):
    def mapCanvas(self):
        return None


dlg = DL.AddLayerDialog(Iface())
it = QTreeWidgetItem(["GIS", "BLDG", "SHAPE", "3000"])
dlg.tree.addTopLevelItem(it)
it.setSelected(True)
tpl = dlg._query_template(it)
check("template: one row per name (GROUP BY), stored length of the shape, versioned view",
      tpl.startswith("SELECT t.NAME,") and "SUM(t.SHAPE.len) AS TOTAL_LEN" in tpl and "GROUP BY t.NAME" in tpl
      and '"GIS"."BLDG_EVW" t' in tpl, tpl.replace("\n", " | "))
ql = dlg.query_layer(KEY_SQL, ask=False)
check("Query layer button: layer added, named ' query', SQL kept in the saved source",
      ql is not None and ql.name().endswith(" query") and ql.id() in QgsProject.instance().mapLayers()
      and QF.decode(QgsDataSourceUri(ql.source()).param("stquery")) == KEY_SQL.rstrip(";"), ql.name() if ql else "")
check("Query layer button has a tooltip", len(dlg.btn_query.toolTip()) > 20)
answers = [GROUP_SQL]
DL.ask_sql = lambda *a: answers.pop(0) if answers else None
name = ql.name()
ok = DL.edit_query(ql)
check("Edit query: same layer and name, new columns and records",
      ok and ql.isValid() and ql.name() == name and ql.fields().names() == ["OBJECTID", "NAME", "TOTAL_H"]
      and ql.featureCount() == len(gw), "%s %s" % (ql.fields().names(), ql.featureCount()))
answers[:] = ["BAD SQL", None]
shown = []
DL.QMessageBox.warning = staticmethod(lambda *a: shown.append(a[2]))
ok = DL.edit_query(ql)
check("Edit query with a wrong SQL: Oracle's reason shown, layer kept as it was",
      not ok and shown and "ORA-00923" in shown[0] and ql.isValid() and ql.fields().names() == ["OBJECTID", "NAME", "TOTAL_H"],
      str(shown)[:120])

# ---- SQL editor auto-complete
from src.sqledit import SqlEdit, Catalog
from qgis.PyQt.QtGui import QTextCursor
cat = Catalog(FAKE, "GIS", "BLDG")
ed = SqlEdit(None, cat)
ed.setPlainText('SELECT b.OBJECTID FROM "GIS"."BLDG_EVW" b WHERE b.NA')
c = ed.textCursor()
c.movePosition(QTextCursor.MoveOperation.End if hasattr(QTextCursor, "MoveOperation") else QTextCursor.End)
ed.setTextCursor(c)
ed.show_completions()
check("auto-complete: columns of the table after its alias (b.NA -> NAME)",
      ed.completer.completionCount() >= 1 and ed.completer.currentCompletion() == "NAME", ed.completer.currentCompletion())
ed.insert_completion("NAME")
check("auto-complete: the choice replaces what was typed", ed.toPlainText().endswith("WHERE b.NAME"), ed.toPlainText()[-20:])
check("auto-complete: Esri functions after sde., parts of the shape after SHAPE., keywords and functions",
      "st_intersects" in ed.words("sde") and "len" in ed.words("SHAPE") and "GROUP" in ed.words(None)
      and "SUM" in ed.words(None) and "OBJECTID" in ed.words(None))
print("\n%d/%d passed" % (sum(res), len(res)))
app.exitQgis()
