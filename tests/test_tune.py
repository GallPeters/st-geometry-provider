"""'Tune on current map view' + 'Fastest settings' buttons, in real QGIS (off-screen GUI)."""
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
check("three tabs: Layers, General settings, Scheme",
      [dlg.tabs.tabText(i) for i in range(dlg.tabs.count())] == ["Layers", "General settings", "Scheme"])
check("Layers tab: list, add and the load-time options shown (not hidden)",
      all(w.isVisible() for w in (dlg.tree, dlg.btn_add, dlg.btn_list, dlg.chk_2d, dlg.geom_as, dlg.arcs))
      and not dlg.parallel.isVisible() and not dlg.btn_test.isVisible())
from qgis.PyQt.QtWidgets import QPushButton as _PB, QToolButton as _TB, QLabel as _LB
check("minimal: only List tables, Add, Query layer, Fastest settings, Run tests, Refresh buttons; no tool menu, no Close",
      sorted(b.text() for b in dlg.findChildren(_PB)) == ["Add", "Fastest settings", "List tables", "Query layer", "Refresh", "Run tests"]
      and not [b for b in dlg.findChildren(_TB) if b.text()] and not any(hasattr(dlg, n) for n in ("tune", "benchmark", "diagnostics")),
      str(sorted(b.text() for b in dlg.findChildren(_PB))))
from qgis.PyQt.QtWidgets import (QComboBox as _CB, QCheckBox as _CK, QSpinBox as _SB, QDoubleSpinBox as _DSB,
                                 QLineEdit as _LE, QTreeWidget as _TW, QTableWidget as _TBW)
from qgis.PyQt.QtCore import Qt as _Qt
_inputs = [w for k in (_PB, _CB, _CK, _SB, _DSB, _LE, _TW, _TBW) for w in dlg.findChildren(k)
           if not isinstance(w.parent(), (_SB, _DSB, _CB))]
_no_tip = [w.objectName() or w.__class__.__name__ + ":" + (getattr(w, "text", lambda: "")() or "") for w in _inputs
           if len(w.toolTip().strip()) < 15]
check("tooltips: every option, list and button describes itself", len(_inputs) >= 20 and not _no_tip,
      "%d widgets, missing: %s" % (len(_inputs), _no_tip))
_tr = _Qt.ItemDataRole.ToolTipRole
check("tooltips: each choice of a list, each option label and each tab",
      all(cb.itemData(i, _tr) for cb in (dlg.geom_as, dlg.arcs, dlg.curve_type) for i in range(cb.count()))
      and all(l.toolTip() for l in dlg.findChildren(_LB) if l.text().endswith(":"))
      and all(dlg.tabs.tabToolTip(i) for i in range(dlg.tabs.count())))
check("minimal: no explanation texts (every label short)",
      all(len(l.text()) <= 25 for l in dlg.findChildren(_LB) if l is not dlg.status), str([l.text() for l in dlg.findChildren(_LB) if len(l.text()) > 25 and l is not dlg.status])[:120])
check("options without a user choice are gone (driver, decoder, timing, EVW, type, domains, extent, _DESC)",
      not any(hasattr(dlg, n) for n in ("backend_combo", "dec_combo", "chk_timing", "chk_evw", "gtype", "chk_dom",
                                        "chk_ext", "chk_desc", "idx_max", "adv")))
dlg.tabs.setCurrentIndex(1)
QgsApplication.processEvents()
check("General settings tab: parallel, plain scan %, overview + px, draw arcs + tolerance, Fastest settings, Run tests",
      all(w.isVisible() for w in (dlg.parallel, dlg.scan_pct, dlg.chk_ov, dlg.ov_px, dlg.chk_arcs, dlg.curve_type,
                                  dlg.curve_val, dlg.btn_fast, dlg.btn_test)) and dlg.scan_pct.suffix().strip().startswith("%"))
dlg.tabs.setCurrentIndex(0)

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
dlg.arcs.setCurrentIndex(2)
u = QgsDataSourceUri(dlg._layer_uri(it))
check("new layer source: EVW, domains and exact extent always; arcs / 2D as chosen",
      u.param("stevw") == "1" and u.param("stdomains") == "1" and u.param("stcalcext") == "1"
      and u.param("starcs") == "segmentize" and not u.hasParam("stforce2d") and not u.hasParam("stdesc"), u.uri(False))
dlg.chk_2d.setChecked(True)
dlg.arcs.setCurrentIndex(0)
check("arcs off -> no starcs in the source", not QgsDataSourceUri(dlg._layer_uri(it)).hasParam("starcs"))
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
B.set_overview(False)
B.set_parallel_degree(1)
B.set_overview(False)
B.set_scan_percent(40)
dlg.apply_fastest()
check("fastest settings: general settings at their fastest values",
      B.parallel_degree() == B.FAST["parallel"] and B.overview_enabled() and B.overview_pixels() == 1.0
      and B.scan_percent() == 10 and dlg.scan_pct.value() == 10 and dlg.parallel.value() == B.FAST["parallel"],
      "parallel %d" % B.parallel_degree())

# --- fixed defaults: values saved by older versions (driver, decoder, timing ...) are ignored
from qgis.core import QgsSettings
for k, v in (("backend", "qsql"), ("decoder", "server"), ("timing", "1"), ("index_max_rows", "5000"), ("curves", "curves")):
    QgsSettings().setValue("stgeometry/" + k, v)
check("fixed defaults: driver auto, local decoder, no timing log, whatever an older version saved",
      B.backend_pref() == "auto" and B.decoder_pref() == "auto" and not B.timing_enabled() and B.index_max_rows() == 0
      and B.curves_mode() == "off")
dlg.apply_fastest()
check("'Fastest settings' also removes the settings of older versions",
      all(QgsSettings().value("stgeometry/" + k) is None for k in ("backend", "decoder", "timing", "index_max_rows", "curves")))

# --- any machine: a fresh profile gets the fastest values as defaults
for k in ("parallel_v12", "overview", "overview_px", "scan_pct", "arcs"):
    QgsSettings().remove("stgeometry/" + k)
B._parallel = None
check("fresh profile: defaults == fastest settings, arcs drawn",
      B.parallel_degree() == B.FAST["parallel"] and B.overview_enabled() and B.scan_percent() == 10 and B.arcs_drawn())

# --- any machine: corrupt / odd saved values never break the plugin
for k, v in (("parallel_v12", "abc"), ("overview", "maybe"), ("overview_px", "x"), ("scan_pct", "lots"), ("arcs", 7),
             ("curve_tol", "?")):
    QgsSettings().setValue("stgeometry/" + k, v)
B._parallel = None
try:
    vals = (B.parallel_degree(), B.overview_enabled(), B.overview_pixels(), B.scan_percent(), B.arcs_drawn(),
            B.curve_tolerance())
    ok = vals[0] == B.FAST["parallel"] and vals[3] == 10 and vals[2] == 1.0
except Exception as e:
    ok, vals = False, e
check("corrupt saved settings: safe fallbacks, no exception", ok, str(vals))
dlg2 = DL.AddLayerDialog(Iface())
dlg2.apply_fastest()
check("corrupt saved settings: 'Fastest settings' repairs them",
      B.parallel_degree() == B.FAST["parallel"] and B.overview_enabled() and B.scan_percent() == 10)
QgsSettings().setValue("stgeometry/arcs", "1")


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
