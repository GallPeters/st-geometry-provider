"""Query layer: an ST Geometry layer + extra columns from the user's SQL (e.g. the total of all features with
the same name), read once and kept by key - drawing and filtering never run the SQL again."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
src = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "test_integration.py"), encoding="utf-8").read()
exec(src.split("# ------------------------------------------------------------------ tests")[0])
from qgis.core import QgsFeatureRequest, QgsDataSourceUri, QgsExpression, QgsMapSettings, QgsMapRendererSequentialJob
from qgis.PyQt.QtCore import QSize
from src import queryfields as QF

res = []


def check(n, c, i=""):
    res.append(c)
    print("%-66s %s %s" % (n, "PASS" if c else "FAIL", i))


USER_SQL = ('SELECT t.OBJECTID,\n       SUM(t.HEIGHT) OVER (PARTITION BY t.NAME) AS TOTAL_H,\n'
            "       t.NAME || '!' AS TAG\nFROM \"GIS\".\"BLDG\" t;")
RUNS = []
BONUS = [0.0]
_q = FakeConn.query


GROUPED = []


def query(self, sql, params=None, arraysize=1000):
    if "GROUP BY T.NAME" in sql.upper():
        RUNS.append(sql)
        tot = {}
        for r in ROWS:
            tot[r["name"]] = tot.get(r["name"], 0.0) + r["height"]
        GROUPED[:] = [(n, v) for n, v in tot.items()]
        return FakeRows(["NAME", "TOTAL_H"], GROUPED)
    if "OVER (PARTITION BY" in sql.upper():
        RUNS.append(sql)
        tot = {}
        for r in ROWS:
            tot[r["name"]] = tot.get(r["name"], 0.0) + r["height"]
        names = ["OBJECTID", "TOTAL_H", "TAG"] if "AS TAG" in sql.upper() else ["NAME_ONLY", "TOTAL_H"]
        if names[0] != "OBJECTID":
            return FakeRows(names, [(r["name"], tot[r["name"]]) for r in ROWS])
        return FakeRows(names, [(r["oid"], tot[r["name"]] + BONUS[0], r["name"] + "!") for r in ROWS])
    if "BAD SQL" in sql.upper():
        raise RuntimeError("ORA-00923: FROM keyword not found where expected")
    return _q(self, sql, params, arraysize)


FakeConn.query = query
P.register_provider()
B.set_parallel_degree(4)
B.set_overview(True)

check("SQL stored safely in the source (newlines, quotes, trailing ';')",
      QF.decode(QF.encode(USER_SQL)) == USER_SQL.rstrip(";")
      and QF.decode(QgsDataSourceUri(QgsDataSourceUri("table=\"A\".\"B\" (S) stquery='%s'" % QF.encode(USER_SQL))
                                     .uri(False)).param("stquery")) == USER_SQL.rstrip(";"))
uri = "stcfg='X' table=\"GIS\".\"BLDG\" (SHAPE) stcalcext='1' stquery='%s'" % QF.encode(USER_SQL)
lyr = QgsVectorLayer(uri, "q", "stgeometry")
flds = lyr.fields()
check("query layer valid, extra columns typed (TOTAL_H double, TAG text)",
      lyr.isValid() and flds.indexOf("TOTAL_H") >= 0 and flds.field("TOTAL_H").typeName() == "query"
      and flds.field("TOTAL_H").isNumeric() and not flds.field("TAG").isNumeric(), str(flds.names()))
tot = {}
for r in ROWS:
    tot[r["name"]] = tot.get(r["name"], 0.0) + r["height"]
feats = list(lyr.getFeatures())
check("every feature gets the total of all features with the same name",
      len(feats) == len(ROWS) and all(abs(f["TOTAL_H"] - tot[f["NAME"]]) < 1e-9 and f["TAG"] == f["NAME"] + "!"
                                      for f in feats), "%d features" % len(feats))
n0 = len(RUNS)
ms = QgsMapSettings(); ms.setLayers([lyr]); ms.setDestinationCrs(lyr.crs()); ms.setExtent(lyr.extent())
ms.setOutputSize(QSize(400, 300))
job = QgsMapRendererSequentialJob(ms); job.start(); job.waitForFinished()
some = list(lyr.getFeatures(QgsFeatureRequest().setSubsetOfAttributes(["TOTAL_H"], lyr.fields()).setLimit(50)))
check("SQL ran once: drawing (parallel + overview) and reads do not run it again",
      n0 == 1 and len(RUNS) == 1 and all(f["TOTAL_H"] is not None for f in some), "%d run(s)" % len(RUNS))
name0 = ROWS[0]["name"]
expr = '"TOTAL_H" = %r' % tot[name0]
got = [f.id() for f in lyr.getFeatures(QgsFeatureRequest(QgsExpression(expr)))]
check("filter on an extra column (evaluated locally, correct)",
      sorted(got) == sorted(r["oid"] for r in ROWS if tot[r["name"]] == tot[name0]) and bool(got), "%d features" % len(got))
i = flds.indexOf("TOTAL_H")
check("min / max / unique values of an extra column",
      lyr.maximumValue(i) == max(tot.values()) and lyr.minimumValue(i) == min(tot.values())
      and set(lyr.uniqueValues(i)) == set(tot.values()))
BONUS[0] = 1000.0
lyr.reload()
check("reload runs the SQL again (fresh values)", len(RUNS) == 2
      and abs(next(lyr.getFeatures(QgsFeatureRequest(ROWS[0]["oid"])))["TOTAL_H"] - (tot[name0] + 1000)) < 1e-9)
BONUS[0] = 0.0

bad = QgsVectorLayer("stcfg='X' table=\"GIS\".\"BLDG\" (SHAPE) stquery='%s'" % QF.encode(
    "SELECT t.NAME AS NAME_ONLY, SUM(t.HEIGHT) OVER (PARTITION BY t.NAME) AS TOTAL_H FROM GIS.BLDG t"), "b", "stgeometry")
check("query without the key column -> clear message", not bad.isValid()
      and "must return the key column OBJECTID or a layer column" in P.LAST_ERRORS.get("GIS.BLDG", ""), P.LAST_ERRORS.get("GIS.BLDG", ""))
bad = QgsVectorLayer("stcfg='X' table=\"GIS\".\"BLDG\" (SHAPE) stquery='%s'" % QF.encode("BAD SQL"), "b", "stgeometry")
check("SQL error -> Oracle's reason", not bad.isValid() and "ORA-00923" in P.LAST_ERRORS.get("GIS.BLDG", ""))

# ---- faster form: one row per name (GROUP BY), joined to the layer by that column
GSQL = "SELECT t.NAME, SUM(t.HEIGHT) AS TOTAL_H FROM \"GIS\".\"BLDG\" t GROUP BY t.NAME"
n0 = len(RUNS)
gl = QgsVectorLayer("stcfg='X' table=\"GIS\".\"BLDG\" (SHAPE) stquery='%s'" % QF.encode(GSQL), "g", "stgeometry")
gf = list(gl.getFeatures())
check("GROUP BY name: one row per name sent, every feature gets its name's total",
      gl.isValid() and len(RUNS) == n0 + 1 and len(GROUPED) == len(set(r["name"] for r in ROWS)) and len(gf) == len(ROWS)
      and all(abs(f["TOTAL_H"] - tot[f["NAME"]]) < 1e-9 for f in gf),
      "%d rows for %d features" % (len(GROUPED), len(gf)))
check("GROUP BY name: join column not added twice, only TOTAL_H extra",
      gl.fields().names().count("NAME") == 1 and gl.fields().count() == lyr.fields().count() - 1, str(gl.fields().names()))
gl.reload()
check("GROUP BY name: reload runs it again", len(RUNS) == n0 + 2)

# ---- dialog: Query layer button, template, layer added with ' query' in its name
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
ql = dlg.query_layer(USER_SQL, ask=False)
check("Query layer button: layer added, named ' query', SQL kept in the saved source",
      ql is not None and ql.name().endswith(" query") and ql.id() in QgsProject.instance().mapLayers()
      and QF.decode(QgsDataSourceUri(ql.source()).param("stquery")) == USER_SQL.rstrip(";")
      and ql.fields().indexOf("TOTAL_H") >= 0, ql.name() if ql else "")
check("Query layer button has a tooltip", len(dlg.btn_query.toolTip()) > 20)
print("\n%d/%d passed" % (sum(res), len(res)))
app.exitQgis()
