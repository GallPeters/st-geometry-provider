"""Change source > Domain values: codes <-> descriptions in filters, query SQL, rules, data-defined properties,
labels and categorized styles - per subtype where the same code means different things; Undo restores all."""
import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
src = open(os.path.join(HERE, "test_domains.py"), encoding="utf-8").read()
exec(src.split("P.register_provider()\nB.set_parallel_degree(1)")[0])
from qgis.core import (QgsProject, QgsDataSourceUri, QgsRuleBasedRenderer, QgsCategorizedSymbolRenderer,
                       QgsRendererCategory, QgsSymbol, QgsProperty, QgsSymbolLayer, QgsPalLayerSettings,
                       QgsVectorLayerSimpleLabeling)
from src import changesource as CS, domconv as DC, queryfields as QF, domains as DOM
from src.valuemaps import connect_project
connect_project()

P.register_provider()
B.set_parallel_degree(1)
B.set_overview(False)
B.config_connection_names = lambda: ["DEV", "PROD"]
B.oracle_connection_names = lambda: []

# LANDUSE 1 = Res-1 (subtype 1 Residential), Com-1 (2 Commercial), Gen-1 (3 Industrial: default domain)
L1 = ("((\"SUBTYPE\" = 'Residential' AND \"LANDUSE\" = 'Res-1') OR (\"SUBTYPE\" = 'Commercial' AND \"LANDUSE\" = 'Com-1') "
      "OR ((\"SUBTYPE\" IS NULL OR \"SUBTYPE\" NOT IN ('Residential', 'Commercial')) AND \"LANDUSE\" = 'Gen-1'))")


def geom_symbol(l):
    return QgsSymbol.defaultSymbol(l.geometryType())


base = "stcfg='DEV' table=\"GIS\".\"BLDG\" (SHAPE) stdomains='1'"
la = QgsVectorLayer(base + ' sql="LANDUSE" = 1', "rules", "stgeometry")
lb = QgsVectorLayer(base, "cat landuse", "stgeometry")
lc = QgsVectorLayer(base, "cat zone", "stgeometry")
QSQL = 'SELECT t.OBJECTID, t.NAME FROM "GIS"."BLDG" t WHERE t.ZONE IN (\'A\', \'B\')'
lq = QgsVectorLayer(base + " stquery='%s'" % QF.encode(QSQL), "query", "stgeometry")
for l in (la, lb, lc, lq):
    QgsProject.instance().addMapLayer(l)

root = QgsRuleBasedRenderer.Rule(None)
r1 = QgsRuleBasedRenderer.Rule(geom_symbol(la), 0, 0, '"LANDUSE" = 1', "landuse 1")
r2 = QgsRuleBasedRenderer.Rule(geom_symbol(la), 0, 0, '"SUBTYPE" IN (2, 3) AND "ZONE" <> \'A\'', "other")
r3 = QgsRuleBasedRenderer.Rule(geom_symbol(la), 0, 0, '"LANDUSE" > 1', "order")
for r in (r1, r2, r3):
    root.appendChild(r)
la.setRenderer(QgsRuleBasedRenderer(root))
sym = la.renderer().rootRule().children()[0].symbol()
sym.symbolLayer(0).setDataDefinedProperty(QgsSymbolLayer.Property.FillColor if hasattr(QgsSymbolLayer, "Property")
                                          else QgsSymbolLayer.PropertyFillColor,
                                          QgsProperty.fromExpression("CASE WHEN \"SUBTYPE\" = 2 THEN 'red' ELSE 'blue' END"))
pal = QgsPalLayerSettings()
pal.fieldName = "CASE WHEN \"ZONE\" = 'A' THEN 'zone a' END"
pal.isExpression = True
la.setLabeling(QgsVectorLayerSimpleLabeling(pal))
la.setLabelsEnabled(True)
lb.setRenderer(QgsCategorizedSymbolRenderer("LANDUSE", [QgsRendererCategory(1, geom_symbol(lb), "one"),
                                                       QgsRendererCategory(2, geom_symbol(lb), "two")]))
lc.setRenderer(QgsCategorizedSymbolRenderer("ZONE", [QgsRendererCategory("A", geom_symbol(lc), "A"),
                                                     QgsRendererCategory("B", geom_symbol(lc), "B")]))
check("value maps on the dev layer (codes kept there): ZONE",
      lc.editorWidgetSetup(lc.fields().indexOf("ZONE")).type() == "ValueMap")
known = CS.domain_fields([la, lb, lc])
check("domain fields known before Check (loaded layers)", {"LANDUSE", "ZONE", "SUBTYPE"} <= set(known), str(known))

# ---- the rewrite itself (unit)
raw = DOM.read_model(la.dataProvider()._backend.acquire(), "GIS", "BLDG")
m = DC.Model(raw)
conv = DC.Converter(m, ["LANDUSE", "SUBTYPE", "ZONE"], DC.C2D, [f.name() for f in la.fields()])
t, n, w = conv.text('"LANDUSE" = 1')
check("code -> description per subtype (default domain for others)", t == L1 and n == 1, t)
t, n, w = conv.text('"ZONE" = \'A\' AND "SUBTYPE" = 3')
check("one domain for every subtype -> plain value; subtype -> its name",
      t == "\"ZONE\" = 'Zone A' AND \"SUBTYPE\" = 'Industrial'", t)
t, n, w = conv.text('"LANDUSE" > 1')
check("ordered comparison: not changed, reported", t == '"LANDUSE" > 1' and w, str(w))
t, n, w = conv.text("t.LANDUSE IN (1, 9)", sql=True)
check("SQL: code without a description stays the code (text column: '9')", "'9'" in t and "t.SUBTYPE = 'Residential'" in t, t)
t, n, w = conv.text('"LANDUSE" IN (1, 9)')
check("expression: code without a description stays a number", "'Res-1', 9)" in t, t)
back = DC.Converter(m, ["LANDUSE", "SUBTYPE", "ZONE"], DC.D2C)
t, n, w = back.text("\"LANDUSE\" = 'Com-2' OR \"SUBTYPE\" = 'Commercial'")
check("description -> code (back)", t == '("SUBTYPE" = 2 AND "LANDUSE" = 2) OR "SUBTYPE" = 2', t)
t, n, w = back.text("\"LANDUSE\" <> 'Gen-1'")
check("<> description -> per subtype, rows of other subtypes kept",
      t == '(("SUBTYPE" IN (1, 2) AND "LANDUSE" IS NOT NULL) OR (("SUBTYPE" IS NULL OR "SUBTYPE" NOT IN (1, 2)) '
           'AND "LANDUSE" <> 1))', t)

# ---- Check: dev (codes) -> prod (descriptions)
dom = {"dir": DC.C2D, "fields": ["LANDUSE", "SUBTYPE", "ZONE"]}
cres = CS.check([la, lb, lc, lq], ("cfg", "PROD"), {}, ("cfg", "DEV"), None, dom)
by = {r[0].id(): r for r in cres}
ua = QgsDataSourceUri(by[la.id()][1])
check("Check: layer filter (Oracle SQL) rewritten", ua.sql() == L1, ua.sql())
check("Check: fields whose values are descriptions saved in the source",
      ua.param("stdescvals") == "LANDUSE,SUBTYPE,ZONE", ua.param("stdescvals"))
check("Check: status / reason name the domain changes and what was not changed",
      by[la.id()][2] == CS.WARN and "domains:" in by[la.id()][3] and "LANDUSE\" >" in by[la.id()][3], by[la.id()][3])
uq = QgsDataSourceUri(by[lq.id()][1])
qs = QF.decode(uq.param("stquery"))
check("Check: query layer SQL rewritten", "t.ZONE IN ('Zone A', 'Zone B')" in qs, qs)
check("Check: domain fields found (subtype marked)", {"LANDUSE", "ZONE", "SUBTYPE"} <= set(dom["found"])
      and dom["subtype"] == {"SUBTYPE"}, str(dom["found"]))
check("Check: a categorized style with codes that differ per subtype is reported",
      "rule-based" in by[lb.id()][3], by[lb.id()][3])
check("Check changes nothing", la.subsetString() == '"LANDUSE" = 1'
      and la.renderer().rootRule().children()[0].filterExpression() == '"LANDUSE" = 1')

# ---- Change
undo, done = CS.apply(cres, dom)
check("Change: all moved", len(undo) == 4 and all(QgsDataSourceUri(l.source()).param("stcfg") == "PROD"
                                                  for l in (la, lb, lc, lq)), str([d[2:] for d in done]))
rules = [r.filterExpression() for r in la.renderer().rootRule().children()]
check("rule filters rewritten (ordered comparison kept)",
      rules == [L1, "\"SUBTYPE\" IN ('Commercial', 'Industrial') AND \"ZONE\" <> 'Zone A'", '"LANDUSE" > 1'], str(rules))
s0 = la.renderer().rootRule().children()[0].symbol().symbolLayer(0)
dd = [p.expressionString() for p in [s0.dataDefinedProperties().property(k) for k in s0.dataDefinedProperties().propertyKeys()]]
check("data-defined property rewritten", any("\"SUBTYPE\" = 'Commercial'" in e for e in dd), str(dd))
check("label expression rewritten", "\"ZONE\" = 'Zone A'" in la.labeling().settings().fieldName,
      la.labeling().settings().fieldName)
check("categorized on a field with per-subtype meanings -> rule-based with exact rules",
      isinstance(lb.renderer(), QgsRuleBasedRenderer)
      and [r.filterExpression() for r in lb.renderer().rootRule().children()][0] == L1,
      str(type(lb.renderer())) + str([r.filterExpression() for r in lb.renderer().rootRule().children()]
                                     if isinstance(lb.renderer(), QgsRuleBasedRenderer) else ""))
cats = [c.value() for c in lc.renderer().categories()] if isinstance(lc.renderer(), QgsCategorizedSymbolRenderer) else None
check("categorized on a field with one domain -> categories get the descriptions", cats == ["Zone A", "Zone B"], str(cats))
check("no value maps where the values are descriptions",
      lc.editorWidgetSetup(lc.fields().indexOf("ZONE")).type() != "ValueMap"
      and lc.editorWidgetSetup(lc.fields().indexOf("SUBTYPE")).type() != "ValueMap")

# ---- Undo
CS.revert(undo)
check("Undo: back on DEV, filter and rules as before",
      QgsDataSourceUri(la.source()).param("stcfg") == "DEV" and la.subsetString() == '"LANDUSE" = 1'
      and [r.filterExpression() for r in la.renderer().rootRule().children()][0] == '"LANDUSE" = 1')
check("Undo: categorized style back", isinstance(lb.renderer(), QgsCategorizedSymbolRenderer)
      and [c.value() for c in lb.renderer().categories()] == [1, 2])
check("Undo: value maps back on the dev layer", lc.editorWidgetSetup(lc.fields().indexOf("ZONE")).type() == "ValueMap")

# ---- nothing ticked: Change source as before (no domain work)
d0 = {"dir": DC.C2D, "fields": []}
r0 = CS.check([la], ("cfg", "PROD"), {}, ("cfg", "DEV"), None, d0)
check("no ticked field: a plain move (filter unchanged, no domain reads, status as before)",
      QgsDataSourceUri(r0[0][1]).sql() == '"LANDUSE" = 1' and not d0["plans"] and "domains" not in r0[0][3], r0[0][3])
GDB_ITEMS_MISSING = True
r1 = CS.check([la], ("cfg", "PROD"), {}, ("cfg", "DEV"), None, {"dir": DC.C2D, "fields": []})
r2 = CS.check([la], ("cfg", "PROD"), {}, ("cfg", "DEV"), None, {"dir": DC.C2D, "fields": ["LANDUSE"]})
GDB_ITEMS_MISSING = False
check("SDE.GDB_ITEMS not readable: plain move unaffected; ticked fields -> WARNING with the reason",
      "domains" not in r1[0][3] and r2[0][2] == CS.WARN and "domains not read" in r2[0][3], "%s | %s" % (r1[0][3], r2[0][3]))
t, n, w = conv.text(L1)
check("values already converted: nothing counted, text unchanged", t == L1 and n == 0, "%d %s" % (n, t))

# ---- Check to PostgreSQL whose domain fields hold descriptions: the filter with codes fails there until translated
import re
_pg_uri, _pg_exec = CS.pg_conn_uri, CS.pg_exec
CS.pg_conn_uri = lambda c: QgsDataSourceUri("dbname='prod' host=pghost port=5432 user='u'")
PGC = [("objectid", "int4"), ("subtype", "varchar"), ("landuse", "varchar"), ("zone", "varchar"), ("name", "varchar"),
       ("shape", "geometry")]


def pg_desc(conn, sql):
    if "information_schema.columns" in sql:
        return PGC
    if "geometry_columns" in sql:
        return [("shape",)]
    if "pg_index" in sql:
        return [("objectid",)]
    if re.search(r'"landuse"\s*=\s*\d', sql):
        raise RuntimeError("ERROR: operator does not exist: character varying = integer")
    return []


CS.pg_exec = pg_desc
p0 = CS.check([la], ("pg", "PGPROD"), {}, ("cfg", "DEV"), None, {"dir": DC.C2D, "fields": []})
check("to PostgreSQL, nothing ticked: the filter with codes fails there", p0[0][2] == CS.FAIL, p0[0][3])
dp = {"dir": DC.C2D, "fields": ["LANDUSE", "SUBTYPE", "ZONE"]}
p1 = CS.check([la], ("pg", "PGPROD"), {}, ("cfg", "DEV"), None, dp)
fs = QgsDataSourceUri(p1[0][1]).sql()
check("to PostgreSQL, ticked: filter translated to descriptions, checked again there, no longer FAIL",
      p1[0][2] != CS.FAIL and "'Res-1'" in fs and '"landuse"' in fs and la.id() in dp["plans"],
      "%s | %s | %s" % (p1[0][2], fs, p1[0][3]))
CS.pg_exec = lambda conn, sql: (pg_desc(conn, sql) if "information_schema" in sql or "geometry_columns" in sql
                                or "pg_index" in sql else (_ for _ in ()).throw(RuntimeError("ERROR: permission denied")))
p2 = CS.check([la], ("pg", "PGPROD"), {}, ("cfg", "DEV"), None, {"dir": DC.C2D, "fields": ["LANDUSE"]})
check("to PostgreSQL: a failure not about domain values stays a FAIL", p2[0][2] == CS.FAIL, p2[0][3])
CS.pg_conn_uri, CS.pg_exec = _pg_uri, _pg_exec

# ---- the dialog
import src.dialog as DL
DL.show_text = lambda *a: None
dlg = DL.AddLayerDialog(None)
dlg.tabs.setCurrentIndex(DL.SOURCE_TAB if hasattr(DL, "SOURCE_TAB") else 2)
dlg.cs_refresh()
i = DL.AddLayerDialog.cs_find(dlg.cs_from, ("cfg", "DEV"))
dlg.cs_from.setCurrentIndex(i)
dlg.cs_to.setCurrentIndex(DL.AddLayerDialog.cs_find(dlg.cs_to, ("cfg", "PROD")))
check("tab: domain fields listed from the loaded layers", {"LANDUSE", "ZONE"} <= set(dlg.cs_dom.keys()),
      str(dlg.cs_dom.keys()))
dlg._cs_dom_toggle()
check("tab: Select all ticks every field", set(dlg.cs_dom.ticked()) == set(dlg.cs_dom.keys()),
      dlg.cs_dom.lineEdit().text())
live = next(it for it in dlg._cs_items() if it.data(0, dlg._CS_ROLE) == la.id())
check("tab: ticked fields -> the target filter is translated at once (before Check)",
      live.text(dlg.CS_TFILT) == L1 and live.text(dlg.CS_SFILT) == '"LANDUSE" = 1', live.text(dlg.CS_TFILT))
r = dlg.cs_check()
row = {it.data(0, dlg._CS_ROLE): it.text(dlg.CS_RES) for it in dlg._cs_items()}
check("tab: Check shows the domain changes, subtype marked in the list",
      "domains:" in row.get(la.id(), "") and any("(subtype)" in dlg.cs_dom.model().item(k).text()
                                                 for k in range(dlg.cs_dom.model().rowCount())), row.get(la.id()))
dlg.cs_apply()
check("tab: Change rewrites the rules", la.renderer().rootRule().children()[0].filterExpression() == L1)
dlg.cs_undo()
check("tab: Undo", la.renderer().rootRule().children()[0].filterExpression() == '"LANDUSE" = 1')
dlg._cs_dom_toggle()
check("tab: Clear all", not dlg.cs_dom.ticked())
# a tick changed by Qt itself (click on the box, Space) - not through the dialog's own toggle
it0 = dlg.cs_dom.model().item(0)
it0.setCheckState(DL.CheckCombo._ON)
from qgis.PyQt.QtCore import QCoreApplication
QCoreApplication.processEvents()
n_dom = dlg.cs_dom.model().rowCount()
check("tab: the count follows every tick at once (no Check needed)",
      dlg.cs_dom.lineEdit().text() == "1 of %d ticked" % n_dom, dlg.cs_dom.lineEdit().text())
it0.setCheckState(DL.CheckCombo._OFF)
QCoreApplication.processEvents()
check("tab: ... and every untick", dlg.cs_dom.lineEdit().text() == "0 of %d ticked" % n_dom, dlg.cs_dom.lineEdit().text())

print("\n%d/%d passed" % (sum(1 for x in res if x), len(res)))
