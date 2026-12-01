# -*- coding: utf-8 -*-
"""'Add ST_Geometry layer' dialog."""

import time
import traceback

from qgis.core import QgsDataSourceUri, QgsVectorLayer, QgsProject
from qgis.PyQt.QtCore import Qt, QTimer
from qgis.PyQt.QtGui import QColor
from qgis.PyQt.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QGridLayout, QComboBox, QPushButton, QLineEdit,
                                 QTreeWidget, QTreeWidgetItem, QCheckBox, QLabel, QMessageBox, QAbstractItemView,
                                 QApplication, QPlainTextEdit, QSpinBox, QDoubleSpinBox, QTabWidget, QWidget,
                                 QGroupBox, QSplitter, QTableWidget, QTableWidgetItem)

from . import compat as C
from . import backend as B
from .provider import PROVIDER_KEY, LAST_ERRORS

LIST_SQL = """
SELECT c.owner, c.table_name, c.column_name, t.num_rows
FROM all_tab_columns c
JOIN all_tables t ON t.owner = c.owner AND t.table_name = c.table_name
WHERE c.data_type = 'ST_GEOMETRY'
  AND c.owner NOT IN ('SDE', 'SYS', 'SYSTEM', 'MDSYS')
  AND NOT REGEXP_LIKE(c.table_name, '^[AD][0-9]+$')
ORDER BY c.owner, c.table_name
"""

def repaint_layers():
    """Redraw every ST Geometry layer of the project (a general setting changed)."""
    for lyr in QgsProject.instance().mapLayers().values():
        try:
            if lyr.providerType() == PROVIDER_KEY:
                lyr.triggerRepaint()
        except Exception:
            pass


def self_cols_name(d, fields):
    """Name of the raw field a description field was built from."""
    return fields.at(d.src).name()


class _Busy(object):
    def __enter__(self):
        QApplication.setOverrideCursor(C.qenum(Qt, "CursorShape", "WaitCursor"))

    def __exit__(self, *a):
        QApplication.restoreOverrideCursor()


def _exec(dlg):
    f = getattr(dlg, "exec", None) or getattr(dlg, "exec_")
    return f()


def show_text(parent, title, text):
    d = QDialog(parent)
    d.setWindowTitle(title)
    d.resize(760, 420)
    lay = QVBoxLayout(d)
    ed = QPlainTextEdit(d)
    ed.setReadOnly(True)
    ed.setPlainText(text)
    lay.addWidget(ed)
    b = QPushButton("Close", d)
    b.clicked.connect(d.accept)
    lay.addWidget(b)
    _exec(d)


QUERY_TIP = ("Oracle SQL, like a QGIS query layer: the layer has exactly the columns and records it returns. "
             "Return the table's key (e.g. OBJECTID) or the table columns to join on (e.g. one row per NAME, "
             "fastest); joins and spatial tests work, e.g. WHERE sde.st_intersects(b.SHAPE, s.SHAPE) = 1. A computed "
             "shape (sde.st_buffer, st_intersection...) is drawn too. t.SHAPE.len / t.SHAPE.area: length / area "
             "Esri stores with each shape, in layer units. Replace NAME with your column.")


def ask_sql(parent, title, sql, ok_text, ok_tip, catalog=None):
    """SQL editor for a query layer (auto-complete from the connection) -> the SQL, or None when cancelled."""
    from .sqledit import SqlEdit
    d = QDialog(parent)
    d.setWindowTitle(title)
    d.resize(680, 300)
    lay = QVBoxLayout(d)
    ed = SqlEdit(d, catalog)
    ed.setPlainText(sql)
    ed.setToolTip(QUERY_TIP + " Ctrl+Space: suggestions (tables, columns after t., functions after sde.).")
    lay.addWidget(ed)
    row = QHBoxLayout()
    row.addStretch(1)
    ok = QPushButton(ok_text, d)
    ok.setToolTip(ok_tip)
    ok.setDefault(True)
    cancel = QPushButton("Cancel", d)
    cancel.setToolTip("Close without changes.")
    ok.clicked.connect(d.accept)
    cancel.clicked.connect(d.reject)
    row.addWidget(ok)
    row.addWidget(cancel)
    lay.addLayout(row)
    if not _exec(d):
        return None
    return ed.toPlainText()


def edit_query(layer, parent=None):
    """Layer menu > Edit query...: change the SQL of a query layer in place (style and name kept)."""
    from qgis.core import QgsDataProvider
    from . import queryfields as QF
    u = QgsDataSourceUri(layer.source())
    if not u.hasParam("stquery"):
        return False
    old_source = layer.source()
    sql = QF.decode(u.param("stquery"))
    catalog = None
    try:
        from .sqledit import Catalog
        catalog = Catalog(B.get_backend(u), u.schema().strip('"'), u.table().strip('"'))
    except Exception:
        pass
    while True:
        sql = ask_sql(parent, "Edit query - %s" % layer.name(), sql, "Update", "Run this SQL for the layer.", catalog)
        if sql is None:
            return False
        u = QgsDataSourceUri(old_source)
        u.removeParam("stquery")
        u.setParam("stquery", QF.encode(sql))
        with _Busy():
            layer.setDataSource(u.uri(False), layer.name(), PROVIDER_KEY, QgsDataProvider.ProviderOptions())
        if layer.isValid():
            from .valuemaps import apply_value_maps
            apply_value_maps(layer)
            layer.triggerRepaint()
            return True
        err = LAST_ERRORS.get("%s.%s" % (u.schema().strip('"'), u.table().strip('"')), "invalid SQL")
        with _Busy():
            layer.setDataSource(old_source, layer.name(), PROVIDER_KEY, QgsDataProvider.ProviderOptions())
        QMessageBox.warning(parent, "Edit query", err)


class AddLayerDialog(QDialog):
    """Three tabs: Layers (list + add, with the options fixed when a layer is added), General settings
    (applied at once to every ST Geometry layer in the project) and Scheme (feature classes, fields,
    subtypes and domains of the geodatabase)."""

    def __init__(self, iface, parent=None):
        super().__init__(parent)
        self.iface = iface
        self._buddies = []
        self.setWindowTitle("ST Geometry Provider")
        self.resize(900, 620)
        lay = QVBoxLayout(self)

        row = QHBoxLayout()
        row.addWidget(self._label("Connection:", "conn_combo"))
        self.conn_combo = QComboBox()
        row.addWidget(self.conn_combo, 1)
        lay.addLayout(row)

        self._repaint_timer = QTimer(self)
        self._repaint_timer.setSingleShot(True)
        self._repaint_timer.setInterval(300)
        self._repaint_timer.timeout.connect(repaint_layers)

        self.tabs = QTabWidget()
        lay.addWidget(self.tabs, 1)
        self.tabs.addTab(self._layers_tab(), "Layers")
        self.tabs.addTab(self._general_tab(), "General settings")
        self.tabs.addTab(self._scheme_tab(), "Scheme")

        self.status = QLabel("")
        self.status.setWordWrap(True)
        lay.addWidget(self.status)

        for n in B.config_connection_names():
            self.conn_combo.addItem("%s   [connections.json]" % n, ("cfg", n))
        for n in B.oracle_connection_names():
            self.conn_combo.addItem(n, ("qgis", n))
        if self.conn_combo.count() == 0:
            self.status.setText("No connections (connections.json or Browser > Oracle).")
        self._select_last_connection()
        self.conn_combo.currentIndexChanged.connect(self._conn_changed)
        self.tabs.currentChanged.connect(self._tab_changed)
        self._set_tooltips()

    TIPS = {
        "conn_combo": "Oracle connection: from connections.json or from QGIS (Browser > Oracle).",
        "search": "Filter the table list by owner or table name.",
        "btn_list": "List the ST_GEOMETRY tables of this connection (limited to the schemas in connections.json).",
        "tree": "Tables with an ST_GEOMETRY column. Select one or more; double-click adds a table.",
        "chk_2d": "Load without Z / M values: smaller and faster. Fixed for the layer once it is added.",
        "geom_as": "Polygon tables only: load as polygons, as their boundaries (lines) or as one point each "
                   "(inside the polygon). Fixed for the layer once it is added.",
        "arcs": "True curves (arcs): Off = ArcGIS densified shape (fastest); On = read the arcs, segmented by QGIS "
                "or by the plugin (tolerance in General settings). Fixed for the layer once it is added.",
        "btn_add": "Add the selected tables to the map, with the options above.",
        "btn_query": "Add the selected table with extra columns from your own SQL (e.g. the total length of all "
                     "roads with the same name). The SQL runs once when the layer loads.",
        "parallel": "Oracle sessions used together for one big map read (1 = a single session). "
                    "Applies at once to every ST Geometry layer.",
        "scan_pct": "When the map view holds more than this share of a table's rows, the table is scanned instead "
                    "of using the spatial index (10 % is the measured break-even).",
        "chk_ov": "Map drawing only: features smaller than the given pixel size are drawn as pixel squares, without "
                  "fetching their geometry. Identify, selection and export stay exact.",
        "ov_px": "Size in screen pixels below which a feature is drawn as a pixel square (fast overview).",
        "chk_arcs": "Draw the arcs of layers added with Arcs on. Off = ArcGIS densified shape for every layer.",
        "curve_type": "How arcs are cut into segments for layers added with 'On (plugin segments)'.",
        "curve_val": "Segment tolerance: max angle in degrees, or max distance from the arc in metres.",
        "btn_fast": "Set parallel sessions, plain scan and fast overview to the fastest values (arcs unchanged).",
        "btn_test": "Check the table selected in the Layers tab on the database and report any problem. "
                    "Select features on the map first to check where they are drawn.",
        "sch_search": "Filter feature classes, tables and domains by name.",
        "btn_sch_refresh": "Read the geodatabase scheme from the database again.",
        "sch_items": "Feature classes, tables and domains. Click one to see its details.",
        "sch_grid": "Fields (rows) x subtypes (columns): the domain of each field in each subtype. "
                    "Click a domain to see its values.",
        "dom_grid": "Values of the selected domain.",
    }
    ITEM_TIPS = {
        "geom_as": ["Load polygons as they are stored.", "Load the polygon boundaries (all rings) as lines.",
                    "Load one point per polygon (centroid, kept inside the polygon)."],
        "arcs": ["ArcGIS densified shape (fastest).", "Read the arcs; QGIS segments them when drawing.",
                 "Read the arcs; the plugin segments them (tolerance in General settings)."],
        "curve_type": ["Max angle between segments, in degrees.", "Max distance between arc and segments, in metres."],
    }

    def _set_tooltips(self):
        """A short description on every option and button (and on the label next to it)."""
        role = C.qenum(Qt, "ItemDataRole", "ToolTipRole")
        for name, tip in self.TIPS.items():
            getattr(self, name).setToolTip(tip)
        for name, tips in self.ITEM_TIPS.items():
            cb = getattr(self, name)
            for i, t in enumerate(tips[:cb.count()]):
                cb.setItemData(i, t, role)
        for lbl, name in self._buddies:
            lbl.setToolTip(self.TIPS[name])
        for i, t in enumerate(("Add tables to the map.", "Settings applied at once to every ST Geometry layer.",
                               "The geodatabase in ArcGIS terms: feature classes, tables, subtypes and domains.")):
            self.tabs.setTabToolTip(i, t)

    def _label(self, text, name):
        """Label of an option: shows the option's tooltip too."""
        lbl = QLabel(text)
        self._buddies.append((lbl, name))
        return lbl

    # ------------------------------------------------------------------ tab 1: layers
    def _layers_tab(self):
        w = QWidget()
        lay = QVBoxLayout(w)
        row = QHBoxLayout()
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search")
        row.addWidget(self.search, 1)
        self.btn_list = QPushButton("List tables")
        row.addWidget(self.btn_list)
        lay.addLayout(row)

        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["Owner", "Table", "Geometry column", "Rows (stats)"])
        self.tree.setSelectionMode(C.qenum(QAbstractItemView, "SelectionMode", "ExtendedSelection"))
        self.tree.setRootIsDecorated(False)
        self.tree.setSortingEnabled(True)
        lay.addWidget(self.tree, 1)

        box = QGroupBox("New layers")
        grid = QGridLayout(box)
        self.chk_2d = QCheckBox("Force 2D")
        self.chk_2d.setChecked(True)                    # fastest: smaller geometries, no Z verification needed
        grid.addWidget(self.chk_2d, 0, 0, 1, 2)
        self.geom_as = QComboBox()
        for v, t in (("", "Polygons"), ("boundary", "Lines"), ("point", "Points")):
            self.geom_as.addItem(t, v)
        grid.addWidget(self._label("Polygons as:", "geom_as"), 1, 0)
        grid.addWidget(self.geom_as, 1, 1)
        self.arcs = QComboBox()
        self.arcs.addItem("Off", "off")
        self.arcs.addItem("On (QGIS segments)", "curves")
        self.arcs.addItem("On (plugin segments)", "segmentize")
        grid.addWidget(self._label("Arcs:", "arcs"), 2, 0)
        grid.addWidget(self.arcs, 2, 1)
        grid.setColumnStretch(1, 1)
        lay.addWidget(box)
        btns = QHBoxLayout()
        self.btn_add = QPushButton("Add")
        self.btn_add.setDefault(True)
        self.btn_query = QPushButton("Query layer")
        btns.addStretch(1)
        btns.addWidget(self.btn_query)
        btns.addWidget(self.btn_add)
        lay.addLayout(btns)

        self.btn_list.clicked.connect(self.list_tables)
        self.btn_add.clicked.connect(self.add_layers)
        self.btn_query.clicked.connect(self.query_layer)
        self.search.textChanged.connect(self.apply_filter)
        self.tree.itemDoubleClicked.connect(lambda *a: self.add_layers())
        return w

    # ------------------------------------------------------------------ tab 2: general settings
    def _general_tab(self):
        w = QWidget()
        lay = QVBoxLayout(w)
        grid = QGridLayout()
        self.parallel = QSpinBox()
        self.parallel.setRange(1, 16)
        self.parallel.setValue(B.parallel_degree())
        grid.addWidget(self._label("Parallel sessions:", "parallel"), 0, 0)
        grid.addWidget(self.parallel, 0, 1)
        self.scan_pct = QSpinBox()
        self.scan_pct.setRange(1, 100)
        self.scan_pct.setSuffix(" %")
        self.scan_pct.setValue(int(round(B.scan_percent())))
        grid.addWidget(self._label("Plain scan above:", "scan_pct"), 1, 0)
        grid.addWidget(self.scan_pct, 1, 1)
        self.chk_ov = QCheckBox("Fast overview below")
        self.chk_ov.setChecked(B.overview_enabled())
        self.ov_px = QDoubleSpinBox()
        self.ov_px.setRange(0.5, 10.0)
        self.ov_px.setSingleStep(0.5)
        self.ov_px.setDecimals(1)
        self.ov_px.setSuffix(" px")
        self.ov_px.setValue(B.overview_pixels())
        self.ov_px.setEnabled(self.chk_ov.isChecked())
        grid.addWidget(self.chk_ov, 2, 0)
        grid.addWidget(self.ov_px, 2, 1)
        self.chk_arcs = QCheckBox("Draw arcs")
        self.chk_arcs.setChecked(B.arcs_drawn())
        grid.addWidget(self.chk_arcs, 3, 0, 1, 3)
        ctype, cval = B.curve_tolerance()
        self.curve_type = QComboBox()
        self.curve_type.addItem("max angle (deg)", "angle")
        self.curve_type.addItem("max distance (m)", "distance")
        self.curve_type.setCurrentIndex(0 if ctype == "angle" else 1)
        self.curve_val = QDoubleSpinBox()
        self.curve_val.setDecimals(3)
        self.curve_val.setRange(0.001, 90.0)
        self.curve_val.setValue(cval)
        grid.addWidget(self._label("Arc segments:", "curve_type"), 4, 0)
        grid.addWidget(self.curve_type, 4, 1)
        grid.addWidget(self.curve_val, 4, 2)
        grid.setColumnStretch(3, 1)
        lay.addLayout(grid)
        lay.addStretch(1)
        btns = QHBoxLayout()
        self.btn_fast = QPushButton("Fastest settings")
        self.btn_test = QPushButton("Run tests")
        btns.addWidget(self.btn_fast)
        btns.addWidget(self.btn_test)
        btns.addStretch(1)
        lay.addLayout(btns)

        def _arcs_ui(*_):
            self.curve_type.setEnabled(self.chk_arcs.isChecked())
            self.curve_val.setEnabled(self.chk_arcs.isChecked())
        _arcs_ui()
        self.parallel.valueChanged.connect(lambda v: (B.set_parallel_degree(v), self._changed()))
        self.scan_pct.valueChanged.connect(lambda v: (B.set_scan_percent(v), self._changed()))
        self.chk_ov.toggled.connect(lambda on: (B.set_overview(on), self.ov_px.setEnabled(on), self._changed()))
        self.ov_px.valueChanged.connect(lambda v: (B.set_overview_pixels(v), self._changed()))
        self.chk_arcs.toggled.connect(lambda on: (B.set_arcs_drawn(on), _arcs_ui(), self._changed()))
        self.curve_type.currentIndexChanged.connect(
            lambda *_: (B.set_curve_tolerance(self.curve_type.currentData(), self.curve_val.value()), self._changed()))
        self.curve_val.valueChanged.connect(
            lambda v: (B.set_curve_tolerance(self.curve_type.currentData(), v), self._changed()))
        self.btn_fast.clicked.connect(self.apply_fastest)
        self.btn_test.clicked.connect(self.run_tests)
        return w

    def _changed(self):
        """A general setting changed: redraw every ST Geometry layer (once, after the last change)."""
        self._repaint_timer.start()

    # ------------------------------------------------------------------ tab 3: scheme
    def _scheme_tab(self):
        w = QWidget()
        lay = QVBoxLayout(w)
        row = QHBoxLayout()
        self.sch_search = QLineEdit()
        self.sch_search.setPlaceholderText("Search")
        row.addWidget(self.sch_search, 1)
        self.btn_sch_refresh = QPushButton("Refresh")
        row.addWidget(self.btn_sch_refresh)
        lay.addLayout(row)
        split = QSplitter(C.qenum(Qt, "Orientation", "Horizontal"))
        self.sch_items = QTreeWidget()
        self.sch_items.setHeaderLabels(["Geodatabase"])
        self.sch_items.setRootIsDecorated(True)
        split.addWidget(self.sch_items)
        right = QSplitter(C.qenum(Qt, "Orientation", "Vertical"))
        top = QWidget()
        tl = QVBoxLayout(top)
        tl.setContentsMargins(0, 0, 0, 0)
        self.sch_title = QLabel("")
        self.sch_title.setWordWrap(True)
        tl.addWidget(self.sch_title)
        self.sch_grid = QTableWidget()
        self.sch_grid.setEditTriggers(C.qenum(QAbstractItemView, "EditTrigger", "NoEditTriggers"))
        tl.addWidget(self.sch_grid, 1)
        right.addWidget(top)
        bottom = QWidget()
        bl = QVBoxLayout(bottom)
        bl.setContentsMargins(0, 0, 0, 0)
        self.dom_title = QLabel("")
        self.dom_title.setWordWrap(True)
        bl.addWidget(self.dom_title)
        self.dom_grid = QTableWidget()
        self.dom_grid.setEditTriggers(C.qenum(QAbstractItemView, "EditTrigger", "NoEditTriggers"))
        self.dom_grid.verticalHeader().setVisible(False)
        bl.addWidget(self.dom_grid, 1)
        right.addWidget(bottom)
        right.setStretchFactor(0, 3)
        right.setStretchFactor(1, 2)
        split.addWidget(right)
        split.setStretchFactor(0, 1)
        split.setStretchFactor(1, 3)
        lay.addWidget(split, 1)
        self._sch_shown = None          # (connection, generation) of the list shown
        self.sch_search.textChanged.connect(self._sch_filter)
        self.btn_sch_refresh.clicked.connect(lambda: self.load_scheme(force=True))
        self.sch_items.currentItemChanged.connect(lambda cur, prev: self._sch_open(cur))
        self.sch_grid.cellClicked.connect(self._sch_cell)
        return w

    def _tab_changed(self, i):
        if i == 2:
            self.load_scheme()

    _LAST_CONN = "stgeometry/last_connection"

    def _select_last_connection(self):
        """Open on the connection used last time (if it still exists), else the first one."""
        try:
            from qgis.core import QgsSettings
            last = str(QgsSettings().value(self._LAST_CONN, "") or "")
        except Exception:
            last = ""
        if "\t" not in last:
            return
        kind, name = last.split("\t", 1)
        for i in range(self.conn_combo.count()):
            d = self.conn_combo.itemData(i)
            if isinstance(d, (tuple, list)) and len(d) == 2 and d[0] == kind and d[1] == name:
                self.conn_combo.setCurrentIndex(i)
                return

    def _remember_connection(self):
        try:
            from qgis.core import QgsSettings
            kind, name = self._conn()
            QgsSettings().setValue(self._LAST_CONN, "%s\t%s" % (kind, name))
        except Exception:
            pass

    def _conn_changed(self, *_):
        self._remember_connection()
        self.tree.clear()
        if self.tabs.currentIndex() == 2:
            self.load_scheme()

    def _sch_conn(self):
        be = B.get_backend(self._conn_uri())
        return be, id(be)

    def _sch_read(self, fn):
        be, cid = self._sch_conn()
        conn = be.acquire()
        try:
            return fn(conn, cid)
        finally:
            conn.close()

    def load_scheme(self, force=False):
        """Fill the item list (again when a project was opened since, or on Refresh)."""
        from . import schema as S
        if not self.conn_combo.currentText():
            return
        if force:
            S.clear()
        state = (self.conn_combo.currentText(), S.GENERATION[0])
        if state == self._sch_shown:
            return
        self.sch_items.clear()
        for g in (self.sch_grid, self.dom_grid):
            g.clear()
            g.setRowCount(0)
            g.setColumnCount(0)
        self.dom_title.setText("")
        try:
            with _Busy():
                # the same tables as 'List tables' (connections.json schemas), and the domains they use
                items = self._sch_read(lambda conn, cid: S.list_items(
                    conn, cid, set(("%s.%s" % (r[0], r[1])).upper() for r in self._table_rows(conn))))
        except Exception as e:
            C.log("Scheme not readable: %s\n%s" % (e, traceback.format_exc()), "warning")
            self.status.setText("Scheme not readable: %s" % e)
            return
        groups = {}
        role = C.qenum(Qt, "ItemDataRole", "UserRole")
        for folder in ("Feature Classes", "Tables", "Domains"):
            g = QTreeWidgetItem([folder])
            f = g.font(0)
            f.setBold(True)
            g.setFont(0, f)
            self.sch_items.addTopLevelItem(g)
            groups[folder] = g
        for name, kind in items:
            folder = ("Domains" if S.is_domain(kind) else "Tables" if kind == S.KIND_TABLE else "Feature Classes")
            it = QTreeWidgetItem([name])
            it.setData(0, role, kind)
            it.setToolTip(0, "%s - %s" % (name, kind))
            groups[folder].addChild(it)
        n = {}
        for folder, g in groups.items():
            n[folder] = g.childCount()
            g.setText(0, "%s (%d)" % (folder, g.childCount()))
            g.setExpanded(True)
            g.setHidden(g.childCount() == 0)
        self.sch_items.resizeColumnToContents(0)
        self._sch_shown = state
        self.status.setText("Scheme: %s." % ", ".join("%d %s" % (v, k) for k, v in n.items()))
        self._sch_filter()

    def _sch_filter(self, *_):
        txt = self.sch_search.text().strip().upper()
        for i in range(self.sch_items.topLevelItemCount()):
            g = self.sch_items.topLevelItem(i)
            shown = 0
            for k in range(g.childCount()):
                it = g.child(k)
                it.setHidden(bool(txt) and txt not in it.text(0).upper())
                shown += 0 if it.isHidden() else 1
            g.setHidden(shown == 0)

    def _sch_open(self, it):
        if it is None or it.parent() is None:          # a folder (Feature Classes / Tables / Domains)
            return
        from . import schema as S
        kind = it.data(0, C.qenum(Qt, "ItemDataRole", "UserRole"))
        if S.is_domain(kind):
            self.show_domain(it.text(0))
        else:
            self.show_table(it.text(0), kind)

    def show_table(self, name, kind=""):
        from . import schema as S
        try:
            with _Busy():
                ts = self._sch_read(lambda conn, cid: S.table_scheme(conn, name, cid))
        except Exception as e:
            self.sch_title.setText("%s: %s" % (name, e))
            return
        g = self.sch_grid
        g.clear()
        cols = [(c, "%s - %s%s" % (c, n, " (Default)" if c == ts.default_subtype else "")) for c, n in ts.subtypes] \
            or [(None, "Domain")]
        g.setColumnCount(len(cols))
        g.setRowCount(len(ts.fields))
        g.setHorizontalHeaderLabels([h for _, h in cols])
        g.setVerticalHeaderLabels([f[0] for f in ts.fields])
        role = C.qenum(Qt, "ItemDataRole", "UserRole")
        for r, (fname, alias, ftype, _d) in enumerate(ts.fields):
            hdr = g.verticalHeaderItem(r)
            if hdr is not None:
                hdr.setToolTip("Field: %s%s%s" % (fname, ("\nAlias: %s" % alias) if alias else "",
                                                  ("\nField Type: %s" % ftype) if ftype else ""))
            is_sub = bool(ts.subtype_field) and fname.upper() == ts.subtype_field.upper()
            for c, (code, _h) in enumerate(cols):
                if is_sub:
                    item = QTableWidgetItem("(Subtype Field)")
                    item.setForeground(QColor("#808080"))
                else:
                    dn = ts.domain(fname, code)
                    item = QTableWidgetItem(dn)
                    if dn:
                        item.setForeground(QColor("#1a5fb4"))
                        f = item.font()
                        f.setUnderline(True)
                        item.setFont(f)
                        item.setToolTip("Domain %s - click to see its values" % dn)
                        item.setData(role, dn)
                g.setItem(r, c, item)
        g.resizeColumnsToContents()
        dflt = dict(ts.subtypes).get(ts.default_subtype)
        sub = ("Subtype Field: %s | Subtypes: %d%s" % (
            ts.subtype_field, len(ts.subtypes),
            (" | Default Subtype: %s - %s" % (ts.default_subtype, dflt)) if dflt is not None else "")
            if ts.subtypes else "No Subtypes")
        self.sch_title.setText("%s%s | Fields: %d | %s" % ((kind + " ") if kind else "", name, len(ts.fields), sub))

    def _sch_cell(self, r, c):
        it = self.sch_grid.item(r, c)
        dn = it.data(C.qenum(Qt, "ItemDataRole", "UserRole")) if it is not None else None
        if dn:
            self.show_domain(str(dn))

    def show_domain(self, name):
        from . import schema as S
        try:
            with _Busy():
                ds = self._sch_read(lambda conn, cid: S.domain_scheme(conn, name, cid))
        except Exception as e:
            self.dom_title.setText("%s: %s" % (name, e))
            return
        g = self.dom_grid
        g.clear()
        g.setColumnCount(2)
        g.setRowCount(len(ds.values))
        g.setHorizontalHeaderLabels(["Code", "Description"] if ds.kind == "coded" else ["Property", "Value"])
        for r, (a, b) in enumerate(ds.values):
            g.setItem(r, 0, QTableWidgetItem(str(a)))
            g.setItem(r, 1, QTableWidgetItem(str(b)))
        g.resizeColumnsToContents()
        parts = ["Domain: %s" % name, "Domain Type: %s" % ds.domain_type]
        if ds.description:
            parts.append("Description: %s" % ds.description)
        if ds.field_type:
            parts.append("Field Type: %s" % ds.field_type)
        if ds.split:
            parts.append("Split Policy: %s" % ds.split)
        if ds.merge:
            parts.append("Merge Policy: %s" % ds.merge)
        if ds.kind == "coded":
            parts.append("Coded Values: %d" % len(ds.values))
        self.dom_title.setText(" | ".join(parts))

    # ------------------------------------------------------------------
    def run_tests(self):
        items = self._selected()
        if not items:
            self.status.setText("Select a table in Layers first.")
            return
        it = items[0]
        from . import selftest
        with _Busy():
            try:
                res = selftest.run(self._conn_uri(), it.text(0), it.text(1), it.text(2),
                                   progress=QApplication.processEvents)
            except Exception as e:
                res = [(selftest.PROBLEM, "Run tests", "stopped: %s" % selftest.explain(e))]
                C.log(traceback.format_exc(), "critical")
        text = selftest.report(res)
        C.log("Run tests %s.%s: %s" % (it.text(0), it.text(1), text.replace("\n", " | ")))
        self.status.setText(text.splitlines()[0])
        show_text(self, "ST Geometry Provider - tests", text)

    def apply_fastest(self):
        """Fastest general settings (applied to every ST Geometry layer at once)."""
        B.reset_fast_defaults()
        F = B.FAST
        self.parallel.setValue(F["parallel"])
        self.scan_pct.setValue(int(F["scan_pct"]))
        self.chk_ov.setChecked(F["overview"])
        self.ov_px.setValue(F["overview_px"])
        self._changed()
        self.status.setText("Fastest settings applied to every ST Geometry layer.")

    def _conn(self):
        d = self.conn_combo.currentData()
        if isinstance(d, (tuple, list)) and len(d) == 2:
            return d[0], d[1]
        return "qgis", self.conn_combo.currentText()

    def _conn_uri(self):
        kind, name = self._conn()
        u = QgsDataSourceUri()
        u.setParam("stcfg" if kind == "cfg" else "stconn", name)
        return u

    def list_tables(self):
        if not self.conn_combo.currentText():
            return
        self.tree.clear()
        try:
            with _Busy():
                t0 = time.time()
                be = B.get_backend(self._conn_uri())
                conn = be.acquire()
                try:
                    rows = self._table_rows(conn)
                finally:
                    conn.close()
            self.tree.setSortingEnabled(False)
            for owner, table, col, n in rows:
                it = QTreeWidgetItem([str(owner), str(table), str(col), "" if n is None else str(n)])
                self.tree.addTopLevelItem(it)
            self.tree.setSortingEnabled(True)
            for i in range(4):
                self.tree.resizeColumnToContents(i)
            self.status.setText("%d ST_GEOMETRY tables found (%.1fs, driver: %s)." % (len(rows), time.time() - t0, be.kind))
            self.apply_filter()
        except Exception as e:
            C.log("List tables failed: %s\n%s" % (e, traceback.format_exc()), "critical")
            QMessageBox.warning(self, "ST Geometry Provider", "Cannot list tables:\n%s" % e)

    def _table_rows(self, conn):
        """(owner, table, column, rows) of the ST_GEOMETRY tables 'List tables' shows: limited to the
        "schemas" of the connection in connections.json, when it has them."""
        rows = conn.fetchall(LIST_SQL)
        kind, name = self._conn()
        if kind == "cfg":
            schemas = B.load_config().get(name, {}).get("schemas") or []
            if schemas:
                allowed = set(str(s).upper() for s in schemas)
                rows = [r for r in rows if str(r[0]).upper() in allowed]
        return rows

    def apply_filter(self, *_):
        txt = self.search.text().strip().upper()
        for i in range(self.tree.topLevelItemCount()):
            it = self.tree.topLevelItem(i)
            hay = (it.text(0) + "." + it.text(1)).upper()
            it.setHidden(bool(txt) and txt not in hay)

    def _selected(self):
        return [it for it in self.tree.selectedItems() if not it.isHidden()]

    def _layer_uri(self, it):
        """Source of a new layer: the options of the Layers tab + the fixed ones (versioned view when there
        is one, domain/subtype descriptions, exact extent - refreshed each time the project opens)."""
        u = self._conn_uri()
        u.setDataSource(it.text(0), it.text(1), it.text(2), "", "")
        if self.chk_2d.isChecked():
            u.setParam("stforce2d", "1")
        u.setParam("stevw", "1")
        u.setParam("stcalcext", "1")
        u.setParam("stdomains", "1")
        ga = self.geom_as.currentData()
        if ga:
            u.setParam("stgeomas", ga)
        arcs = self.arcs.currentData()
        if arcs and arcs != "off":
            u.setParam("starcs", arcs)
        return u.uri(False)

    @staticmethod
    def _layer_name(table, layer):
        """TABLE, + ' EVW' when read through the versioned view, + (lines)/(points) when polygons are
        loaded that way."""
        pr = layer.dataProvider()
        name = table
        if str(getattr(pr, "_relation", "")).upper().endswith('_EVW"'):
            name += " EVW"
        ga = getattr(pr, "_geom_as", "")
        if ga:
            name += " (lines)" if ga == "boundary" else " (points)"
        return name

    def _make_layer(self, it, query=None):
        uri = self._layer_uri(it)
        if query:
            from . import queryfields as QF
            u = QgsDataSourceUri(uri)
            u.setParam("stquery", QF.encode(query))
            uri = u.uri(False)
        layer = QgsVectorLayer(uri, it.text(1), PROVIDER_KEY)
        if layer.isValid():
            name = self._layer_name(it.text(1), layer) + (" query" if query else "")
            layer.setName(name)
            # re-create the layer from the provider's completed source (key, type, CRS, exact extent)
            # so the project saves it and reopening needs no detection at all
            try:
                full = layer.dataProvider().dataSourceUri()
                if full and full != layer.source():
                    l2 = QgsVectorLayer(full, name, PROVIDER_KEY)
                    if l2.isValid():
                        layer = l2
            except Exception as e:
                C.log("Could not store detected layer settings: %s" % e, "warning")
            self._apply_value_maps(layer, it)
        return layer

    def _apply_value_maps(self, layer, it):
        """Option B (also applied automatically to every ST Geometry layer added to a project)."""
        from .valuemaps import apply_value_maps
        apply_value_maps(layer)

    QUERY_TIP = QUERY_TIP

    def _query_template(self, it):
        owner, table, geom = it.text(0), it.text(1), it.text(2)
        rel = '"%s"."%s"' % (owner, table)
        try:
            conn = B.get_backend(self._conn_uri()).acquire()
            try:
                v = conn.fetchone("SELECT COUNT(*) FROM all_views WHERE owner = :o AND view_name = :v",
                                  {"o": owner, "v": table + "_EVW"})
                if v and int(v[0]):
                    rel = '"%s"."%s_EVW"' % (owner, table)
            finally:
                conn.close()
        except Exception:
            pass
        return ("SELECT t.NAME,\n       SUM(t.%s.len) AS TOTAL_LEN\nFROM %s t\nWHERE t.NAME IS NOT NULL\n"
                "GROUP BY t.NAME" % (geom, rel))

    def query_layer(self, sql=None, ask=True):
        """Query layer: the selected table's features and columns as the user's SQL returns them."""
        items = self._selected()
        if not items:
            self.status.setText("Select a table first.")
            return None
        it = items[0]
        sql = sql or self._query_template(it)
        while True:
            if ask:
                from .sqledit import Catalog
                cat = Catalog(B.get_backend(self._conn_uri()), it.text(0), it.text(1))
                sql = ask_sql(self, "Query layer - %s" % it.text(1), sql, "Add", "Add the layer defined by this SQL.", cat)
                if sql is None:
                    return None
            with _Busy():
                try:
                    layer = self._make_layer(it, query=sql)
                except Exception as e:
                    layer, err = None, str(e)
                else:
                    err = "" if layer.isValid() else LAST_ERRORS.get("%s.%s" % (it.text(0), it.text(1)), "invalid layer")
            if layer is not None and layer.isValid():
                QgsProject.instance().addMapLayer(layer)
                self.status.setText("Query layer added.")
                return layer
            self.status.setText(err.splitlines()[0][:200] if err else "Query layer failed.")
            if not ask:
                return None
            QMessageBox.warning(self, "Query layer", err)

    def add_layers(self):
        items = self._selected()
        if not items:
            self.status.setText("Select one or more tables first.")
            return
        ok, failed = 0, []
        with _Busy():
            for it in items:
                try:
                    layer = self._make_layer(it)
                    if layer.isValid():
                        QgsProject.instance().addMapLayer(layer)
                        ok += 1
                    else:
                        key = "%s.%s" % (it.text(0), it.text(1))
                        failed.append("%s: %s" % (key, LAST_ERRORS.get(key, "invalid layer (see Log Messages > ST_Geometry)")))
                except Exception as e:
                    failed.append("%s.%s: %s" % (it.text(0), it.text(1), e))
                QApplication.processEvents()
        self.status.setText("%d layer(s) added. %s" % (ok, ("%d failed." % len(failed)) if failed else ""))
        if failed:
            show_text(self, "ST Geometry Provider - failed layers", "\n".join(failed))

    # ------------------------------------------------------------------
