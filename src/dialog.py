# -*- coding: utf-8 -*-
"""'Add ST_Geometry layer' dialog."""

import time
import traceback

from qgis.core import QgsDataSourceUri, QgsVectorLayer, QgsProject
from qgis.PyQt.QtCore import Qt, QTimer
from qgis.PyQt.QtGui import QColor
from qgis.PyQt.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QGridLayout, QComboBox, QPushButton, QLineEdit,
                                 QTreeWidget, QTreeWidgetItem, QCheckBox, QLabel, QMessageBox, QAbstractItemView,
                                 QApplication, QPlainTextEdit, QSpinBox, QTabWidget, QWidget,
                                 QGroupBox, QSplitter, QTableWidget, QTableWidgetItem, QHeaderView)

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
# geometry type of each ST column (Esri's registry), read once with the list; may be unreadable
TYPES_SQL = "SELECT owner, table_name, column_name, geometry_type FROM sde.st_geometry_columns"
_TYPE_ROLE = Qt.ItemDataRole.UserRole + 7 if hasattr(Qt, "ItemDataRole") else Qt.UserRole + 7


def may_hold_polygons(item):
    """A listed table may hold polygons: its Esri geometry type says polygon, or it is not known."""
    t = str(item.data(0, _TYPE_ROLE) or "").upper()
    return not t or "POLYGON" in t or t in ("ST_GEOMETRY", "GEOMETRY")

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


def edit_target(parent, name, vals):
    """Change source > Edit...: the table, query SQL and filter a layer gets on the new connection.
    -> {table, sql, filter}, {} to reset (back to what Check finds), or None when cancelled."""
    from .sqledit import SqlEdit
    d = QDialog(parent)
    d.setWindowTitle("Edit - %s" % name)
    d.resize(680, 360 if vals.get("query") else 160)
    lay = QVBoxLayout(d)
    grid = QGridLayout()
    table = QLineEdit(vals.get("table", ""))
    table.setToolTip("Table on the target DB: SCHEME.TABLE (empty for a PostgreSQL SQL layer).")
    filt = QLineEdit(vals.get("filter", ""))
    filt.setToolTip("Layer filter on the new connection (SQL of that database).")
    grid.addWidget(QLabel("Table:"), 0, 0)
    grid.addWidget(table, 0, 1)
    grid.addWidget(QLabel("Filter:"), 1, 0)
    grid.addWidget(filt, 1, 1)
    lay.addLayout(grid)
    sql = None
    if vals.get("query"):
        lay.addWidget(QLabel("Query SQL (as the new database runs it):"))
        sql = SqlEdit(d, None)
        sql.setPlainText(vals.get("sql", ""))
        sql.setToolTip("The query layer's SQL on the new connection - fix what the translation could not.")
        lay.addWidget(sql, 1)
    row = QHBoxLayout()
    reset = QPushButton("Reset", d)
    reset.setToolTip("Forget the edits of this layer: Check finds / translates it again.")
    row.addWidget(reset)
    row.addStretch(1)
    ok = QPushButton("OK", d)
    ok.setToolTip("Keep these values; press Check to test them.")
    ok.setDefault(True)
    cancel = QPushButton("Cancel", d)
    cancel.setToolTip("Close without changes.")
    row.addWidget(ok)
    row.addWidget(cancel)
    lay.addLayout(row)
    out = {}
    reset.clicked.connect(lambda: (out.update(reset=True), d.accept()))
    ok.clicked.connect(d.accept)
    cancel.clicked.connect(d.reject)
    if not _exec(d):
        return None
    if out.get("reset"):
        return {}
    return {"table": table.text().strip(), "sql": sql.toPlainText().strip() if sql is not None else "",
            "filter": filt.text().strip()}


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


class CheckCombo(QComboBox):
    """Drop-down list of tick boxes that stays open while items are ticked; shows "n of m ticked"."""

    def __init__(self, parent=None, empty="none"):
        super().__init__(parent)
        from qgis.PyQt.QtGui import QStandardItemModel
        self.setModel(QStandardItemModel(self))
        self.setEditable(True)
        self.lineEdit().setReadOnly(True)
        self._empty = empty
        self._keep = False
        self._batch = False                           # set_items / set_ticked: one update at the end
        # every tick change (click on the text or on the box, Space, code) updates the count at once
        self.model().itemChanged.connect(self._item_changed)
        self.view().pressed.connect(self._toggle)
        for sig in (self.currentIndexChanged, self.activated):     # Qt writes the item's text: show the count
            sig.connect(lambda *_: QTimer.singleShot(0, self._sync))
        self.changed = None                           # callback after a tick changes

    _ON = C.qenum(Qt, "CheckState", "Checked")
    _OFF = C.qenum(Qt, "CheckState", "Unchecked")

    def set_items(self, items, ticked=()):
        """items: [(key, text)]; ticked: keys ticked."""
        from qgis.PyQt.QtGui import QStandardItem
        m = self.model()
        self._batch = True
        try:
            m.clear()
            flags = C.qenum(Qt, "ItemFlag", "ItemIsUserCheckable") | C.qenum(Qt, "ItemFlag", "ItemIsEnabled")
            for key, text in items:
                it = QStandardItem(text)
                it.setFlags(flags)
                it.setData(key, C.qenum(Qt, "ItemDataRole", "UserRole"))
                it.setCheckState(self._ON if key in ticked else self._OFF)
                m.appendRow(it)
        finally:
            self._batch = False
        self._sync()

    def keys(self):
        role = C.qenum(Qt, "ItemDataRole", "UserRole")
        return [self.model().item(i).data(role) for i in range(self.model().rowCount())]

    def ticked(self):
        role = C.qenum(Qt, "ItemDataRole", "UserRole")
        m = self.model()
        return [m.item(i).data(role) for i in range(m.rowCount()) if m.item(i).checkState() == self._ON]

    def set_ticked(self, keys):
        role = C.qenum(Qt, "ItemDataRole", "UserRole")
        m = self.model()
        self._batch = True
        try:
            for i in range(m.rowCount()):
                m.item(i).setCheckState(self._ON if m.item(i).data(role) in keys else self._OFF)
        finally:
            self._batch = False
        self._sync()
        if self.changed:
            self.changed()

    def _item_changed(self, *_):
        if self._batch:
            return
        self._sync()
        QTimer.singleShot(0, self._sync)              # after Qt writes the item's text into the box
        if self.changed:
            self.changed()

    def _toggle(self, index):
        it = self.model().itemFromIndex(index)
        if it is None:
            return
        self._keep = True
        it.setCheckState(self._OFF if it.checkState() == self._ON else self._ON)   # -> _item_changed

    def hidePopup(self):
        if self._keep:
            self._keep = False
            return
        super().hidePopup()

    def _sync(self):
        n, t = self.model().rowCount(), len(self.ticked())
        self.lineEdit().setText(self._empty if not n else "%d of %d ticked" % (t, n))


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
        self.tabs.addTab(self._source_tab(), "Change source")
        self.btn_help = QPushButton("Help")
        self.btn_help.setToolTip("Open the user guide (help/index.html in the plugin folder).")
        self.btn_help.clicked.connect(self._open_help)
        self.tabs.setCornerWidget(self.btn_help)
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
        "search": "Filter the table list by scheme or table name.",
        "btn_list": "List the ST_GEOMETRY tables of this connection (limited to the schemas in connections.json).",
        "tree": "Tables with an ST_GEOMETRY column. Select one or more; double-click adds a table.",
        "chk_2d": "Load without Z / M values: smaller and faster. Fixed for the layer once it is added.",
        "geom_as": "Polygon tables only: load as polygons, as their boundaries (lines) or as one point each "
                   "(inside the polygon). Fixed for the layer once it is added.",
        "btn_add": "Add the selected tables to the map, with the options above.",
        "btn_query": "Add the selected table with extra columns from your own SQL (e.g. the total length of all "
                     "roads with the same name). The SQL runs once when the layer loads.",
        "parallel": "Oracle sessions used together for one big map read (1 = a single session). "
                    "Applies at once to every ST Geometry layer.",
        "scan_pct": "When the map view holds more than this share of a table's rows, the table is scanned instead "
                    "of using the spatial index (10 % is the measured break-even).",
        "btn_fast": "Set parallel sessions and plain scan back to their defaults (the fastest values).",
        "btn_test": "Check the table selected in the Layers tab on the database and report any problem. "
                    "Select features on the map first to check where they are drawn.",
        "cs_from": "Source DB: the connection the project's ST Geometry / PostgreSQL layers use now (number of layers).",
        "cs_to": "Target DB: the connection to move those layers to - ST Geometry (connections.json, Oracle) or "
                 "PostgreSQL (saved connections, pg_service.conf services). Oracle <-> PostgreSQL: tables, filters "
                 "and query layers are translated at once.",
        "cs_src_scheme": "Source scheme: only the layers of this scheme are listed (number of layers).",
        "cs_dst_scheme": "Target scheme, read from the target DB: every target table gets it (also the ones typed in). "
                         "Between Oracle and PostgreSQL the case is converted (gis <-> GIS), tables too.",
        "btn_cs_check": "Check on the target DB that every ticked layer will work. Nothing is changed.",
        "btn_cs_apply": "Move the layers that passed the check. Name, style, labels, filter and query are kept.",
        "btn_cs_undo": "Put the layers back on their previous connection.",
        "cs_result": "The layers of the source scheme - all ticked; untick the ones to leave where they are. "
                     "Target table and Target filter show what each layer gets (double-click to type another, "
                     "e.g. a table with a suffix); a query layer's SQL is fixed in Edit.... Result: Check / Apply "
                     "for each layer (double-click for the full text).",
        "btn_cs_edit": "Change the selected layer's target table, query SQL or filter by hand "
                       "(a query layer: also double-click its target table) - then press Check to test it.",
        "btn_cs_all": "One click ticks all layers; when all are ticked, a click unticks them all.",
        "cs_dom_dir": "Domain values: the new database keeps descriptions where this one keeps codes, or the "
                      "other way round. The ticked fields' values in filters, query SQL, rules, labels and "
                      "data-defined properties are changed with the layers.",
        "cs_dom": "Fields with a domain (or the subtype field) in the layers. Tick the fields whose values "
                  "the target DB keeps the other way (code / description): the target filters and query SQL "
                  "change at once.",
        "btn_cs_dom_all": "Tick all domain fields; when all are ticked, untick them all.",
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
                               "Move every layer of one connection to another (e.g. dev to prod).",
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
        self.tree.setHeaderLabels(["Scheme", "Table", "Geometry column", "Rows (stats)"])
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
        self.lbl_geom_as = self._label("Polygons as:", "geom_as")
        grid.addWidget(self.lbl_geom_as, 1, 0)
        grid.addWidget(self.geom_as, 1, 1)
        grid.setColumnStretch(1, 1)
        lay.addWidget(box)
        btns = QHBoxLayout()
        self.btn_add = QPushButton("Add selected")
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
        self.tree.itemSelectionChanged.connect(self._update_options)
        self._update_options()
        return w

    def _update_options(self):
        """'Polygons as' only when at least one selected table can hold polygons."""
        on = any(may_hold_polygons(it) for it in self._selected())
        self.lbl_geom_as.setVisible(on)
        self.geom_as.setVisible(on)

    # ------------------------------------------------------------------ tab 3: change source
    # columns of the layer table
    CS_LAYER, CS_STAB, CS_SFILT, CS_TTAB, CS_TFILT, CS_RES = range(6)
    CS_HEADERS = ["Layer", "Source table", "Source filter", "Target table", "Target filter", "Result"]

    def _open_help(self):
        import os
        from qgis.PyQt.QtCore import QUrl
        from qgis.PyQt.QtGui import QDesktopServices
        f = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "help", "index.html")
        if not os.path.isfile(f):
            self.status.setText("Help file not found: %s" % f)
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(f))

    def _source_tab(self):
        w = QWidget()
        lay = QVBoxLayout(w)
        grid = QGridLayout()
        self.cs_from = QComboBox()
        self.cs_to = QComboBox()
        self.cs_src_scheme = QComboBox()
        self.cs_dst_scheme = QComboBox()
        grid.addWidget(self._label("Source DB:", "cs_from"), 0, 0)
        grid.addWidget(self.cs_from, 0, 1)
        grid.addWidget(self._label("Source scheme:", "cs_src_scheme"), 0, 2)
        grid.addWidget(self.cs_src_scheme, 0, 3)
        grid.addWidget(self._label("Target DB:", "cs_to"), 1, 0)
        grid.addWidget(self.cs_to, 1, 1)
        grid.addWidget(self._label("Target scheme:", "cs_dst_scheme"), 1, 2)
        grid.addWidget(self.cs_dst_scheme, 1, 3)
        grid.setColumnStretch(1, 2)
        grid.setColumnStretch(3, 1)
        lay.addLayout(grid)
        drow = QHBoxLayout()
        self.cs_dom_dir = QComboBox()
        self.cs_dom_dir.addItem("Codes -> descriptions", "c2d")
        self.cs_dom_dir.addItem("Descriptions -> codes", "d2c")
        drow.addWidget(self._label("Domain values:", "cs_dom_dir"))
        drow.addWidget(self.cs_dom_dir)
        self.cs_dom = CheckCombo(w, "no domain fields")
        self.cs_dom.changed = self._cs_dom_changed
        drow.addWidget(self.cs_dom, 1)
        self.btn_cs_dom_all = QPushButton("Select / Clear all")
        self.btn_cs_dom_all.clicked.connect(self._cs_dom_toggle)
        drow.addWidget(self.btn_cs_dom_all)
        lay.addLayout(drow)
        self._cs_domains = None                      # the dict the last Check filled (plans for Apply)
        self.cs_dom_dir.currentIndexChanged.connect(self._cs_dom_changed)
        self.cs_result = QTreeWidget()
        self.cs_result.setHeaderLabels(self.CS_HEADERS)
        self.cs_result.setRootIsDecorated(False)
        self.cs_result.setEditTriggers(C.qenum(QAbstractItemView, "EditTrigger", "NoEditTriggers"))
        self.cs_result.setTextElideMode(C.qenum(Qt, "TextElideMode", "ElideNone"))
        lay.addWidget(self.cs_result, 1)
        btns = QHBoxLayout()
        self.btn_cs_all = QPushButton("Select / Clear all")
        self.btn_cs_all.clicked.connect(self._cs_toggle_all)
        btns.addWidget(self.btn_cs_all)
        self.btn_cs_edit = QPushButton("Edit...")
        self.btn_cs_edit.clicked.connect(lambda: self.cs_edit())
        btns.addWidget(self.btn_cs_edit)
        self.btn_cs_check = QPushButton("Check")
        self.btn_cs_apply = QPushButton("Apply")
        self.btn_cs_undo = QPushButton("Undo")
        self.btn_cs_apply.setEnabled(False)
        self.btn_cs_undo.setEnabled(False)
        btns.addStretch(1)
        for b in (self.btn_cs_check, self.btn_cs_apply, self.btn_cs_undo):
            btns.addWidget(b)
        lay.addLayout(btns)
        self._cs_checked = None
        self._cs_undo = []
        self._cs_edits = {}                          # layer id -> {table, sql, filter} typed by the user
        self._cs_last = {}                           # layer id -> new source of the last preview / Check
        self._cs_schemes = {}                        # target connection -> its schemes (read once)
        self._cs_prev_dst = None                     # target scheme before the last change
        self.cs_result.itemDoubleClicked.connect(self._cs_double_click)
        self.cs_from.currentIndexChanged.connect(self._cs_from_changed)
        self.cs_to.currentIndexChanged.connect(self._cs_to_changed)
        self.cs_src_scheme.currentIndexChanged.connect(self._cs_src_scheme_changed)
        self.cs_dst_scheme.currentIndexChanged.connect(self._cs_dst_scheme_changed)
        self.cs_result.itemChanged.connect(self._cs_item_changed)        # tick, or a target cell typed in
        self.btn_cs_check.clicked.connect(self.cs_check)
        self.btn_cs_apply.clicked.connect(self.cs_apply)
        self.btn_cs_undo.clicked.connect(self.cs_undo)
        return w

    def cs_refresh(self):
        """Source DB: the connections the project's layers use; Target DB: every connection."""
        from . import changesource as CS
        cur_from, cur_to = self.cs_from.currentData(), self.cs_to.currentData()
        self.cs_from.blockSignals(True)
        self.cs_to.blockSignals(True)
        self.cs_from.clear()
        self.cs_to.clear()
        for conn, layers in sorted(CS.connections_in_project().items()):
            self.cs_from.addItem("%s (%d layers)" % (CS.label(conn), len(layers)), conn)
        for n in B.config_connection_names():
            self.cs_to.addItem(CS.label(("cfg", n)), ("cfg", n))
        for n in B.oracle_connection_names():
            self.cs_to.addItem(n, ("qgis", n))
        for n in CS.pg_connection_names():
            self.cs_to.addItem(CS.label(("pg", n)), ("pg", n))
        for n in CS.pg_service_names():
            self.cs_to.addItem(CS.label(("pgsvc", n)), ("pgsvc", n))
        for cb, cur in ((self.cs_from, cur_from), (self.cs_to, cur_to)):
            i = self.cs_find(cb, cur)
            if i >= 0:
                cb.setCurrentIndex(i)
        self.cs_from.blockSignals(False)
        self.cs_to.blockSignals(False)
        self._cs_fill_dst_schemes()
        self._cs_from_changed()

    @staticmethod
    def cs_find(cb, conn):
        """Index of a (kind, name) connection in a list (Qt's findData does not match Python tuples)."""
        if conn is None:
            return -1
        for i in range(cb.count()):
            d = cb.itemData(i)
            if d is not None and tuple(d) == tuple(conn):
                return i
        return -1

    @staticmethod
    def _cs_conn(cb):
        d = cb.currentData()
        return tuple(d) if d else None

    def _cs_conn_layers(self):
        """Every layer of the source DB."""
        from . import changesource as CS
        return CS.connections_in_project().get(self._cs_conn(self.cs_from), [])

    def _cs_layers(self):
        """The layers of the source DB in the chosen source scheme (the rows of the table)."""
        from . import changesource as CS
        sch = self.cs_src_scheme.currentData()
        return [l for l in self._cs_conn_layers() if sch is None or CS.layer_scheme(l) == sch]

    # ---- domain values
    def _cs_dom_fill(self, found=None, subtype=()):
        """The domain field list: fields of the shown layers (and what a preview / Check found); ticks kept."""
        from . import changesource as CS
        known = CS.domain_fields(self._cs_layers())
        for f, names in (found or {}).items():
            lst = known.setdefault(f, [])
            lst.extend(n for n in names if n not in lst)
        ticked = set(self.cs_dom.ticked())
        items = [(f, "%s%s - %d layer%s" % (f, " (subtype)" if f in subtype else "", len(n), "" if len(n) == 1 else "s"))
                 for f, n in sorted(known.items())]
        m = self.cs_dom.model()
        if [(k, m.item(i).text()) for i, k in enumerate(self.cs_dom.keys())] != items:   # unchanged: the open
            self.cs_dom.set_items(items, ticked)                                          # list is left alone
        self.btn_cs_dom_all.setEnabled(bool(items))

    def _cs_dom_toggle(self):
        keys = self.cs_dom.keys()
        self.cs_dom.set_ticked([] if keys and set(self.cs_dom.ticked()) == set(keys) else keys)

    def _cs_dom_request(self):
        """{"dir", "fields"} for check() / preview(); fields empty: only fill the list."""
        return {"dir": self.cs_dom_dir.currentData() or "c2d", "fields": list(self.cs_dom.ticked())}

    def _cs_dom_changed(self, *_):
        """Ticked fields / direction: the target filters and query SQL follow at once."""
        self._cs_invalidate()
        self._cs_preview()

    # ---- connections and schemes
    def _cs_from_changed(self, *_):
        from . import changesource as CS
        self._cs_edits, self._cs_last = {}, {}
        counts = {}
        for l in self._cs_conn_layers():
            s = CS.layer_scheme(l)
            counts[s] = counts.get(s, 0) + 1
        cur = self.cs_src_scheme.currentData()
        self.cs_src_scheme.blockSignals(True)
        self.cs_src_scheme.clear()
        for s in sorted(counts):
            self.cs_src_scheme.addItem("%s (%d layer%s)" % (s or "(none)", counts[s], "" if counts[s] == 1 else "s"), s)
        i = self.cs_src_scheme.findData(cur) if cur is not None else -1
        self.cs_src_scheme.setCurrentIndex(i if i >= 0 else 0)
        self.cs_src_scheme.blockSignals(False)
        self._cs_src_scheme_changed()

    def _cs_src_scheme_changed(self, *_):
        """Only the layers of the chosen scheme are listed; the target scheme follows (same name)."""
        self._cs_select_dst_default()
        self._cs_fill_rows()
        self._cs_dom_fill()
        self._cs_invalidate()
        self._cs_preview()

    def _cs_fill_dst_schemes(self):
        """Target schemes read from the target DB (once per connection)."""
        from . import changesource as CS
        to = self._cs_conn(self.cs_to)
        names = []
        if to is not None:
            if to not in self._cs_schemes:
                try:
                    with _Busy():
                        self._cs_schemes[to] = CS.db_schemes(to)
                except Exception as e:
                    self._cs_schemes[to] = []
                    self.status.setText("Schemes of the target DB not read: %s" % str(e).splitlines()[0][:200])
            names = self._cs_schemes[to]
        self.cs_dst_scheme.blockSignals(True)
        self.cs_dst_scheme.clear()
        for n in names:
            self.cs_dst_scheme.addItem(n, n)
        self.cs_dst_scheme.blockSignals(False)

    def _cs_select_dst_default(self):
        """The target scheme named like the source scheme (in the target's case); added when the target DB
        does not list it (no catalog access)."""
        from . import changesource as CS
        src = self.cs_src_scheme.currentData()
        if not src:
            self._cs_prev_dst = self.cs_dst_scheme.currentData()
            return
        want = CS.default_owner(src, self._cs_conn(self.cs_from), self._cs_conn(self.cs_to))
        self.cs_dst_scheme.blockSignals(True)
        i = next((k for k in range(self.cs_dst_scheme.count())
                  if (self.cs_dst_scheme.itemData(k) or "").lower() == want.lower()), -1)
        if i < 0:
            self.cs_dst_scheme.addItem(want, want)
            i = self.cs_dst_scheme.count() - 1
        self.cs_dst_scheme.setCurrentIndex(i)
        self.cs_dst_scheme.blockSignals(False)
        self._cs_prev_dst = self.cs_dst_scheme.currentData()

    def _cs_to_changed(self, *_):
        """Another target DB: its schemes, the same-named target scheme, a new preview (Oracle <-> PostgreSQL:
        tables, filters and query layers translated at once). Edits named tables of the previous DB: cleared."""
        from . import changesource as CS
        CS.clear_cache()
        self._cs_edits = {}
        self._cs_fill_dst_schemes()
        self._cs_select_dst_default()
        self._cs_invalidate()
        self._cs_preview()

    def _cs_dst_scheme_changed(self, *_):
        """Another target scheme: every target table (also the typed ones) gets it."""
        from . import changesource as CS
        old, new = self._cs_prev_dst, self.cs_dst_scheme.currentData()
        self._cs_prev_dst = new
        if old and new and old != new:
            for ed in self._cs_edits.values():
                t = CS.split_table(ed.get("table") or "")
                if t and t[0].lower() == old.lower():
                    ed["table"] = "%s.%s" % (new, t[1])
                if ed.get("sql"):
                    ed["sql"] = CS.map_owner_sql(ed["sql"], {old: new})
        self._cs_invalidate()
        self._cs_preview()

    def _cs_mapping(self):
        a, b = self.cs_src_scheme.currentData(), self.cs_dst_scheme.currentData()
        return {a: b} if a and b else {}

    # ---- the layer table
    _CS_ROLE = Qt.ItemDataRole.UserRole + 11 if hasattr(Qt, "ItemDataRole") else Qt.UserRole + 11
    _CS_QUERY = _CS_ROLE + 1                         # the row is a query layer (its SQL is edited in Edit...)

    def _cs_items(self):
        return [self.cs_result.topLevelItem(i) for i in range(self.cs_result.topLevelItemCount())]

    def _cs_row(self, lid):
        return next((it for it in self._cs_items() if it.data(self.CS_LAYER, self._CS_ROLE) == lid), None)

    @staticmethod
    def _cs_flat(text):
        return " ".join((text or "").split())

    def _cs_set(self, it, col, text, full=None):
        it.setText(col, self._cs_flat(text) if col in (self.CS_STAB, self.CS_TTAB) else (text or ""))
        it.setToolTip(col, full if full is not None else (text or ""))

    def _cs_fill_rows(self):
        """One row per layer of the chosen scheme, ticked: its source table (query SQL) and filter."""
        from . import changesource as CS
        self.cs_result.blockSignals(True)
        self.cs_result.clear()
        flags = C.qenum(Qt, "ItemFlag", "ItemIsUserCheckable") | C.qenum(Qt, "ItemFlag", "ItemIsEditable")
        for l in self._cs_layers():
            v = CS.edit_values(l, "")
            it = QTreeWidgetItem(self.cs_result, [l.name()] + [""] * 5)
            it.setFlags(it.flags() | flags)
            it.setCheckState(self.CS_LAYER, C.qenum(Qt, "CheckState", "Checked"))
            it.setData(self.CS_LAYER, self._CS_ROLE, l.id())
            it.setData(self.CS_LAYER, self._CS_QUERY, bool(v["query"]))
            self._cs_set(it, self.CS_STAB, v["sql"] if v["query"] and v["sql"] else v["table"])
            self._cs_set(it, self.CS_SFILT, v["filter"])
        self.cs_result.blockSignals(False)
        self._cs_fit()
        self._cs_all_text()

    def _cs_fit(self):
        for i in range(len(self.CS_HEADERS)):
            self.cs_result.resizeColumnToContents(i)
            if i in (self.CS_STAB, self.CS_TTAB) and self.cs_result.columnWidth(i) > 420:
                self.cs_result.setColumnWidth(i, 420)          # long query SQL: full text in the tooltip

    def _cs_show_targets(self, results, final=False):
        """Target table / filter of each row from a preview or Check; Result: Check's full text."""
        from . import changesource as CS
        self.cs_result.blockSignals(True)
        rows = {it.data(self.CS_LAYER, self._CS_ROLE): it for it in self._cs_items()}
        for l, src, status, reason in results:
            it = rows.get(l.id())
            if it is None:
                continue
            v = CS.edit_values(l, src) if src else {"table": "", "sql": "", "filter": "", "query": False}
            ed = self._cs_edits.get(l.id(), {})
            table = v["sql"] if v["query"] and v["sql"] else v["table"]
            self._cs_set(it, self.CS_TTAB, table)
            self._cs_set(it, self.CS_TFILT, ed["filter"] if ed.get("filter") is not None else v["filter"])
            if final:
                text = status + (": " + reason if reason else "") + (" (edited)" if ed else "")
            elif ed:
                text = "EDITED - press Check"
            elif status == CS.FAIL:
                text = "(before Check) " + reason
            else:
                text = ""
            self._cs_set(it, self.CS_RES, text)
        self.cs_result.blockSignals(False)
        self._cs_fit()

    def _cs_preview(self):
        """Target tables, filters and query SQL as Check will make them - shown at once, nothing run on the
        target (catalog reads only)."""
        from . import changesource as CS
        to, layers = self._cs_conn(self.cs_to), self._cs_layers()
        if to is None or not layers:
            return None
        dom = self._cs_dom_request()
        try:
            with _Busy():
                res = CS.preview(layers, to, self._cs_mapping(), self._cs_conn(self.cs_from), self._cs_edits, dom)
        except Exception as e:
            self.status.setText("Preview failed: %s" % str(e).splitlines()[0][:200])
            return None
        self._cs_last = {r[0].id(): r[1] for r in res}
        self._cs_show_targets(res)
        if dom.get("found"):
            self._cs_dom_fill(dom.get("found"), dom.get("subtype", ()))
        return res

    def _cs_item_changed(self, it, col):
        """A tick, or a target table / filter typed in the table."""
        if col == self.CS_LAYER:
            self._cs_invalidate()
            self._cs_all_text()
            return
        if col not in (self.CS_TTAB, self.CS_TFILT):
            return
        lid = it.data(self.CS_LAYER, self._CS_ROLE)
        ed = self._cs_edits.setdefault(lid, {})
        text = it.text(col).strip()
        if col == self.CS_TTAB:
            if text:
                ed["table"] = text
            else:
                ed.pop("table", None)                  # emptied: back to what Check finds
        else:
            ed["filter"] = text
        if not any(v for k, v in ed.items() if k != "filter") and ed.get("filter") is None:
            self._cs_edits.pop(lid, None)
        self._cs_invalidate()
        self._cs_preview()

    def _cs_double_click(self, it, col):
        """Target table / filter: typed in place (a query layer's SQL in Edit...); Result: its full text."""
        if col == self.CS_RES and it.text(col):
            show_text(self, "Result - %s" % it.text(self.CS_LAYER), it.text(col))
        elif col == self.CS_TFILT or (col == self.CS_TTAB and not it.data(self.CS_LAYER, self._CS_QUERY)):
            if col == self.CS_TTAB:                    # the whole SQL, not the one-line view
                self.cs_result.blockSignals(True)
                it.setText(col, it.toolTip(col))
                self.cs_result.blockSignals(False)
            self.cs_result.editItem(it, col)
        else:
            self.cs_edit(it)

    def cs_edit(self, item=None):
        """Edit... / double-click: the target table, query SQL and filter of one layer, typed by hand."""
        from . import changesource as CS
        if item is None:
            sel = self.cs_result.selectedItems()
            item = sel[0] if sel else self.cs_result.currentItem()
        lid = item.data(self.CS_LAYER, self._CS_ROLE) if item is not None else None
        layer = next((l for l in self._cs_layers() if l.id() == lid), None)
        if layer is None:
            self.status.setText("Select a layer in the list to edit.")
            return None
        vals = CS.edit_values(layer, self._cs_last.get(lid, ""))
        if lid in self._cs_edits:
            vals.update({k: v for k, v in self._cs_edits[lid].items() if v is not None})
        res = self._cs_edit_dialog(layer.name(), vals)
        if res is None:
            return None
        if res:
            self._cs_edits[lid] = res
        else:
            self._cs_edits.pop(lid, None)
        self._cs_invalidate()
        self._cs_preview()
        return res

    def _cs_edit_dialog(self, name, vals):
        return edit_target(self, name, vals)

    def _cs_tick_changed(self, *_):
        self._cs_invalidate()
        self._cs_all_text()

    def _cs_all_text(self):
        """The button is on only when there are layers to tick."""
        self.btn_cs_all.setEnabled(bool(self._cs_items()))

    def _cs_toggle_all(self):
        on, off = C.qenum(Qt, "CheckState", "Checked"), C.qenum(Qt, "CheckState", "Unchecked")
        items = [it for it in self._cs_items() if it.data(self.CS_LAYER, self._CS_ROLE)]
        state = off if items and all(it.checkState(self.CS_LAYER) == on for it in items) else on   # all ticked -> clear
        self.cs_result.blockSignals(True)
        for it in items:
            it.setCheckState(self.CS_LAYER, state)
        self.cs_result.blockSignals(False)
        self._cs_tick_changed()

    def _cs_ticked(self):
        """The ticked layers of the table."""
        on = C.qenum(Qt, "CheckState", "Checked")
        ids = {it.data(self.CS_LAYER, self._CS_ROLE) for it in self._cs_items() if it.checkState(self.CS_LAYER) == on}
        return [l for l in self._cs_layers() if l.id() in ids]

    def _cs_invalidate(self, *_):
        self._cs_checked = None
        self.btn_cs_apply.setEnabled(False)

    # ---- Check / Apply / Undo
    def cs_check(self):
        from . import changesource as CS
        layers, to = self._cs_ticked(), self._cs_conn(self.cs_to)
        if to is None or not self._cs_layers():
            self.status.setText("Choose the source DB and the target DB.")
            return None
        if not layers:
            self.status.setText("Tick at least one layer.")
            return None
        if (to == self._cs_conn(self.cs_from) and all(k == v for k, v in self._cs_mapping().items())
                and not any(CS.needs_fixed(l) for l in layers) and not self.cs_dom.ticked() and not self._cs_edits):
            self.status.setText("Source and target are the same.")
            return None                                # (same connection: still refreshes the fixed options)
        try:
            with _Busy():
                dom = self._cs_dom_request()
                res = CS.check(layers, to, self._cs_mapping(), self._cs_conn(self.cs_from), self._cs_edits, dom)
        except Exception as e:
            self.status.setText("Check failed: %s" % str(e).splitlines()[0][:200])
            return None
        CS.clear_cache()                               # the next preview reads the catalog again
        self._cs_domains = dom
        self._cs_dom_fill(dom.get("found"), dom.get("subtype", ()))
        self._cs_last.update({r[0].id(): r[1] for r in res})
        self._cs_show_targets(res, final=True)
        self._cs_checked = res
        ok = sum(1 for r in res if r[2] != CS.FAIL)
        self.btn_cs_apply.setEnabled(ok > 0)
        self.status.setText("%d of %d layers can be moved." % (ok, len(res)))
        return res

    def cs_apply(self):
        from . import changesource as CS
        if not self._cs_checked:
            return None
        with _Busy():
            undo, res = CS.apply(self._cs_checked, self._cs_domains)
        self._cs_undo = undo
        self._cs_checked = None
        self._cs_show_targets(res, final=True)
        self.btn_cs_apply.setEnabled(False)
        self.btn_cs_undo.setEnabled(bool(undo))
        self.status.setText("%d of %d layers moved. Save the project to keep it." % (len(undo), len(res)))
        self.cs_refresh_keep()
        return res

    def cs_undo(self):
        from . import changesource as CS
        with _Busy():
            n = CS.revert(self._cs_undo)
        self._cs_undo = []
        self.btn_cs_undo.setEnabled(False)
        self.status.setText("%d layers back on their previous connection." % n)
        self.cs_refresh()

    def cs_refresh_keep(self):
        """After Apply: the source DB list shows the new counts; the results stay visible."""
        rows = [([it.text(c) for c in range(len(self.CS_HEADERS))], [it.toolTip(c) for c in range(len(self.CS_HEADERS))])
                for it in self._cs_items()]
        undo = self._cs_undo
        self.cs_refresh()
        self._cs_undo = undo
        self.btn_cs_undo.setEnabled(bool(undo))
        self.cs_result.blockSignals(True)
        self.cs_result.clear()
        for texts, tips in rows:                       # what happened, until another source is chosen
            it = QTreeWidgetItem(self.cs_result, texts)
            for c, t in enumerate(tips):
                it.setToolTip(c, t)
        self.cs_result.blockSignals(False)
        self._cs_all_text()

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
        grid.setColumnStretch(3, 1)
        lay.addLayout(grid)
        lay.addStretch(1)
        btns = QHBoxLayout()
        self.btn_fast = QPushButton("Restore defaults")
        self.btn_test = QPushButton("Run tests")
        btns.addWidget(self.btn_fast)
        btns.addWidget(self.btn_test)
        btns.addStretch(1)
        lay.addLayout(btns)

        self.parallel.valueChanged.connect(lambda v: (B.set_parallel_degree(v), self._changed()))
        self.scan_pct.valueChanged.connect(lambda v: (B.set_scan_percent(v), self._changed()))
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
        for g in (self.sch_grid, self.dom_grid):              # compact cells: more rows and columns on screen
            g.setWordWrap(False)
            g.setStyleSheet("QTableWidget::item { padding: 0px 3px; }")
            h = g.fontMetrics().height() + 10              # room for capitals and accents
            vh = g.verticalHeader()
            vh.setMinimumSectionSize(h)
            vh.setDefaultSectionSize(h)
            vh.setSectionResizeMode(C.qenum(QHeaderView, "ResizeMode", "Fixed"))
            g.horizontalHeader().setMinimumSectionSize(24)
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

    SCHEME_TAB, SOURCE_TAB = 3, 2

    def _tab_changed(self, i):
        if i == self.SCHEME_TAB:
            self.load_scheme()
        elif i == self.SOURCE_TAB:
            self.cs_refresh()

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
        if self.tabs.currentIndex() == self.SCHEME_TAB:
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
        self._changed()
        self.status.setText("Default settings restored for every ST Geometry layer.")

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
                types = {}
                try:
                    rows = self._table_rows(conn)
                    try:
                        for o, t, c, gt in conn.fetchall(TYPES_SQL):
                            types[(str(o).upper(), str(t).upper(), str(c).upper())] = gt
                    except Exception as e:
                        C.log("geometry types not readable (Polygons as shown for every table): %s" % e, "info")
                finally:
                    conn.close()
            self.tree.setSortingEnabled(False)
            for owner, table, col, n in rows:
                it = QTreeWidgetItem([str(owner), str(table), str(col), "" if n is None else str(n)])
                gt = types.get((str(owner).upper(), str(table).upper(), str(col).upper()))
                if gt:
                    it.setData(0, _TYPE_ROLE, str(gt))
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
        ga = self.geom_as.currentData() if may_hold_polygons(it) else ""
        if ga:
            u.setParam("stgeomas", ga)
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
