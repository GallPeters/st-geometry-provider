# -*- coding: utf-8 -*-
"""'Add ST_Geometry layer' dialog + diagnostics."""

import time
import traceback

from qgis.core import (QgsDataSourceUri, QgsVectorLayer, QgsProject, QgsFeatureRequest, QgsRectangle, QgsFeature)
from qgis.PyQt.QtCore import Qt, QTimer
from qgis.PyQt.QtGui import QColor
from qgis.PyQt.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QGridLayout, QComboBox, QPushButton, QLineEdit,
                                 QTreeWidget, QTreeWidgetItem, QCheckBox, QLabel, QMessageBox, QAbstractItemView,
                                 QApplication, QPlainTextEdit, QSpinBox, QDoubleSpinBox, QTabWidget, QWidget,
                                 QGroupBox, QToolButton, QMenu, QSplitter, QTableWidget, QTableWidgetItem)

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


class AddLayerDialog(QDialog):
    """Three tabs: Layers (list + add, with the options fixed when a layer is added), General settings
    (applied at once to every ST Geometry layer in the project) and Scheme (feature classes, fields,
    subtypes and domains of the geodatabase)."""

    def __init__(self, iface, parent=None):
        super().__init__(parent)
        self.iface = iface
        self.setWindowTitle("ST Geometry Provider")
        self.resize(900, 620)
        lay = QVBoxLayout(self)

        row = QHBoxLayout()
        row.addWidget(QLabel("Connection:"))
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
        btns = QHBoxLayout()
        btns.addStretch(1)
        self.btn_close = QPushButton("Close")
        btns.addWidget(self.btn_close)
        lay.addLayout(btns)
        self.btn_close.clicked.connect(self.reject)

        for n in B.config_connection_names():
            self.conn_combo.addItem("%s   [connections.json]" % n, ("cfg", n))
        for n in B.oracle_connection_names():
            self.conn_combo.addItem(n, ("qgis", n))
        if self.conn_combo.count() == 0:
            self.status.setText("No connections: fill connections.json in the plugin folder, "
                                "or create one in Browser > Oracle > New Connection.")
        self._select_last_connection()
        self.conn_combo.currentIndexChanged.connect(self._conn_changed)
        self.tabs.currentChanged.connect(self._tab_changed)

    # ------------------------------------------------------------------ tab 1: layers
    def _layers_tab(self):
        w = QWidget()
        lay = QVBoxLayout(w)
        row = QHBoxLayout()
        self.search = QLineEdit()
        self.search.setPlaceholderText("filter by owner / table name")
        row.addWidget(QLabel("Search:"))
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

        box = QGroupBox("Options of the layers being added (fixed for each layer once it is added)")
        grid = QGridLayout(box)
        self.chk_2d = QCheckBox("Force 2D (drop Z/M)")
        self.chk_2d.setChecked(True)                    # fastest: smaller geometries, no Z verification needed
        grid.addWidget(self.chk_2d, 0, 0, 1, 2)
        self.geom_as = QComboBox()
        for v, t in (("", "Polygons (as stored)"), ("boundary", "Lines - polygon boundaries"),
                     ("point", "Points - centroid, kept inside the polygon")):
            self.geom_as.addItem(t, v)
        self.geom_as.setToolTip("Polygon tables only (ignored for other tables): load the boundaries (all rings, "
                                "holes included) as lines, or one point per feature (centroid; if it falls outside "
                                "the polygon, a point on the surface). The same table can be added several times.")
        grid.addWidget(QLabel("Load polygons as:"), 1, 0)
        grid.addWidget(self.geom_as, 1, 1)
        self.arcs = QComboBox()
        self.arcs.addItem("Off - ArcGIS densified shape (fastest)", "off")
        self.arcs.addItem("On - QGIS segments them (Options > Rendering > Curve segmentation)", "curves")
        self.arcs.addItem("On - segmented by the plugin (tolerance in General settings)", "segmentize")
        self.arcs.setToolTip("Arcs are read from SE_ANNO_CAD_DATA / GDB_GEOMATTR_DATA and verified against the "
                             "ST shape when the layer is added. Drawing them can be switched off for all layers "
                             "in General settings.")
        grid.addWidget(QLabel("Arcs (true curves):"), 2, 0)
        grid.addWidget(self.arcs, 2, 1)
        grid.setColumnStretch(1, 1)
        lay.addWidget(box)
        note = QLabel("Always: the versioned view (<TABLE>_EVW) when the table has one (\"EVW\" in the layer name); "
                      "domain and subtype descriptions instead of codes; exact data extent. Descriptions and "
                      "extent are read again each time the project is opened.")
        note.setWordWrap(True)
        note.setEnabled(False)
        lay.addWidget(note)

        btns = QHBoxLayout()
        self.btn_test = QPushButton("Run tests")
        self.btn_test.setToolTip("Checks the first selected table end to end on the database (connection, decoder, "
                                 "Esri functions, parallel sessions, versioned view, domains, rendering) and explains "
                                 "any problem in one sentence.")
        self.btn_more = QToolButton()
        self.btn_more.setText("More")
        self.btn_more.setPopupMode(C.qenum(QToolButton, "ToolButtonPopupMode", "InstantPopup"))
        menu = QMenu(self.btn_more)
        self.act_diag = menu.addAction("Diagnostics (first selected)")
        self.act_bench = menu.addAction("Benchmark current map view (first selected)")
        self.btn_more.setMenu(menu)
        self.btn_add = QPushButton("Add selected layer(s)")
        self.btn_add.setDefault(True)
        btns.addWidget(self.btn_test)
        btns.addWidget(self.btn_more)
        btns.addStretch(1)
        btns.addWidget(self.btn_add)
        lay.addLayout(btns)

        self.btn_list.clicked.connect(self.list_tables)
        self.btn_add.clicked.connect(self.add_layers)
        self.btn_test.clicked.connect(self.run_tests)
        self.act_diag.triggered.connect(self.diagnostics)
        self.act_bench.triggered.connect(self.benchmark)
        self.search.textChanged.connect(self.apply_filter)
        self.tree.itemDoubleClicked.connect(lambda *a: self.add_layers())
        return w

    # ------------------------------------------------------------------ tab 2: general settings
    def _general_tab(self):
        w = QWidget()
        lay = QVBoxLayout(w)
        info = QLabel("Applied at once to every ST Geometry layer in the project.")
        info.setWordWrap(True)
        lay.addWidget(info)
        grid = QGridLayout()
        self.parallel = QSpinBox()
        self.parallel.setRange(1, 16)
        self.parallel.setValue(B.parallel_degree())
        self.parallel.setToolTip("Oracle sessions used concurrently for one big map read. 1 = off.")
        grid.addWidget(QLabel("Parallel sessions per layer:"), 0, 0)
        grid.addWidget(self.parallel, 0, 1)
        self.scan_pct = QSpinBox()
        self.scan_pct.setRange(1, 100)
        self.scan_pct.setSuffix(" % of the table")
        self.scan_pct.setValue(int(round(B.scan_percent())))
        self.scan_pct.setToolTip("When the map view holds more than this share of the table's rows, the whole table "
                                 "is scanned instead of using the ST spatial index (at least %s rows). 10 %% is the "
                                 "measured break-even point." % format(B.AUTO_SCAN_MIN, ","))
        grid.addWidget(QLabel("Use plain scan above:"), 1, 0)
        grid.addWidget(self.scan_pct, 1, 1)
        self.chk_ov = QCheckBox("Fast overview: draw features smaller than")
        self.chk_ov.setChecked(B.overview_enabled())
        self.chk_ov.setToolTip("Map drawing only. Features whose envelope is smaller than the given number of "
                               "screen pixels are drawn as pixel squares, merged in Oracle (one per pixel cell and "
                               "style value) - no geometry is fetched for them. Identify, selection, attribute table, "
                               "export and processing always get exact geometries.")
        self.ov_px = QDoubleSpinBox()
        self.ov_px.setRange(0.5, 10.0)
        self.ov_px.setSingleStep(0.5)
        self.ov_px.setDecimals(1)
        self.ov_px.setSuffix(" px")
        self.ov_px.setValue(B.overview_pixels())
        self.ov_px.setEnabled(self.chk_ov.isChecked())
        grid.addWidget(self.chk_ov, 2, 0)
        grid.addWidget(self.ov_px, 2, 1)
        grid.addWidget(QLabel("as pixel cells (identify / selection / export stay exact)"), 2, 2)
        self.chk_arcs = QCheckBox("Draw arcs of layers added with arcs")
        self.chk_arcs.setChecked(B.arcs_drawn())
        self.chk_arcs.setToolTip("Off: every layer is drawn with the ArcGIS densified shape (fastest).")
        grid.addWidget(self.chk_arcs, 3, 0, 1, 3)
        ctype, cval = B.curve_tolerance()
        self.curve_type = QComboBox()
        self.curve_type.addItem("max angle (degrees)", "angle")
        self.curve_type.addItem("max distance from arc (m)", "distance")
        self.curve_type.setCurrentIndex(0 if ctype == "angle" else 1)
        self.curve_val = QDoubleSpinBox()
        self.curve_val.setDecimals(3)
        self.curve_val.setRange(0.001, 90.0)
        self.curve_val.setValue(cval)
        grid.addWidget(QLabel("Arc segmentation (layers added with \"segmented by the plugin\"):"), 4, 0)
        grid.addWidget(self.curve_type, 4, 1)
        grid.addWidget(self.curve_val, 4, 2)
        grid.setColumnStretch(3, 1)
        lay.addLayout(grid)
        lay.addStretch(1)
        btns = QHBoxLayout()
        self.btn_fast = QPushButton("Fastest settings")
        self.btn_fast.setToolTip("Parallel sessions, plain-scan threshold and fast overview set to the fastest "
                                 "configuration (arcs are left as they are).")
        self.btn_tune = QPushButton("Tune on current map view")
        self.btn_tune.setToolTip("Renders the current map view with the table selected in the Layers tab using each "
                                 "combination of parallel sessions (1/4/8) and fast overview (off/on), and applies "
                                 "the fastest.")
        btns.addWidget(self.btn_fast)
        btns.addWidget(self.btn_tune)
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
        self.btn_tune.clicked.connect(self.tune)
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
        self.sch_search.setPlaceholderText("filter feature classes, tables and domains by name")
        row.addWidget(QLabel("Search:"))
        row.addWidget(self.sch_search, 1)
        self.btn_sch_refresh = QPushButton("Refresh")
        self.btn_sch_refresh.setToolTip("Read the scheme from the database again (also done each time a project "
                                        "is opened).")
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
        self.sch_title = QLabel("Select a feature class or table: its fields (rows), subtypes (columns) and the "
                                "domain of each field in each subtype. Click a domain to see its coded values.")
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
        self.sch_title.setText("%s%s | Fields: %d | %s\nDomain of each field (rows) in each subtype (columns); "
                               "click a domain to see its values." % ((kind + " ") if kind else "", name,
                                                                      len(ts.fields), sub))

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
    def tune(self):
        """Measure real renders of the current map view and apply the fastest parallel / overview combination."""
        items = self._selected()
        if not items or self.iface is None:
            self.status.setText("Select the table you are looking at on the map, then press Tune.")
            return
        from time import perf_counter as pc
        from qgis.core import QgsMapSettings, QgsMapRendererSequentialJob
        it = items[0]
        out = []
        best = None
        old = (B.parallel_degree(), B.overview_enabled())
        try:
            with _Busy():
                layer = self._make_layer(it)
                if not layer.isValid():
                    raise RuntimeError(LAST_ERRORS.get("%s.%s" % (it.text(0), it.text(1)), "layer invalid"))
                ms0 = self.iface.mapCanvas().mapSettings()

                def render():
                    ms = QgsMapSettings(ms0)
                    ms.setLayers([layer])
                    job = QgsMapRendererSequentialJob(ms)
                    t = pc()
                    job.start()
                    job.waitForFinished()
                    return pc() - t

                render()                                   # warm-up: connections, Oracle cache
                for par in (1, 4, 8):
                    for ov in (False, True):
                        B.set_parallel_degree(par)
                        B.set_overview(ov)
                        dt = min(render(), render())       # best of two
                        out.append("parallel %-2d overview %-3s : %.2fs" % (par, "on" if ov else "off", dt))
                        if best is None or dt < best[0]:
                            best = (dt, par, ov)
                        QApplication.processEvents()
        except Exception as e:
            out.append("ERROR: %s" % e)
            C.log(traceback.format_exc(), "critical")
        if best is None:
            B.set_parallel_degree(old[0])
            B.set_overview(old[1])
        else:
            B.set_parallel_degree(best[1])
            B.set_overview(best[2])
            self.parallel.setValue(best[1])
            self.chk_ov.setChecked(best[2])
            out.append("")
            out.append("APPLIED: parallel %d, overview %s (%.2fs)" % (best[1], "on" if best[2] else "off", best[0]))
        text = "\n".join(out)
        C.log("Tune %s.%s\n%s" % (it.text(0), it.text(1), text))
        show_text(self, "ST Geometry Provider - tune", text)

    def run_tests(self):
        items = self._selected()
        if not items:
            self.status.setText("Select a table, then press Run tests.")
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

    def _make_layer(self, it):
        layer = QgsVectorLayer(self._layer_uri(it), it.text(1), PROVIDER_KEY)
        if layer.isValid():
            name = self._layer_name(it.text(1), layer)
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
    def benchmark(self):
        """Split the cost of reading the current map view into: Oracle index, Oracle+network,
        Esri st_asbinary, Python WKB decode, provider feature building, and QGIS rendering."""
        items = self._selected()
        if not items:
            self.status.setText("Select a table first (the one you are looking at on the map).")
            return
        it = items[0]
        out = []
        CAP = 300000

        def p(*a):
            out.append(" | ".join(str(x) for x in a))

        from time import perf_counter as pc
        from qgis.core import (QgsCoordinateTransform, QgsGeometry, QgsMapSettings, QgsMapRendererSequentialJob)
        from qgis.PyQt.QtCore import QByteArray
        old_par = B.parallel_degree()
        old_timing = B.timing_enabled()
        conn = None
        view_rows = 0
        try:
            with _Busy():
                layer = self._make_layer(it)
                if not layer.isValid():
                    p("layer invalid", LAST_ERRORS.get("%s.%s" % (it.text(0), it.text(1)), "see log"))
                    raise RuntimeError("layer invalid")
                u = QgsDataSourceUri(layer.dataProvider().dataSourceUri())
                owner, table, geom, key = u.schema(), u.table(), u.geometryColumn(), u.keyColumn()
                if not key:
                    raise RuntimeError("key column not detected")
                rel = '"%s"."%s"' % (owner, table)
                g, k = 't."%s"' % geom, 't."%s"' % key
                canvas = self.iface.mapCanvas()
                ms0 = canvas.mapSettings()
                ct = QgsCoordinateTransform(ms0.destinationCrs(), layer.crs(), QgsProject.instance())
                view = ct.transformBoundingBox(canvas.extent())
                lext = layer.extent()
                p("B0 view/layer area %.4f" % ((view.width() * view.height()) / max(1e-30, lext.width() * lext.height())),
                  "layer extent ok", (not lext.isNull()) and lext.width() > 0 and lext.height() > 0,
                  "view contains layer extent", view.contains(lext))
                be = B.get_backend(self._conn_uri())
                p("driver", be.kind)
                conn = be.acquire()
                prm = {"x1": view.xMinimum(), "y1": view.yMinimum(), "x2": view.xMaximum(), "y2": view.yMaximum()}
                W = " WHERE sde.st_envintersects(%s, :x1, :y1, :x2, :y2) = 1" % g

                WS = (" WHERE %s.minx <= :x2 AND %s.maxx >= :x1 AND %s.miny <= :y2 AND %s.maxy >= :y1"
                      % (g, g, g, g))
                for label, w in (("B1 index count (cap 200k)", W), ("B1b plain-scan count (cap 200k)", WS)):
                    try:
                        t = pc()
                        n = conn.fetchone("SELECT COUNT(*) FROM (SELECT 1 FROM %s t%s AND ROWNUM <= 200000)"
                                          % (rel, w), prm)[0]
                        p(label, n, "%.2fs" % (pc() - t))
                        view_rows = n
                    except Exception as e:
                        p(label, "ERR", str(e)[:120])
                if "ROWNUM" not in W:
                    W = W + " AND ROWNUM <= %d" % CAP

                def read(label, sql, keep=False):
                    t = pc()
                    rows = conn.query(sql, prm)
                    cnt = nbytes = 0
                    kept = []
                    try:
                        for r in rows:
                            cnt += 1
                            b = r[-1]
                            if b is not None and not isinstance(b, (int, float)):
                                nbytes += len(b)
                            if keep:
                                kept.append(b)
                            if cnt >= CAP:
                                break
                    finally:
                        rows.close()
                    p(label, "rows", cnt, "MB %.1f" % (nbytes / 1048576.0), "%.2fs" % (pc() - t))
                    return kept

                def safe(label, sql, keep=False):
                    try:
                        return read(label, sql, keep)
                    except Exception as e:
                        p(label, "ERR", str(e)[:120])
                        return []

                safe("B2 keys only", "SELECT %s FROM %s t%s" % (k, rel, W))
                safe("B3 raw Esri blob", "SELECT %s, %s.points FROM %s t%s" % (k, g, rel, W))
                try:
                    from .provider import DECODERS
                    dec = DECODERS.get("%s.%s" % (owner, table))
                    if dec is None:
                        p("B3b local decoder", "not active for this layer (see Log Messages)")
                    else:
                        t = pc()
                        raw = conn.fetchall("SELECT %s.entity, %s.numpts, %s.area, %s.points FROM %s t%s"
                                            % (g, g, g, g, rel, W), prm)
                        t_fetch = pc() - t
                        t = pc()
                        okn = fb = 0
                        for ent, npts, area, pts in raw:
                            gg = dec.geometry(ent, npts, area, pts) if (ent is not None and int(ent) in dec.entities) else None
                            if gg is None:
                                fb += 1
                            else:
                                okn += 1
                        p("B3b local decoder", "rows", len(raw), "fetch %.2fs" % t_fetch, "decode %.2fs" % (pc() - t),
                          "decoded", okn, "server-needed", fb)
                        del raw
                except Exception as e:
                    p("B3b local decoder", "ERR", str(e)[:120])
                wkbs = safe("B4 st_asbinary", "SELECT %s, sde.st_asbinary(%s) FROM %s t%s" % (k, g, rel, W), keep=True)
                conn.close()
                conn = None

                t = pc()
                ok = 0
                for b in wkbs:
                    if b:
                        gg = QgsGeometry()
                        gg.fromWkb(QByteArray(b if isinstance(b, bytes) else bytes(b)))
                        ok += 1
                p("B5 python WKB decode", ok, "%.2fs" % (pc() - t))
                del wkbs

                B.set_timing(False)
                for par in (1, 4):
                    B.set_parallel_degree(par)
                    t = pc()
                    cnt = 0
                    f = QgsFeature()
                    itr = layer.getFeatures(QgsFeatureRequest().setFilterRect(view))
                    while itr.nextFeature(f):
                        cnt += 1
                        if cnt >= CAP:
                            break
                    itr.close()
                    p("B6 provider features parallel=%d" % par, cnt, "%.2fs" % (pc() - t))

                for par in (1, 4):
                    if view_rows >= 200000:
                        p("B7 full render skipped (>200k features in view; zoom in and rerun)")
                        break
                    B.set_parallel_degree(par)
                    ms = QgsMapSettings()
                    ms.setLayers([layer])
                    ms.setDestinationCrs(ms0.destinationCrs())
                    ms.setExtent(canvas.extent())
                    ms.setOutputSize(canvas.size())
                    job = QgsMapRendererSequentialJob(ms)
                    t = pc()
                    job.start()
                    job.waitForFinished()
                    p("B7 full render parallel=%d" % par, "%.2fs" % (pc() - t))
        except Exception as e:
            p("ERROR", e)
            C.log(traceback.format_exc(), "critical")
        finally:
            if conn is not None:
                conn.close()
            B.set_parallel_degree(old_par)
            B.set_timing(old_timing)
        text = "\n".join(out)
        C.log("Benchmark %s.%s\n%s" % (it.text(0), it.text(1), text))
        show_text(self, "ST Geometry Provider - benchmark", text)

    def diagnostics(self):
        items = self._selected()
        if not items:
            self.status.setText("Select a table first.")
            return
        it = items[0]
        out = []

        def p(*a):
            out.append(" | ".join(str(x) for x in a))

        try:
            with _Busy():
                t0 = time.time()
                be = B.get_backend(self._conn_uri())
                p("driver", be.kind, "%.2fs" % (time.time() - t0))
                try:
                    import oracledb
                    p("oracledb", oracledb.__version__, "thin" if oracledb.is_thin_mode() else "thick")
                except Exception:
                    p("oracledb", "not available")
                t0 = time.time()
                layer = self._make_layer(it)
                p("layer valid", layer.isValid(), "%.2fs" % (time.time() - t0))
                if not layer.isValid():
                    p("error", LAST_ERRORS.get("%s.%s" % (it.text(0), it.text(1)), "see log"))
                else:
                    pr = layer.dataProvider()
                    from qgis.core import QgsWkbTypes
                    p("type", QgsWkbTypes.displayString(layer.wkbType()), "crs", layer.crs().authid() or "custom",
                      "fields", layer.fields().count())
                    ext = layer.extent()
                    p("extent valid", not ext.isNull())
                    t0 = time.time()
                    p("count", pr.featureCount(), "%.2fs" % (time.time() - t0))

                    def run(label, req, maxn=None):
                        t0 = time.time()
                        n = ng = 0
                        f = QgsFeature()
                        itr = layer.getFeatures(req)
                        while itr.nextFeature(f):
                            n += 1
                            if f.hasGeometry():
                                ng += 1
                            if maxn and n >= maxn:
                                break
                        itr.close()
                        p(label, "rows", n, "with geom", ng, "%.2fs" % (time.time() - t0))

                    nogeom = C.FLAG_NO_GEOMETRY
                    r1 = QgsFeatureRequest()
                    if nogeom is not None:
                        r1.setFlags(nogeom)
                    r1.setLimit(2000)
                    run("attrs 2000", r1)
                    r2 = QgsFeatureRequest()
                    r2.setLimit(2000)
                    run("geom 2000", r2)
                    r2b = QgsFeatureRequest()
                    run("geom ALL (parallel=%d)" % B.parallel_degree(), r2b, 200000)
                    if not ext.isNull():
                        cx, cy = ext.center().x(), ext.center().y()
                        hw, hh = ext.width() / 20.0, ext.height() / 20.0
                        r3 = QgsFeatureRequest()
                        r3.setFilterRect(QgsRectangle(cx - hw, cy - hh, cx + hw, cy + hh))
                        run("bbox 10%", r3, 100000)
                    if layer.fields().count():
                        fname = layer.fields().at(0).name()
                        r4 = QgsFeatureRequest()
                        r4.setFilterExpression('"%s" IS NOT NULL' % fname)
                        r4.setLimit(500)
                        run("expr 500", r4)
        except Exception as e:
            p("ERROR", e)
            C.log(traceback.format_exc(), "critical")
        text = "\n".join(out)
        C.log("Diagnostics %s.%s\n%s" % (it.text(0), it.text(1), text))
        show_text(self, "ST Geometry Provider - diagnostics", text)
