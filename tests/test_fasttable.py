"""Fast attribute table (2.4), in real QGIS (off-screen GUI): paging, Load all, values on demand, sorting,
filters, selection both ways, move selection to top, select all / invert - on a memory layer and on an
ST Geometry layer read through the fake Oracle of test_integration.py."""
import os
import sys
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
src = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "test_integration.py"), encoding="utf-8").read()
src = src.replace("app = QgsApplication([], False)", "app = QgsApplication([], True)")
exec(src.split("# ------------------------------------------------------------------ tests")[0])
from qgis.core import QgsFeature, QgsField, QgsPointXY, QgsEditorWidgetSetup
from qgis.gui import QgsMapCanvas, QgsMessageBar
from qgis.PyQt.QtCore import QMetaType, Qt
from qgis.PyQt.QtWidgets import QMainWindow, QApplication
from qgis.core import QgsSettings
import src.compat as C
import src.fasttable as FT

res = []


def check(n, c, i=""):
    res.append(c)
    print("%-62s %s %s" % (n, "PASS" if c else "FAIL", i))


def wait(cond, timeout=20.0):
    t = time.time()
    while time.time() - t < timeout:
        app.processEvents()
        if cond():
            return True
        time.sleep(0.005)
    return False


class Iface(object):
    def __init__(self):
        self.mw = QMainWindow()
        self.canvas = QgsMapCanvas(self.mw)
        self.bar = QgsMessageBar()
        self.copied = []
        self.forms = []

    def mapCanvas(self):
        return self.canvas

    def messageBar(self):
        return self.bar

    def mainWindow(self):
        return self.mw

    def copySelectionToClipboard(self, layer):
        self.copied.append(layer.selectedFeatureCount())

    def openFeatureForm(self, layer, f, *a):
        self.forms.append(f.id())

    def addDockWidget(self, area, dock):
        self.mw.addDockWidget(area, dock)


# ------------------------------------------------------------------ memory layer, 25,000 features
NM = 25000
mem = QgsVectorLayer("Point?crs=EPSG:4326", "mem", "memory")
pr = mem.dataProvider()
pr.addAttributes([QgsField("ID", C.make_field_type("int")), QgsField("NAME", C.make_field_type("string")),
                  QgsField("CODE", C.make_field_type("int"))])
mem.updateFields()
feats = []
for i in range(NM):
    f = QgsFeature(mem.fields())
    f.setAttributes([i, "n%05d" % ((i * 7919) % NM), None if i % 10 == 0 else i % 3])
    f.setGeometry(QgsGeometry.fromPointXY(QgsPointXY((i % 500) * 0.1, (i // 500) * 0.1)))
    feats.append(f)
pr.addFeatures(feats)
mem.setEditorWidgetSetup(2, QgsEditorWidgetSetup("ValueMap", {"map": [{"Zero": 0}, {"One": 1}, {"Two": 2}]}))
QgsProject.instance().addMapLayer(mem)
iface = Iface()
iface.canvas.setDestinationCrs(mem.crs())
iface.canvas.resize(800, 600)

QgsSettings().setValue(FT.PAGE_KEY, 1000)
t0 = time.time()
dock = FT.open_fast_table(iface, mem)
t = dock.table
check("opens at once (constructor)", time.time() - t0 < 2.0, "%.2fs" % (time.time() - t0))
check("first page only", wait(lambda: len(t.model.fids) >= 1000 and not t.loader.busy())
      and len(t.model.fids) == 1000, len(t.model.fids))
check("not complete after the first page", not t.complete)
check("title: total, filtered, selected", "Features Total: 25000, Filtered: 25000, Selected: 0" in dock.windowTitle(),
      dock.windowTitle())
# values on demand
ix = t.model.index(0, 1)
t.model.data(ix)
check("values read for the rows on screen", wait(lambda: t.model.data(ix) is not None), t.model.data(ix))
check("value map shown as description", wait(lambda: t.model.data(t.model.index(1, 2)) == "One"),
      t.model.data(t.model.index(1, 2)))
check("numbers right-aligned", bool(t.model.data(t.model.index(0, 0), Qt.ItemDataRole.TextAlignmentRole)
      & int(Qt.AlignmentFlag.AlignRight)))
check("cache holds only read blocks", len(t.model.cache) <= 2 * FT.BLOCK, len(t.model.cache))
# load next / scroll / all
t.load_more()
check("Load next: +1 page", wait(lambda: len(t.model.fids) == 2000 and not t.loader.busy()), len(t.model.fids))
t.page.setValue(500)
t.model.fetchMore()
check("scroll to the end: +1 page (500)", wait(lambda: len(t.model.fids) == 2500 and not t.loader.busy()),
      len(t.model.fids))
t.load_all()
check("Load all", wait(lambda: t.complete) and len(t.model.fids) == NM and len(set(t.model.fids)) == NM,
      len(t.model.fids))
row = 24000
t.model.data(t.model.index(row, 0))
check("values far down", wait(lambda: t.model.data(t.model.index(row, 0)) is not None))
v = t.model.data(t.model.index(row, 0))
check("row value = its feature", int(v.replace(",", "")) == mem.getFeature(t.model.fids[row])["ID"], v)

# selection: table -> layer
t.view.selectRow(5)
check("table row selects the feature", mem.selectedFeatureIds() == [t.model.fids[5]], mem.selectedFeatureIds())
# layer -> table
mem.selectByIds([t.model.fids[7], t.model.fids[9]])
check("layer selection shown in the table", t._selected_rows() == [7, 9], t._selected_rows())
check("title selected count", "Selected: 2" in dock.windowTitle())
# move to top
t.a_top.setChecked(True)
t.toggle_top(True)
check("move selection to top", set(t.model.fids[:2]) == set(mem.selectedFeatureIds()) and t._selected_rows() == [0, 1],
      t._selected_rows())
t.a_top.setChecked(False)
t.toggle_top(False)
wait(lambda: t.complete is False or len(t.model.fids) >= 1000)
# invert / select all / deselect
t.page.setValue(1000)
t.reload()
wait(lambda: len(t.model.fids) >= 1000 and not t.loader.busy())
mem.selectByIds([1, 2, 3])
t.invert_selection()
check("invert (reads all ids first)", wait(lambda: mem.selectedFeatureCount() == NM - 3), mem.selectedFeatureCount())
t.deselect_all()
check("deselect all", mem.selectedFeatureCount() == 0)
t.select_all()
check("select all", wait(lambda: mem.selectedFeatureCount() == NM), mem.selectedFeatureCount())
t.copy_selected()
check("copy: QGIS clipboard of the selection", iface.copied == [NM], iface.copied)
mem.removeSelection()

# filters
t.set_mode(FT.MODE_SELECTED)
check("show selected, none selected: empty and complete", t.complete and not t.model.fids)
mem.selectByIds([3, 4, 5])
check("show selected follows the map selection", wait(lambda: t.complete and sorted(t.model.fids) == [3, 4, 5]),
      t.model.fids[:10])
mem.removeSelection()
t.set_expression('"ID" < 1500')
check("expression filter: first page", wait(lambda: len(t.model.fids) == 1000 and not t.loader.busy()))
t.load_all()
check("expression filter: all", wait(lambda: t.complete) and len(t.model.fids) == 1500, len(t.model.fids))
check("title filtered count", "Filtered: 1500" in dock.windowTitle(), dock.windowTitle())
t.set_field_filter(1)
t.filter_edit.setText("n0000")
t._apply_filter_text()
check("field filter (text contains)", wait(lambda: t.complete) and len(t.model.fids) == 10, len(t.model.fids))
t.set_field_filter(2)
t.filter_edit.setText("tw")
t._apply_filter_text()
check("field filter on value map: description", t.expression.startswith('"CODE" IN (2)'), t.expression)
exp_two = sum(1 for i in range(NM) if i % 10 and i % 3 == 2)
t.load_all()
check("field filter on value map: rows", wait(lambda: t.complete) and len(t.model.fids) == exp_two, len(t.model.fids))
iface.canvas.setExtent(QgsRectangle(0, 0, 4.95, 0.95))
t.set_mode(FT.MODE_VISIBLE)
t.load_all()


def in_view():
    r = iface.canvas.extent()
    return sum(1 for _ in mem.getFeatures(QgsFeatureRequest().setFilterRect(r)))


check("visible on map", wait(lambda: t.complete) and len(t.model.fids) == in_view(), (len(t.model.fids), in_view()))
iface.canvas.setExtent(QgsRectangle(0, 0, 4.95, 3.95))
check("visible on map follows the map", wait(lambda: len(t.model.fids) == min(1000, in_view()) and not t.loader.busy()),
      len(t.model.fids))
t.set_mode(FT.MODE_ALL)

# sort
t.sort_by(1, False)
check("sort: all ids, in order", wait(lambda: t.sorter is None and t.complete) and len(t.model.fids) == NM)
names = [mem.getFeature(f)["NAME"] for f in t.model.fids[:50]]
check("sort ascending", names == sorted(names) and names[0] == "n00000", names[:3])
t.sort_by(2, True)
wait(lambda: t.sorter is None and t.complete)
codes = [mem.getFeature(f)["CODE"] for f in t.model.fids]
nn = [c for c in codes if c is not None and not FT._is_null(c)]
check("sort descending, NULLs last", nn == sorted(nn, reverse=True) and all(FT._is_null(c) for c in codes[len(nn):]),
      (codes[:3], codes[-3:]))
t.sort_by(None, False)
check("clear sort: back to paging", wait(lambda: len(t.model.fids) == 1000 and not t.complete))

# subset string / stop / close
mem.setSubsetString('"ID" >= 24900')
check("layer filter change reloads", wait(lambda: t.complete and len(t.model.fids) == 100), len(t.model.fids))
mem.setSubsetString("")
wait(lambda: len(t.model.fids) == 1000)
t.load_all()
t.stop_loading()
wait(lambda: not t.loader.busy())
check("stop keeps what was read", not t.complete and 1000 <= len(t.model.fids) <= NM, len(t.model.fids))
t.open_form(t.model.fids[0])
check("open form", iface.forms == [t.model.fids[0]])
t._copy_rows([0, 1])
clip = QApplication.clipboard().text().splitlines()
check("copy rows as text: header + rows", len(clip) == 3 and clip[0].split("\t") == ["ID", "NAME", "CODE"], clip[:1])
dock.close()
check("close stops the threads", wait(lambda: all(x.isFinished() for x in FT._ALIVE)))

# ------------------------------------------------------------------ ST Geometry layer (fake Oracle)
P.register_provider()
st = QgsVectorLayer("stcfg='X' table=\"GIS\".\"BLDG\" (SHAPE)", "bldg", "stgeometry")
check("st layer valid", st.isValid())
QgsProject.instance().addMapLayer(st)
del SQL_LOG[:]
d2 = FT.open_fast_table(iface, st)
t2 = d2.table
t2.page.setValue(100)
t2.reload()
check("st: first page", wait(lambda: len(t2.model.fids) >= 100 and not t2.loader.busy()), len(t2.model.fids))
idq = [q for q in SQL_LOG if q.upper().startswith("SELECT T.\"OBJECTID\" FROM")]
check("st: id read selects only the key (no shape, no columns)", bool(idq), SQL_LOG[-3:])
check("st: no geometry read anywhere", not any("ST_ASBINARY" in q.upper() or ".POINTS" in q.upper() for q in SQL_LOG))
t2.model.data(t2.model.index(0, 0))
check("st: values by id block", wait(lambda: t2.model.data(t2.model.index(0, 0)) is not None)
      and any('"OBJECTID" IN (' in q for q in SQL_LOG))
t2.load_all()
check("st: load all", wait(lambda: t2.complete) and len(t2.model.fids) == st.featureCount(), len(t2.model.fids))
t2.set_expression('"HEIGHT" > 20')
t2.load_all()
exp = sum(1 for r in ROWS if r["height"] > 20)
check("st: expression filter sent to Oracle", wait(lambda: t2.complete) and len(t2.model.fids) == exp
      and any('"HEIGHT" >' in q for q in SQL_LOG), (len(t2.model.fids), exp))
d2.close()
wait(lambda: all(x.isFinished() for x in FT._ALIVE))

print("\n%d/%d passed" % (sum(res), len(res)))
