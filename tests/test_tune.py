"""'Tune on current map view' + 'Restore defaults' buttons, in real QGIS (off-screen GUI)."""
import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
src = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "test_integration.py"), encoding="utf-8").read()
src = src.replace("app = QgsApplication([], False)", "app = QgsApplication([], True)")
exec(src.split("# ------------------------------------------------------------------ tests")[0])
from qgis.core import QgsMapSettings, QgsDataSourceUri
from qgis.PyQt.QtWidgets import QTreeWidgetItem
import src.dialog as DL

res = []


def check(n, c, i=""):
    res.append(c)
    print("%-58s %s %s" % (n, "PASS" if c else "FAIL", i))


P.register_provider()
ref = QgsVectorLayer("stcfg='X' table=\"GIS\".\"BLDG\" (SHAPE) stcalcext='1'", "ref", "stgeometry")
ms = QgsMapSettings()
ms.setDestinationCrs(ref.crs())
ms.setExtent(ref.extent())
ms.setOutputSize(QSize(900, 600))
ms.setFlag(Qgis.MapSettingsFlag.UseRenderingOptimization, True)


class Canvas(object):
    def mapSettings(self):
        return ms


class Iface(object):
    def mapCanvas(self):
        return Canvas()


shown = []
DL.show_text = lambda parent, title, text: shown.append(text)
dlg = DL.AddLayerDialog(Iface())
it = QTreeWidgetItem(["GIS", "BLDG", "SHAPE", str(N)])
dlg.tree.addTopLevelItem(it)
it.setSelected(True)

dlg.show()
QgsApplication.processEvents()
check("four tabs: Layers, General settings, Change source, Scheme",
      [dlg.tabs.tabText(i) for i in range(dlg.tabs.count())] == ["Layers", "General settings", "Change source", "Scheme"])
check("Layers tab: list, add and the load-time options shown (not hidden)",
      all(w.isVisible() for w in (dlg.tree, dlg.btn_add, dlg.btn_list, dlg.chk_2d, dlg.geom_as))
      and not hasattr(dlg, "arcs")
      and not dlg.parallel.isVisible() and not dlg.btn_test.isVisible())
from qgis.PyQt.QtWidgets import QPushButton as _PB, QToolButton as _TB, QLabel as _LB
check("minimal: only List tables, Add, Query layer, Restore defaults, Run tests, Refresh buttons; no tool menu, no Close",
      sorted(b.text() for b in dlg.findChildren(_PB)) == ["Add selected", "Apply", "Check", "Edit...", "Help", "List tables", "Query layer", "Refresh", "Restore defaults", "Run tests", "Select / Clear all", "Select / Clear all", "Undo"]
      and not [b for b in dlg.findChildren(_TB) if b.text()] and not any(hasattr(dlg, n) for n in ("tune", "benchmark", "diagnostics")),
      str(sorted(b.text() for b in dlg.findChildren(_PB))))
from qgis.PyQt.QtWidgets import (QComboBox as _CB, QCheckBox as _CK, QSpinBox as _SB, QDoubleSpinBox as _DSB,
                                 QLineEdit as _LE, QTreeWidget as _TW, QTableWidget as _TBW)
from qgis.PyQt.QtCore import Qt as _Qt
_inputs = [w for k in (_PB, _CB, _CK, _SB, _DSB, _LE, _TW, _TBW) for w in dlg.findChildren(k)
           if not isinstance(w.parent(), (_SB, _DSB, _CB))]
_no_tip = [w.objectName() or w.__class__.__name__ + ":" + (getattr(w, "text", lambda: "")() or "") for w in _inputs
           if len(w.toolTip().strip()) < 15]
check("tooltips: every option, list and button describes itself", len(_inputs) >= 15 and not _no_tip,
      "%d widgets, missing: %s" % (len(_inputs), _no_tip))
_tr = _Qt.ItemDataRole.ToolTipRole
check("tooltips: each choice of a list, each option label and each tab",
      all(cb.itemData(i, _tr) for cb in (dlg.geom_as,) for i in range(cb.count()))
      and all(l.toolTip() for l in dlg.findChildren(_LB) if l.text().endswith(":"))
      and all(dlg.tabs.tabToolTip(i) for i in range(dlg.tabs.count())))
check("minimal: no explanation texts (every label short)",
      all(len(l.text()) <= 25 for l in dlg.findChildren(_LB) if l is not dlg.status), str([l.text() for l in dlg.findChildren(_LB) if len(l.text()) > 25 and l is not dlg.status])[:120])
check("options without a user choice are gone (driver, decoder, timing, EVW, type, domains, extent, _DESC)",
      not any(hasattr(dlg, n) for n in ("backend_combo", "dec_combo", "chk_timing", "chk_evw", "gtype", "chk_dom",
                                        "chk_ext", "chk_desc", "idx_max", "adv")))
dlg.tabs.setCurrentIndex(1)
QgsApplication.processEvents()
check("General settings tab: parallel, plain scan %, Restore defaults, Run tests - no simplification / arcs options",
      all(w.isVisible() for w in (dlg.parallel, dlg.scan_pct, dlg.btn_fast, dlg.btn_test))
      and dlg.scan_pct.suffix().strip().startswith("%")
      and not any(hasattr(dlg, n) for n in ("chk_ov", "ov_px", "chk_arcs", "curve_type", "curve_val")))
dlg.tabs.setCurrentIndex(0)

# 'Polygons as' only when a selected table can hold polygons (Esri geometry type, unknown = maybe)
pt = QTreeWidgetItem(["GIS", "POLES", "SHAPE", "10"])
pt.setData(0, DL._TYPE_ROLE, "ST_POINT")
pg = QTreeWidgetItem(["GIS", "PARCELS", "SHAPE", "10"])
pg.setData(0, DL._TYPE_ROLE, "ST_MULTIPOLYGON")
dlg.tree.addTopLevelItem(pt)
dlg.tree.addTopLevelItem(pg)
dlg.tree.clearSelection()
pt.setSelected(True)
QgsApplication.processEvents()
vis_pt = dlg.geom_as.isVisible() or dlg.lbl_geom_as.isVisible()
pg.setSelected(True)
QgsApplication.processEvents()
vis_both = dlg.geom_as.isVisible() and dlg.lbl_geom_as.isVisible()
dlg.tree.clearSelection()
QgsApplication.processEvents()
vis_none = dlg.geom_as.isVisible()
dlg.geom_as.setCurrentIndex(1)
pt_uri = QgsDataSourceUri(dlg._layer_uri(pt))
dlg.geom_as.setCurrentIndex(0)
check("'Polygons as' shown only when a selected table can hold polygons (point table: hidden, not applied)",
      not vis_pt and vis_both and not vis_none and not pt_uri.hasParam("stgeomas"),
      "point %s, point+polygon %s, none %s" % (vis_pt, vis_both, vis_none))
dlg.tree.takeTopLevelItem(dlg.tree.indexOfTopLevelItem(pt))
dlg.tree.takeTopLevelItem(dlg.tree.indexOfTopLevelItem(pg))
it.setSelected(True)
check("Scheme tab: rows high enough for capitals (text height + 10 px), small side padding",
      dlg.sch_grid.verticalHeader().defaultSectionSize() == dlg.sch_grid.fontMetrics().height() + 10
      and "padding: 0px 3px" in dlg.dom_grid.styleSheet())

# general settings apply at once to every ST Geometry layer of the project
from qgis.core import QgsProject
QgsProject.instance().addMapLayer(ref)
reps = []
ref.repaintRequested.connect(lambda *a: reps.append(1))
dlg.parallel.setValue(3)
dlg.scan_pct.setValue(25)
t0 = __import__("time").time()
while not reps and __import__("time").time() - t0 < 3:
    QgsApplication.processEvents()
srcf = P.StFeatureSource(ref.dataProvider())
check("general settings: saved, used by existing layers, layers redrawn",
      B.parallel_degree() == 3 and B.scan_percent() == 25 and srcf.parallel == 3 and srcf.scan_pct == 25 and bool(reps),
      "parallel %d scan %s repaints %d" % (srcf.parallel, srcf.scan_pct, len(reps)))
check("plain-scan threshold in % of the table (min 50,000 rows)",
      B.scan_threshold(0, 1000000, 25) == 250000 and B.scan_threshold(0, 1000, 25) == 50000)
QgsProject.instance().removeMapLayer(ref.id())
ref = QgsVectorLayer("stcfg='X' table=\"GIS\".\"BLDG\" (SHAPE) stcalcext='1'", "ref", "stgeometry")

# new layers: fixed options always set, load-time options from the Layers tab
dlg.chk_2d.setChecked(False)
u = QgsDataSourceUri(dlg._layer_uri(it))
check("new layer source: EVW, domains and exact extent always; 2D as chosen; no arcs",
      u.param("stevw") == "1" and u.param("stdomains") == "1" and u.param("stcalcext") == "1"
      and not u.hasParam("starcs") and not u.hasParam("stforce2d") and not u.hasParam("stdesc"), u.uri(False))
dlg.chk_2d.setChecked(True)
old = QgsVectorLayer("stcfg='X' table=\"GIS\".\"BLDG\" (SHAPE) starcs='curves' stcurve='ok;-1'", "old", "stgeometry")
check("layer saved by an older version with arcs: Esri's shape, arcs settings dropped from the source",
      old.isValid() and not P.QgsWkbTypes.isCurvedType(old.wkbType())
      and not QgsDataSourceUri(old.dataProvider().dataSourceUri()).hasParam("starcs"), old.dataProvider().dataSourceUri()[-80:])
nl = dlg._make_layer(it)
evw = str(getattr(nl.dataProvider(), "_relation", "")).upper().endswith('_EVW"')
check("layer name: TABLE + ' EVW' exactly when read through the versioned view",
      nl.isValid() and nl.name() == ("BLDG EVW" if evw else "BLDG"), "%s (EVW %s)" % (nl.name(), evw))
_q0 = FakeConn.query


def _no_evw(self, sql, params=None, arraysize=1000):
    if "ALL_VIEWS" in " ".join(sql.split()).upper():
        return FakeRows(["C"], [(0,)])
    return _q0(self, sql, params, arraysize)


FakeConn.query = _no_evw
nl = dlg._make_layer(it)
FakeConn.query = _q0
check("table without a versioned view: plain name, read from the table", nl.isValid() and nl.name() == "BLDG"
      and not str(getattr(nl.dataProvider(), "_relation", "")).upper().endswith('_EVW"'), nl.name())

dlg.hide()
B.set_parallel_degree(1)
B.set_scan_percent(40)
dlg.apply_fastest()
check("fastest settings: general settings at their fastest values",
      B.parallel_degree() == B.FAST["parallel"]
      and B.scan_percent() == 10 and dlg.scan_pct.value() == 10 and dlg.parallel.value() == B.FAST["parallel"],
      "parallel %d" % B.parallel_degree())

# --- fixed defaults: values saved by older versions (driver, decoder, timing ...) are ignored
from qgis.core import QgsSettings
for k, v in (("backend", "qsql"), ("decoder", "server"), ("timing", "1"), ("index_max_rows", "5000"), ("curves", "curves")):
    QgsSettings().setValue("stgeometry/" + k, v)
check("fixed defaults: driver auto, local decoder, no timing log, whatever an older version saved",
      B.backend_pref() == "auto" and B.decoder_pref() == "auto" and not B.timing_enabled() and B.index_max_rows() == 0)
dlg.apply_fastest()
for k in ("overview", "overview_px", "arcs", "curve_tol"):
    QgsSettings().setValue("stgeometry/" + k, "1")
dlg.apply_fastest()
check("'Restore defaults' also removes the settings of older versions (incl. overview / arcs)",
      all(QgsSettings().value("stgeometry/" + k) is None for k in ("backend", "decoder", "timing", "index_max_rows", "curves",
                                                                   "overview", "overview_px", "arcs", "curve_tol")))

# --- any machine: a fresh profile gets the fastest values as defaults
for k in ("parallel_v12", "scan_pct"):
    QgsSettings().remove("stgeometry/" + k)
B._parallel = None
check("fresh profile: defaults == fastest settings",
      B.parallel_degree() == B.FAST["parallel"] and B.scan_percent() == 10)

# --- any machine: corrupt / odd saved values never break the plugin
for k, v in (("parallel_v12", "abc"), ("scan_pct", "lots")):
    QgsSettings().setValue("stgeometry/" + k, v)
B._parallel = None
try:
    vals = (B.parallel_degree(), B.scan_percent())
    ok = vals[0] == B.FAST["parallel"] and vals[1] == 10
except Exception as e:
    ok, vals = False, e
check("corrupt saved settings: safe fallbacks, no exception", ok, str(vals))
dlg2 = DL.AddLayerDialog(Iface())
dlg2.apply_fastest()
check("corrupt saved settings: 'Restore defaults' repairs them",
      B.parallel_degree() == B.FAST["parallel"] and B.scan_percent() == 10)


# --- the window opens on the connection used last time
_cfg, _ora = B.config_connection_names, B.oracle_connection_names
B.config_connection_names = lambda: ["Alpha", "Beta"]
B.oracle_connection_names = lambda: ["Qconn"]
QgsSettings().remove("stgeometry/last_connection")
d1 = DL.AddLayerDialog(Iface())
check("no connection used yet: first one selected", d1.conn_combo.currentData() == ("cfg", "Alpha"))
d1.conn_combo.setCurrentIndex(2)
d2 = DL.AddLayerDialog(Iface())
check("next time the window opens on the connection chosen last", tuple(d2.conn_combo.currentData()) == ("qgis", "Qconn")
      and d2.tree.topLevelItemCount() == 0, str(d2.conn_combo.currentData()))
d2.conn_combo.setCurrentIndex(1)
B.config_connection_names = lambda: ["Alpha"]          # "Beta" removed from connections.json meanwhile
d3 = DL.AddLayerDialog(Iface())
check("remembered connection no longer exists: first one selected, no error",
      tuple(d3.conn_combo.currentData()) == ("cfg", "Alpha"))
B.config_connection_names, B.oracle_connection_names = _cfg, _ora
QgsSettings().remove("stgeometry/last_connection")

# --- any machine: without python-oracledb (Qt OCI driver) parallel sessions are skipped safely
class NoThreads(FakeBackend):
    threaded = False


lyr = QgsVectorLayer("stcfg='X' table=\"GIS\".\"BLDG\" (SHAPE) stcalcext='1'", "q", "stgeometry")
P.get_backend = lambda u: NoThreads()
lq = QgsVectorLayer("stcfg='X' table=\"GIS\".\"BLDG\" (SHAPE) stcalcext='1'", "q2", "stgeometry")
srcq = P.StFeatureSource(lq.dataProvider())
nq = sum(1 for _ in lq.getFeatures())
check("no python-oracledb: parallel falls back to 1, reads all", srcq.parallel == 1 and nq == N, "%d features" % nq)
P.get_backend = lambda u: FAKE

# --- any machine: without numpy the per-row decoder gives the same geometries
from src import st_decoder as SD
geoms_np = {f.id(): f.geometry().asWkt(12) for f in lyr.getFeatures()}
SD.EsriDecoder.batch_capable = False
geoms_py = {f.id(): f.geometry().asWkt(12) for f in lyr.getFeatures()}
SD.EsriDecoder.batch_capable = True
check("no numpy: per-row decoding gives identical geometries", geoms_np == geoms_py and len(geoms_py) == N)

print("\n%d/%d passed" % (sum(res), len(res)))
app.exitQgis()
