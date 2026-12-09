"""Change source: every ST Geometry layer of one connection moved to another (dev -> prod), owner names mapped,
checked first, layers keep id / name / style / filter / query; Undo puts them back."""
import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
src = open(os.path.join(HERE, "test_integration.py"), encoding="utf-8").read()
src = src.replace("app = QgsApplication([], False)", "app = QgsApplication([], True)")
exec(src.split("# ------------------------------------------------------------------ tests")[0])
from qgis.core import QgsProject, QgsDataSourceUri
from qgis.PyQt.QtGui import QColor
from src import changesource as CS, queryfields as QF

res = []


def check(n, c, i=""):
    res.append(bool(c))
    print("%-72s %s %s" % (n, "PASS" if c else "FAIL", i))


P.register_provider()
B.set_parallel_degree(1)
B.config_connection_names = lambda: ["DEV", "PROD", "OTHER"]
B.oracle_connection_names = lambda: []
_q = FakeConn.query


def query(self, sql, params=None, arraysize=1000):
    if "FROM ALL_TAB_COLUMNS" in " ".join(sql.split()).upper() and (params or {}).get("o") == "NOPE":
        return FakeRows(["COLUMN_NAME", "DATA_TYPE", "DATA_PRECISION", "DATA_SCALE"], [])
    if "(SELECT T.NAME FROM \"GIS2\"" in sql.upper().replace("\n", " ") or "FROM \"GIS2\".\"BLDG\" T WHERE 1" in sql.upper():
        return FakeRows(["X"], [])
    return _q(self, sql, params, arraysize)


FakeConn.query = query
QSQL = 'SELECT t.OBJECTID, t.NAME FROM "GIS"."BLDG" t WHERE t.NAME <> \'GIS.x\''
l1 = QgsVectorLayer("stcfg='DEV' table=\"GIS\".\"BLDG\" (SHAPE) sql=\"HEIGHT\" > 10", "buildings", "stgeometry")
lq = QgsVectorLayer("stcfg='DEV' table=\"GIS\".\"BLDG\" (SHAPE) stquery='%s'" % QF.encode(QSQL), "names", "stgeometry")
l3 = QgsVectorLayer("stcfg='OTHER' table=\"GIS\".\"BLDG\" (SHAPE)", "other", "stgeometry")
for l in (l1, lq, l3):
    QgsProject.instance().addMapLayer(l)
l1.renderer().symbol().setColor(QColor("#123456"))
ids = (l1.id(), lq.id())

g = CS.connections_in_project()
check("layers grouped by connection (DEV 2, OTHER 1)",
      len(g.get(("cfg", "DEV"), [])) == 2 and len(g.get(("cfg", "OTHER"), [])) == 1, str({k: len(v) for k, v in g.items()}))
m = CS.map_owner_sql('SELECT t.A FROM "GIS"."BLDG" t, gis.SITES s WHERE t.B = \'GIS.y\' AND XGIS.C = 1', {"GIS": "GIS2"})
check("owner mapping in a query's SQL: \"GIS\". and gis. renamed, not inside quotes or other names",
      m == 'SELECT t.A FROM "GIS2"."BLDG" t, GIS2.SITES s WHERE t.B = \'GIS.y\' AND XGIS.C = 1', m)

dev = g[("cfg", "DEV")]
r = CS.check(dev, ("cfg", "PROD"), {"GIS": "GIS2"})
by = {x[0].id(): x for x in r}
u1 = QgsDataSourceUri(by[l1.id()][1])
uq = QgsDataSourceUri(by[lq.id()][1])
check("check: both layers OK, nothing changed yet",
      all(x[2] == CS.OK for x in r) and QgsDataSourceUri(l1.source()).param("stcfg") == "DEV", str([(x[2], x[3]) for x in r]))
check("new source: other connection and owner, filter kept, measured values dropped (re-measured there)",
      u1.param("stcfg") == "PROD" and u1.schema() == "GIS2" and u1.sql() == '"HEIGHT" > 10'
      and not any(u1.hasParam(p) for p in ("stdec", "stext", "strows", "stkeys")) and u1.param("stcalcext") == "1",
      by[l1.id()][1][-150:])
check("new source of a query layer: owner renamed inside its SQL",
      QF.decode(uq.param("stquery")) == QSQL.replace('"GIS"', '"GIS2"'), QF.decode(uq.param("stquery")))
bad = CS.check(dev, ("cfg", "PROD"), {"GIS": "NOPE"})
check("table missing on the new connection -> FAILED with the reason, layer not moved",
      all(x[2] == CS.FAIL and "not found" in x[3] for x in bad if x[0] is l1), str([(x[2], x[3]) for x in bad])[:150])

ed = CS.check(dev, ("cfg", "PROD"), {"GIS": "NOPE"},
              edits={l1.id(): {"table": "GIS3.BLDG"}, lq.id(): {"table": "GIS3.BLDG", "sql": QSQL.replace('"GIS"', "GIS3")}})
eb = {x[0].id(): x for x in ed}
ue, uqe = QgsDataSourceUri(eb[l1.id()][1]), QgsDataSourceUri(eb[lq.id()][1])
check("edited results: a table typed by hand (GIS3.BLDG) replaces the one not found; checked again -> OK",
      eb[l1.id()][2] == CS.OK and (ue.schema(), ue.table(), ue.geometryColumn()) == ("GIS3", "BLDG", "SHAPE")
      and ue.sql() == '"HEIGHT" > 10', "%s %s" % (eb[l1.id()][2:], eb[l1.id()][1][-90:]))
check("edited results: a query layer's SQL typed by hand is the one kept", eb[lq.id()][2] == CS.OK
      and QF.decode(uqe.param("stquery")) == QSQL.replace('"GIS"', "GIS3"), str(eb[lq.id()][2:]))
eb = CS.check([l1], ("cfg", "PROD"), {}, edits={l1.id(): {"table": "BLDG"}})[0]
check("edited results: a table without scheme -> FAILED 'write the table as SCHEME.TABLE'",
      eb[2] == CS.FAIL and "SCHEME.TABLE" in eb[3], str(eb[2:]))
eb = CS.check([l1], ("cfg", "PROD"), {}, edits={l1.id(): {"filter": "HEIGHT > 3"}})[0]
check("edited results: a filter typed by hand", eb[2] == CS.OK and QgsDataSourceUri(eb[1]).sql() == "HEIGHT > 3", str(eb[2:]))
check("edit window values: table, query SQL, filter of the new source",
      CS.edit_values(lq, by[lq.id()][1])["query"] and CS.edit_values(lq, by[lq.id()][1])["table"] == "GIS2.BLDG"
      and CS.edit_values(l1, by[l1.id()][1]) == {"table": "GIS2.BLDG", "sql": "", "filter": '"HEIGHT" > 10', "query": False})
undo, done = CS.apply(r)
check("change: same layers (id, name), valid, on PROD / GIS2",
      len(undo) == 2 and all(QgsProject.instance().mapLayer(i) is not None for i in ids)
      and l1.isValid() and lq.isValid() and l1.name() == "buildings" and lq.name() == "names"
      and QgsDataSourceUri(l1.source()).param("stcfg") == "PROD" and QgsDataSourceUri(l1.source()).schema() == "GIS2",
      str([(x[2], x[3]) for x in done]))
check("change: style and filter kept", l1.renderer().symbol().color().name() == "#123456"
      and l1.subsetString() == '"HEIGHT" > 10', "%s %s" % (l1.renderer().symbol().color().name(), l1.subsetString()))
check("the other connection's layer is untouched", QgsDataSourceUri(l3.source()).param("stcfg") == "OTHER")
n = CS.revert(undo)
check("undo: back on DEV / GIS", n == 2 and QgsDataSourceUri(l1.source()).param("stcfg") == "DEV"
      and QgsDataSourceUri(l1.source()).schema() == "GIS" and l1.isValid() and lq.isValid())

# ---- the tab
from src import dialog as DL


class Iface(object):
    def mapCanvas(self):
        return None


dlg = DL.AddLayerDialog(Iface())
dlg.tabs.setCurrentIndex(dlg.SOURCE_TAB)
L0, TT, TF, RES = dlg.CS_LAYER, dlg.CS_TTAB, dlg.CS_TFILT, dlg.CS_RES


def set_dst(name):
    i = dlg.cs_dst_scheme.findData(name)
    if i < 0:
        dlg.cs_dst_scheme.addItem(name, name)
        i = dlg.cs_dst_scheme.count() - 1
    dlg.cs_dst_scheme.setCurrentIndex(i)


def row_of(name):
    return next(it for it in dlg._cs_items() if it.text(L0) == name)


dlg.cs_from.setCurrentIndex(dlg.cs_find(dlg.cs_from, ("cfg", "DEV")))
dlg.cs_to.setCurrentIndex(dlg.cs_find(dlg.cs_to, ("cfg", "PROD")))
froms = [dlg.cs_from.itemText(i) for i in range(dlg.cs_from.count())]
srcs = [dlg.cs_src_scheme.itemText(i) for i in range(dlg.cs_src_scheme.count())]
check("tab: Source DB = connections with counts; source scheme with its layers; target scheme = same name",
      any("DEV" in t and "(2 layers)" in t for t in froms) and srcs == ["GIS (2 layers)"]
      and dlg.cs_dst_scheme.currentData() == "GIS" and dlg.cs_to.count() == 3, "%s %s %s" % (froms, srcs, dlg.cs_dst_scheme.currentData()))
_on, _off = DL.C.qenum(DL.Qt, "CheckState", "Checked"), DL.C.qenum(DL.Qt, "CheckState", "Unchecked")
items = dlg._cs_items()
hdr = [dlg.cs_result.headerItem().text(i) for i in range(dlg.cs_result.columnCount())]
check("tab: columns Layer, Source table, Source filter, Target table, Target filter, Result; all ticked; Apply",
      hdr == ["Layer", "Source table", "Source filter", "Target table", "Target filter", "Result"]
      and sorted(it.text(L0) for it in items) == ["buildings", "names"] and all(it.checkState(L0) == _on for it in items)
      and dlg.btn_cs_all.text() == "Select / Clear all" and dlg.btn_cs_apply.text() == "Apply", str(hdr))
b0 = row_of("buildings")
check("tab: live preview before Check - target table and filter shown, no result yet",
      b0.text(1) == "GIS.BLDG" and b0.text(2) == '"HEIGHT" > 10' and b0.text(TT) == "GIS.BLDG"
      and b0.text(TF) == '"HEIGHT" > 10' and b0.text(RES) == "", "%s | %s | %s" % (b0.text(TT), b0.text(TF), b0.text(RES)))
set_dst("GIS2")
check("tab: another target scheme -> every target table follows at once", row_of("buildings").text(TT) == "GIS2.BLDG",
      row_of("buildings").text(TT))
# ---- source scheme: only its layers are listed
lo = QgsVectorLayer("stcfg='DEV' table=\"OTHER\".\"BLDG\" (SHAPE)", "other", "stgeometry")
QgsProject.instance().addMapLayer(lo)
dlg.cs_refresh()
srcs = [dlg.cs_src_scheme.itemText(i) for i in range(dlg.cs_src_scheme.count())]
dlg.cs_src_scheme.setCurrentIndex(dlg.cs_src_scheme.findData("OTHER"))
shown = [it.text(L0) for it in dlg._cs_items()]
check("tab: two source schemes listed; choosing one lists only its layers, target scheme follows",
      srcs == ["GIS (2 layers)", "OTHER (1 layer)"] and shown == ["other"] and dlg.cs_dst_scheme.currentData() == "OTHER",
      "%s %s %s" % (srcs, shown, dlg.cs_dst_scheme.currentData()))
QgsProject.instance().removeMapLayer(lo.id())
dlg.cs_refresh()
dlg.cs_src_scheme.setCurrentIndex(dlg.cs_src_scheme.findData("GIS"))
set_dst("GIS2")
nm = row_of("names")
nm.setCheckState(L0, _off)
dlg.cs_check()
dlg.cs_apply()
check("tab: an unticked layer is not checked and not moved; the ticked one is",
      QgsDataSourceUri(l1.source()).param("stcfg") == "PROD" and QgsDataSourceUri(lq.source()).param("stcfg") == "DEV",
      dlg.status.text())
dlg.cs_undo()
dlg.cs_from.setCurrentIndex(dlg.cs_find(dlg.cs_from, ("cfg", "DEV")))
dlg.cs_to.setCurrentIndex(dlg.cs_find(dlg.cs_to, ("cfg", "PROD")))
dlg._cs_toggle_all()
check("tab: 'Select / Clear all' with all ticked -> unticks every layer",
      all(it.checkState(L0) == _off for it in dlg._cs_items()))
dlg.cs_check()
check("tab: nothing ticked -> 'Tick at least one layer', nothing checked", "Tick at least one" in dlg.status.text()
      and not dlg.btn_cs_apply.isEnabled())
dlg._cs_toggle_all()
check("tab: 'Select / Clear all' with some unticked -> ticks every layer",
      all(it.checkState(L0) == _on for it in dlg._cs_items()))
set_dst("GIS2")
check("tab: Apply only after Check", not dlg.btn_cs_apply.isEnabled())
dlg.cs_check()
_was = dlg.btn_cs_apply.isEnabled()
dlg._cs_items()[0].setCheckState(L0, _off)
_after = dlg.btn_cs_apply.isEnabled()
dlg._cs_items()[0].setCheckState(L0, _on)
check("tab: unticking a layer after Check disables Apply until the next Check", _was and not _after)
dlg.cs_check()
check("tab: Check -> results per layer (ticks kept), Apply enabled", dlg.btn_cs_apply.isEnabled()
      and all(it.checkState(L0) == _on for it in dlg._cs_items())
      and dlg.cs_result.topLevelItemCount() == 2 and all(dlg.cs_result.topLevelItem(i).text(RES).startswith("OK")
                                                         for i in range(2)))
dlg.cs_apply()
check("tab: Apply -> layers on PROD, Undo enabled, source DB list updated",
      QgsDataSourceUri(l1.source()).param("stcfg") == "PROD" and dlg.btn_cs_undo.isEnabled()
      and any("PROD" in dlg.cs_from.itemText(i) for i in range(dlg.cs_from.count())), dlg.status.text())
dlg.cs_undo()
dlg.cs_from.setCurrentIndex(dlg.cs_find(dlg.cs_from, ("cfg", "DEV")))
dlg.cs_to.setCurrentIndex(dlg.cs_find(dlg.cs_to, ("cfg", "PROD")))
set_dst("NOPE")
dlg.cs_check()
row = row_of("buildings")
failed = row.text(RES).startswith("FAILED") and not dlg.btn_cs_apply.isEnabled()
check("tab: the result is shown whole (cell and tooltip)", row.text(RES) == row.toolTip(RES)
      and "not found (or no SELECT privilege)" in row.text(RES), row.text(RES))
seen = []
DL.AddLayerDialog._cs_edit_dialog = lambda self, name, vals: (seen.append(vals), {"table": "GIS3.BLDG", "sql": "", "filter": vals["filter"]})[1]
dlg.cs_edit(row)
row = row_of("buildings")
marked = row.text(RES) == "EDITED - press Check" and row.text(TT) == "GIS3.BLDG" and not dlg.btn_cs_apply.isEnabled()
dlg.cs_check()
row = row_of("buildings")
check("tab: FAILED -> Edit... (prefilled with what Check found) -> EDITED -> Check again -> OK (edited), Apply on",
      failed and marked and seen and seen[0]["table"] == "NOPE.BLDG" and row.text(RES) == "OK (edited)"
      and dlg.btn_cs_apply.isEnabled(), "%s | %s" % (row.text(RES), seen[:1]))
DL.AddLayerDialog._cs_edit_dialog = lambda self, name, vals: {}
dlg.cs_edit(row)
dlg.cs_check()
row = row_of("buildings")
check("tab: Reset in the edit window -> Check finds the table again (FAILED with NOPE)", row.text(RES).startswith("FAILED")
      and l1.id() not in dlg._cs_edits, row.text(RES))
# ---- target table typed in the table; the target scheme follows it
row.setText(TT, "NOPE.BLDG_X")
ed = dict(dlg._cs_edits.get(l1.id(), {}))
set_dst("GIS4")
row = row_of("buildings")
check("tab: target table typed in place -> kept as an edit; another target scheme renames it too",
      ed.get("table") == "NOPE.BLDG_X" and dlg._cs_edits[l1.id()]["table"] == "GIS4.BLDG_X" and row.text(TT) == "GIS4.BLDG_X"
      and row.text(RES) == "EDITED - press Check", "%s %s %s" % (ed, dlg._cs_edits.get(l1.id()), row.text(TT)))
row.setText(TT, "")
check("tab: emptied target table -> back to the found name", row_of("buildings").text(TT) == "GIS4.BLDG"
      and "table" not in dlg._cs_edits.get(l1.id(), {}), row_of("buildings").text(TT))
set_dst("GIS2")
dlg.cs_check()
check("tab: Undo -> back on DEV", QgsDataSourceUri(l1.source()).param("stcfg") == "DEV"
      and QgsDataSourceUri(lq.source()).param("stcfg") == "DEV" and not dlg.btn_cs_undo.isEnabled())
print("\n%d/%d passed" % (sum(res), len(res)))
app.exitQgis()
