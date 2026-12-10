# -*- coding: utf-8 -*-
"""Fast attribute table (2.4): opens at once on layers with millions of features, reads more only when
asked, never freezes QGIS. Read only (the plugin never writes).

How it is fast
  * The table holds only feature ids (one int per row). Ids are read by a background thread
    (_IdLoader): the first page at once, more with *Load next* / scrolling to the end, or all with
    *Load all* - the GUI stays responsive and the read can be stopped.
  * Attribute values are read only for the rows on screen, in blocks of 200 ids, by another
    background thread (_BlockFetcher, a feature-id request: `OBJECTID IN (...)` on ST Geometry
    layers), and kept in a bounded cache.
  * Sorting reads one column (with the ids) for every filtered feature, in the background, and sorts
    there.

Everything goes through the layer's own feature source (QgsVectorLayerFeatureSource), so the layer
filter, virtual (expression) fields, joins, value maps (domain descriptions), conditional formatting
and actions work as in QGIS's attribute table. Works for any vector layer, not only ST Geometry.
"""

import os
import threading
import time

from qgis.core import (QgsApplication, QgsExpression, QgsExpressionContext, QgsExpressionContextUtils,
                       QgsExpressionContextScope, QgsFeature, QgsFeatureRequest, QgsSettings,
                       QgsVectorLayerFeatureSource, QgsConditionalStyle, QgsAttributeTableConfig)
from qgis.gui import QgsDockWidget
from qgis.PyQt.QtCore import (Qt, QAbstractTableModel, QModelIndex, QThread, QTimer, QItemSelection,
                              QItemSelectionModel, QItemSelectionRange, pyqtSignal, QUrl)
from qgis.PyQt.QtGui import QDesktopServices
from qgis.PyQt.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QToolBar, QTableView, QToolButton,
                                 QMenu, QLabel, QSpinBox, QLineEdit, QProgressBar, QAbstractItemView,
                                 QApplication, QSplitter, QInputDialog, QHeaderView, QMessageBox)

try:
    from qgis.PyQt.QtGui import QAction, QActionGroup
except ImportError:
    from qgis.PyQt.QtWidgets import QAction, QActionGroup

from . import compat as C

PAGE_KEY = "stgeometry/fast_table_page"
DEFAULT_PAGE = 1000
BLOCK = 200                 # attribute rows read per request (rows on screen + around)
CACHE_ROWS = 60000          # attribute rows kept in memory (oldest dropped first)
CHUNK_IDS = 5000            # ids handed to the GUI per signal (or every 0.25 s)

_ALIVE = []                 # threads still finishing after their table was closed


def _icon(name):
    return QgsApplication.getThemeIcon(name)


def _is_null(v):
    if v is None:
        return True
    n = getattr(v, "isNull", None)
    if n is not None:
        try:
            return bool(n())
        except Exception:
            return False
    return False


def _keep_alive(t):
    """A QThread must not be destroyed while it runs: keep it until it ends."""
    if t is None:
        return
    _ALIVE.append(t)

    def gone():
        try:
            _ALIVE.remove(t)
        except ValueError:
            pass
    t.finished.connect(gone)
    if t.isFinished():
        gone()


# ===================================================================== background threads
class _IdLoader(QThread):
    """Reads the ids of the filtered features, as many as asked (want), keeping the read open in between."""
    chunk = pyqtSignal(object)        # list of ids
    done = pyqtSignal(bool)           # True: every id read
    failed = pyqtSignal(str)

    ALL = 1 << 62

    def __init__(self, source, request):
        super().__init__()
        self._source = source
        self._req = request
        self._cond = threading.Condition()
        self._want = 0
        self._got = 0
        self._stop = False

    def want(self, n):
        with self._cond:
            self._want = max(self._want, int(n))
            self._cond.notify_all()

    def pause(self):
        with self._cond:
            self._want = self._got
            self._cond.notify_all()

    def stop(self):
        with self._cond:
            self._stop = True
            self._cond.notify_all()

    def busy(self):
        with self._cond:
            return self._got < self._want and not self._stop

    def run(self):
        it = None
        try:
            it = self._source.getFeatures(self._req)
            f = QgsFeature()
            buf = []
            t = time.time()
            while True:
                with self._cond:
                    while self._got >= self._want and not self._stop:
                        self._cond.wait()
                    if self._stop:
                        return
                ended = False
                while True:
                    with self._cond:
                        if self._stop or self._got >= self._want:
                            break
                    if not it.nextFeature(f):
                        ended = True
                        break
                    buf.append(f.id())
                    with self._cond:
                        self._got += 1
                    if len(buf) >= CHUNK_IDS or time.time() - t > 0.25:
                        self.chunk.emit(buf)
                        buf, t = [], time.time()
                if buf:
                    self.chunk.emit(buf)
                    buf, t = [], time.time()
                if ended:
                    self.done.emit(True)
                    return
                if not self._stop:
                    self.done.emit(False)          # paused: asked rows read, more on request
        except Exception as e:
            self.failed.emit(str(e))
        finally:
            if it is not None:
                try:
                    it.close()
                except Exception:
                    pass


class _SortLoader(QThread):
    """Reads one column for every filtered feature and sorts the ids by it (NULLs last)."""
    progress = pyqtSignal(int)
    done = pyqtSignal(object)        # sorted ids
    failed = pyqtSignal(str)

    def __init__(self, source, request, field_index, descending):
        super().__init__()
        self._source = source
        self._req = request
        self._fi = field_index
        self._desc = descending
        self._stop = False

    def stop(self):
        self._stop = True

    def run(self):
        it = None
        try:
            it = self._source.getFeatures(self._req)
            f = QgsFeature()
            vals, nulls = [], []
            fi = self._fi
            n = 0
            while it.nextFeature(f):
                if self._stop:
                    return
                v = f.attribute(fi)
                if _is_null(v):
                    nulls.append(f.id())
                else:
                    vals.append((v, f.id()))
                n += 1
                if not n % 20000:
                    self.progress.emit(n)
            if self._stop:
                return
            if vals and all(isinstance(v, str) for v, _ in vals[:1000]):
                key = (lambda p: (p[0].casefold() if isinstance(p[0], str) else str(p[0]).casefold(), p[1]))
            else:
                key = (lambda p: p)
            try:
                vals.sort(key=key, reverse=self._desc)
            except TypeError:                              # mixed types: as text
                vals.sort(key=lambda p: (str(p[0]), p[1]), reverse=self._desc)
            self.done.emit([fid for _, fid in vals] + nulls)
        except Exception as e:
            self.failed.emit(str(e))
        finally:
            if it is not None:
                try:
                    it.close()
                except Exception:
                    pass


class _BlockFetcher(QThread):
    """Reads the attributes of blocks of ids (the rows on screen); the newest request first."""
    ready = pyqtSignal(int, int, object)     # data generation, block number, {fid: attributes}
    failed = pyqtSignal(str)

    def __init__(self):
        super().__init__()
        self._cond = threading.Condition()
        self._jobs = []
        self._stop = False
        self._source = None
        self._gen = 0

    def set_source(self, source, gen):
        with self._cond:
            self._source, self._gen = source, gen
            self._jobs = []

    def request(self, gen, block, fids):
        with self._cond:
            self._jobs.append((gen, block, fids))
            self._cond.notify_all()

    def stop(self):
        with self._cond:
            self._stop = True
            self._cond.notify_all()

    def run(self):
        while True:
            with self._cond:
                while not self._jobs and not self._stop:
                    self._cond.wait()
                if self._stop:
                    return
                gen, block, fids = self._jobs.pop()         # newest first: the rows the user looks at now
                if gen != self._gen:
                    continue
                source = self._source
            out = {}
            try:
                req = QgsFeatureRequest().setFilterFids(fids)
                req.setFlags(C.FLAG_NO_GEOMETRY)
                f = QgsFeature()
                it = source.getFeatures(req)
                while it.nextFeature(f):
                    out[f.id()] = f.attributes()
                it.close()
            except Exception as e:
                self.failed.emit(str(e))
            self.ready.emit(gen, block, out)


# ===================================================================== model
class FastTableModel(QAbstractTableModel):
    def __init__(self, table):
        super().__init__()
        self.t = table
        self.layer = table.layer
        self.fids = []
        self.cache = {}
        self.data_gen = 0
        self.order_gen = 0
        self._pending = set()
        self._queued = set()
        self._row_of = None
        self._flush_timer = QTimer()
        self._flush_timer.setSingleShot(True)
        self._flush_timer.setInterval(0)
        self._flush_timer.timeout.connect(self._flush)
        self.cols = []
        self._styles = {}
        self.refresh_fields()
        self.refresh_styles()

    # ------------------------------------------------------------ setup
    def refresh_fields(self):
        """Fields, visible columns (the layer's attribute table configuration) and value formatters."""
        lyr = self.layer
        self.fields = lyr.fields()
        cfg = lyr.attributeTableConfig()
        if cfg.isEmpty():
            cfg.update(self.fields)
        field_type = C.qenum(QgsAttributeTableConfig, "Type", "Field")
        cols, widths = [], []
        for c in cfg.columns():
            if c.type != field_type or c.hidden:
                continue
            fi = self.fields.lookupField(c.name)
            if fi >= 0:
                cols.append(fi)
                widths.append(c.width)
        if not cols:
            cols, widths = list(range(self.fields.count())), [-1] * self.fields.count()
        self.beginResetModel()
        self.cols = cols
        self.widths = widths
        reg = QgsApplication.fieldFormatterRegistry()
        self._fmt = {}
        for fi in range(self.fields.count()):
            setup = lyr.editorWidgetSetup(fi)
            fm = reg.fieldFormatter(setup.type())
            cfgw = setup.config()
            try:
                cache = fm.createCache(lyr, fi, cfgw)
            except Exception:
                cache = None
            self._fmt[fi] = (fm, cfgw, cache, {})
        self._numeric = {fi: self.fields.at(fi).isNumeric() for fi in range(self.fields.count())}
        self.endResetModel()

    def refresh_styles(self):
        cs = self.layer.conditionalStyles()
        self._row_rules = list(cs.rowStyles())
        self._field_rules = {}
        for fi in range(self.fields.count()):
            r = list(cs.fieldStyles(self.fields.at(fi).name()))
            if r:
                self._field_rules[fi] = r
        self._has_styles = bool(self._row_rules or self._field_rules)
        self._styles = {}
        self._ctx = QgsExpressionContext(QgsExpressionContextUtils.globalProjectLayerScopes(self.layer))
        if self.fids:
            self._changed_all()

    # ------------------------------------------------------------ ids
    def reset(self, fids=None):
        self.beginResetModel()
        self.fids = list(fids or [])
        self._row_of = None
        self.order_gen += 1
        self._pending.clear()
        self.endResetModel()

    def clear_cache(self):
        self.data_gen += 1
        self.cache = {}
        self._styles = {}
        self._pending.clear()
        return self.data_gen

    def append(self, ids):
        if not ids:
            return
        n = len(self.fids)
        self.beginInsertRows(QModelIndex(), n, n + len(ids) - 1)
        self.fids.extend(ids)
        if self._row_of is not None:
            ro = self._row_of
            for i, f in enumerate(ids, n):
                ro[f] = i
        self.endInsertRows()

    def row_of(self):
        if self._row_of is None:
            self._row_of = {f: i for i, f in enumerate(self.fids)}
        return self._row_of

    # ------------------------------------------------------------ attributes (on demand)
    def _need(self, row):
        b = row // BLOCK
        if b in self._pending:
            return
        self._pending.add(b)
        self._queued.add(b)
        if not self._flush_timer.isActive():
            self._flush_timer.start()

    def _flush(self):
        q, self._queued = self._queued, set()
        for b in sorted(q):
            ids = [f for f in self.fids[b * BLOCK:(b + 1) * BLOCK] if f not in self.cache]
            if ids:
                self.t.fetcher.request(self.data_gen, b, ids)
            else:
                self._pending.discard(b)

    def on_block(self, gen, block, data):
        if gen != self.data_gen:
            return
        cache = self.cache
        cache.update(data)
        self._pending.discard(block)
        # ids not returned (deleted meanwhile): an empty row instead of reading them again and again
        for f in self.fids[block * BLOCK:(block + 1) * BLOCK]:
            if f not in cache:
                cache[f] = [None] * self.fields.count()
        over = len(cache) - CACHE_ROWS
        if over > 0:
            it = iter(cache)
            drop = [next(it) for _ in range(over)]
            for k in drop:
                del cache[k]
                self._styles.pop(k, None)
        top = block * BLOCK
        bottom = min(len(self.fids), top + BLOCK) - 1
        if bottom >= top and self.cols:
            self.dataChanged.emit(self.index(top, 0), self.index(bottom, len(self.cols) - 1))
        self.t.first_values()

    def attrs(self, fid):
        return self.cache.get(fid)

    def ensure(self, fids):
        """Attributes of these ids now (copy, form): read in the GUI thread what is not cached."""
        missing = [f for f in fids if f not in self.cache]
        for i in range(0, len(missing), 1000):
            req = QgsFeatureRequest().setFilterFids(missing[i:i + 1000])
            req.setFlags(C.FLAG_NO_GEOMETRY)
            for f in self.layer.getFeatures(req):
                self.cache[f.id()] = f.attributes()

    def text(self, fi, v):
        fm, cfg, cache, memo = self._fmt[fi]
        try:
            return memo[v]
        except (KeyError, TypeError):
            pass
        try:
            s = fm.representValue(self.layer, fi, cfg, cache, v)
        except Exception:
            s = QgsApplication.nullRepresentation() if _is_null(v) else str(v)
        try:
            if len(memo) < 20000:
                memo[v] = s
        except TypeError:
            pass
        return s

    def _style(self, fid, attrs, fi):
        st = self._styles.get(fid)
        if st is None:
            if len(self._styles) > 5000:
                self._styles = {}
            ft = QgsFeature(self.fields, fid)
            ft.setAttributes(attrs)
            self._ctx.setFeature(ft)
            row = QgsConditionalStyle.compressStyles(
                QgsConditionalStyle.matchingConditionalStyles(self._row_rules, None, self._ctx)) \
                if self._row_rules else None
            per = {}
            for f, rules in self._field_rules.items():
                m = QgsConditionalStyle.matchingConditionalStyles(rules, attrs[f], self._ctx)
                if m:
                    per[f] = QgsConditionalStyle.compressStyles(([row] if row is not None and row.isValid() else [])
                                                                + list(m))
            st = self._styles[fid] = (row, per)
        row, per = st
        s = per.get(fi, row)
        return s if s is not None and s.isValid() else None

    # ------------------------------------------------------------ Qt model
    def rowCount(self, parent=QModelIndex()):  # noqa: N802
        return 0 if parent.isValid() else len(self.fids)

    def columnCount(self, parent=QModelIndex()):  # noqa: N802
        return 0 if parent.isValid() else len(self.cols)

    def flags(self, index):
        return Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        row = index.row()
        try:
            fid = self.fids[row]
        except IndexError:
            return None
        attrs = self.cache.get(fid)
        fi = self.cols[index.column()]
        if role == Qt.ItemDataRole.DisplayRole or role == Qt.ItemDataRole.ToolTipRole:
            if attrs is None:
                self._need(row)
                return None
            return self.text(fi, attrs[fi])
        if role == Qt.ItemDataRole.TextAlignmentRole:
            if self._numeric.get(fi):
                return int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            return int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        if attrs is None or not self._has_styles:
            return None
        if role == Qt.ItemDataRole.BackgroundRole:
            s = self._style(fid, attrs, fi)
            return s.backgroundColor() if s is not None and s.validBackgroundColor() else None
        if role == Qt.ItemDataRole.ForegroundRole:
            s = self._style(fid, attrs, fi)
            return s.textColor() if s is not None and s.validTextColor() else None
        if role == Qt.ItemDataRole.FontRole:
            s = self._style(fid, attrs, fi)
            return s.font() if s is not None else None
        if role == Qt.ItemDataRole.DecorationRole:
            s = self._style(fid, attrs, fi)
            if s is not None and not s.icon().isNull():
                return s.icon()
        return None

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):  # noqa: N802
        if orientation == Qt.Orientation.Horizontal:
            if 0 <= section < len(self.cols):
                fld = self.fields.at(self.cols[section])
                if role == Qt.ItemDataRole.DisplayRole:
                    return fld.displayName()
                if role == Qt.ItemDataRole.ToolTipRole:
                    return "%s (%s)" % (fld.name(), fld.typeName())
            return None
        if role == Qt.ItemDataRole.DisplayRole:
            return section + 1
        return None

    def canFetchMore(self, parent=QModelIndex()):  # noqa: N802
        return not parent.isValid() and self.t.can_load_more()

    def fetchMore(self, parent=QModelIndex()):  # noqa: N802
        if not parent.isValid():
            self.t.load_more()

    def _changed_all(self):
        if self.fids and self.cols:
            self.dataChanged.emit(self.index(0, 0), self.index(len(self.fids) - 1, len(self.cols) - 1))


# ===================================================================== the table
MODE_ALL, MODE_SELECTED, MODE_VISIBLE, MODE_FIELD, MODE_EXPR = range(5)
MODE_TEXT = {MODE_ALL: "Show All Features", MODE_SELECTED: "Show Selected Features",
             MODE_VISIBLE: "Show Features Visible on Map", MODE_FIELD: "Field Filter",
             MODE_EXPR: "Advanced Filter (Expression)"}


class FastAttributeTable(QWidget):
    titleChanged = pyqtSignal(str)

    def __init__(self, iface, layer, parent=None):
        super().__init__(parent)
        self.iface = iface
        self.layer = layer
        self.canvas = iface.mapCanvas() if iface is not None else None
        self.mode = MODE_ALL
        self.filter_field = -1
        self.expression = ""
        self.sort_col = None              # field index
        self.sort_desc = False
        self.move_top = False
        self.complete = False
        self.loader = None
        self.sorter = None
        self.total = -1
        self.error = ""
        self._after_complete = []
        self._syncing = False
        self._sized = False
        self._closed = False
        self._cf_widget = None
        self._dialogs = []

        self.fetcher = _BlockFetcher()
        self.model = FastTableModel(self)
        self.fetcher.ready.connect(self.model.on_block)
        self.fetcher.failed.connect(lambda m: C.log("Fast table: %s" % m, "warning"))
        self.fetcher.start()

        self._build_ui()
        self._connect_layer()
        self.reload()

    # ------------------------------------------------------------ UI
    def _act(self, icon, text, slot, shortcut=None, checkable=False):
        a = QAction(_icon(icon), text, self)
        a.setToolTip(text + (" (%s)" % shortcut if shortcut else ""))
        if shortcut:
            a.setShortcut(shortcut)
            a.setShortcutContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        a.setCheckable(checkable)
        a.triggered.connect(slot)
        self.addAction(a)
        return a

    def _build_ui(self):
        lay = QVBoxLayout(self)
        lay.setContentsMargins(2, 2, 2, 2)
        lay.setSpacing(2)
        tb = QToolBar()
        tb.setIconSize(tb.iconSize() * 0.8)
        self.toolbar = tb
        self.a_reload = self._act("/mActionRefresh.svg", "Reload the table", self.reload, "F5")
        self.a_copy = self._act("/mActionEditCopy.svg", "Copy selected rows to clipboard", self.copy_selected, "Ctrl+C")
        tb.addAction(self.a_reload)
        tb.addAction(self.a_copy)
        tb.addSeparator()
        self.a_sel_expr = self._act("/mIconExpressionSelect.svg", "Select features using an expression",
                                    self.select_by_expression, "Ctrl+E")
        self.a_sel_all = self._act("/mActionSelectAll.svg", "Select all", self.select_all, "Ctrl+A")
        self.a_invert = self._act("/mActionInvertSelection.svg", "Invert selection", self.invert_selection, "Ctrl+R")
        self.a_deselect = self._act("/mActionDeselectActiveLayer.svg", "Deselect all", self.deselect_all,
                                    "Ctrl+Shift+A")
        self.a_form = self._act("/mActionFilter2.svg", "Select features using a form", self.select_by_form, "Ctrl+F")
        self.a_top = self._act("/mActionSelectedToTop.svg", "Move selection to top", self.toggle_top, "Ctrl+T", True)
        self.a_pan = self._act("/mActionPanToSelected.svg", "Pan map to the selected rows", self.pan_selected, "Ctrl+P")
        self.a_zoom = self._act("/mActionZoomToSelected.svg", "Zoom map to the selected rows", self.zoom_selected,
                                "Ctrl+J")
        for a in (self.a_sel_expr, self.a_sel_all, self.a_invert, self.a_deselect, self.a_form, self.a_top,
                  self.a_pan, self.a_zoom):
            tb.addAction(a)
        tb.addSeparator()
        self.a_columns = self._act("/mActionEditTable.svg", "Organize columns", self.organize_columns)
        self.a_cond = self._act("/mActionConditionalFormatting.svg", "Conditional formatting",
                                self.toggle_conditional, None, True)
        tb.addAction(self.a_columns)
        tb.addAction(self.a_cond)
        self.actions_btn = QToolButton()
        self.actions_btn.setIcon(_icon("/mAction.svg"))
        self.actions_btn.setToolTip("Actions (layer scope)")
        self.actions_btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.actions_menu = QMenu(self.actions_btn)
        self.actions_menu.aboutToShow.connect(self._fill_layer_actions)
        self.actions_btn.setMenu(self.actions_menu)
        tb.addWidget(self.actions_btn)
        tb.addSeparator()
        self.a_help = self._act("/mActionHelpContents.svg", "Help", self.open_help)
        self.a_dock = self._act("/mDockify.svg", "Dock / undock the attribute table", self.toggle_dock)
        tb.addAction(self.a_help)
        tb.addAction(self.a_dock)
        lay.addWidget(tb)

        self.view = QTableView()
        self.view.setModel(self.model)
        self.view.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.view.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.view.setAlternatingRowColors(True)
        self.view.setWordWrap(False)
        self.view.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.view.customContextMenuRequested.connect(self._cell_menu)
        self.view.doubleClicked.connect(lambda ix: self.open_form(self._fid_at(ix.row())))
        vh = self.view.verticalHeader()
        vh.setSectionResizeMode(QHeaderView.ResizeMode.Fixed)          # millions of rows: no per-row sizing
        vh.setDefaultSectionSize(self.view.fontMetrics().height() + 8)
        hh = self.view.horizontalHeader()
        hh.setSectionsClickable(True)
        hh.setSortIndicatorShown(False)
        hh.setHighlightSections(False)
        hh.setResizeContentsPrecision(60)
        hh.sectionClicked.connect(self._header_clicked)
        hh.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        hh.customContextMenuRequested.connect(self._header_menu)
        self.view.selectionModel().selectionChanged.connect(self._view_selection_changed)
        self.split = QSplitter()
        self.split.addWidget(self.view)
        lay.addWidget(self.split, 1)

        bottom = QHBoxLayout()
        self.filter_btn = QToolButton()
        self.filter_btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.filter_btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.filter_btn.setIcon(_icon("/mActionOpenTable.svg"))
        self.filter_menu = QMenu(self.filter_btn)
        self.filter_menu.aboutToShow.connect(self._fill_filter_menu)
        self.filter_btn.setMenu(self.filter_menu)
        bottom.addWidget(self.filter_btn)
        self.filter_edit = QLineEdit()
        self.filter_edit.setClearButtonEnabled(True)
        self.filter_edit.hide()
        self._filter_timer = QTimer(self)
        self._filter_timer.setSingleShot(True)
        self._filter_timer.setInterval(500)
        self._filter_timer.timeout.connect(self._apply_filter_text)
        self.filter_edit.textEdited.connect(lambda _t: self._filter_timer.start())
        self.filter_edit.returnPressed.connect(self._apply_filter_text)
        bottom.addWidget(self.filter_edit, 1)
        self.a_save_expr = QToolButton()
        self.a_save_expr.setIcon(_icon("/mActionHandleStoreFilterExpressionUnchecked.svg"))
        self.a_save_expr.setToolTip("Save the filter expression (stored filter expressions of the layer)")
        self.a_save_expr.clicked.connect(self.store_expression)
        self.a_save_expr.hide()
        bottom.addWidget(self.a_save_expr)
        bottom.addStretch(1)
        self.progress = QProgressBar()
        self.progress.setMaximumWidth(220)
        self.progress.setMaximumHeight(16)
        self.progress.setTextVisible(False)
        self.progress.hide()
        bottom.addWidget(self.progress)
        self.status = QLabel()
        bottom.addWidget(self.status)
        # page controls (bottom right, always visible): the part QGIS's own table does not have
        self.page = QSpinBox()
        self.page.setRange(100, 1000000)
        self.page.setSingleStep(1000)
        self.page.setGroupSeparatorShown(True)
        try:
            self.page.setValue(int(QgsSettings().value(PAGE_KEY, DEFAULT_PAGE)))
        except (TypeError, ValueError):
            self.page.setValue(DEFAULT_PAGE)
        self.page.setToolTip("Page: rows read when the table opens and by each 'Load next'.")
        self.page.valueChanged.connect(lambda v: QgsSettings().setValue(PAGE_KEY, int(v)))
        bottom.addWidget(QLabel("Page:"))
        bottom.addWidget(self.page)
        self.a_more = self._act("/mActionAdd.svg", "Load next page", self.load_more, "Ctrl+N")
        self.a_all = self._act("/mActionFileOpen.svg", "Load all (in the background)", self.load_all, "Ctrl+L")
        self.a_stop = self._act("/mTaskCancel.svg", "Stop loading", self.stop_loading, "Esc")
        for a, t in ((self.a_more, "Load next"), (self.a_all, "Load all"), (self.a_stop, "Stop")):
            a.setText(t)
            b = QToolButton()
            b.setDefaultAction(a)
            b.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
            b.setAutoRaise(True)
            bottom.addWidget(b)
        lay.addLayout(bottom)
        self._update_filter_button()

        self._reload_timer = QTimer(self)
        self._reload_timer.setSingleShot(True)
        self._reload_timer.setInterval(400)
        self._reload_timer.timeout.connect(self.reload)

    def _connect_layer(self):
        lyr = self.layer
        lyr.selectionChanged.connect(self._layer_selection_changed)
        lyr.subsetStringChanged.connect(self.reload)
        lyr.willBeDeleted.connect(self._layer_gone)
        try:
            lyr.dataSourceChanged.connect(self.reload)
        except Exception:
            pass
        try:
            lyr.conditionalStyles().rulesUpdated.connect(lambda *_: self.model.refresh_styles())
        except Exception:
            pass
        lyr.nameChanged.connect(self._update_status)
        if self.canvas is not None:
            self.canvas.extentsChanged.connect(self._extent_changed)

    def _disconnect_layer(self):
        lyr = self.layer
        for sig, slot in ((lyr.selectionChanged, self._layer_selection_changed), (lyr.subsetStringChanged, self.reload),
                          (lyr.willBeDeleted, self._layer_gone), (lyr.nameChanged, self._update_status)):
            try:
                sig.disconnect(slot)
            except Exception:
                pass
        try:
            lyr.dataSourceChanged.disconnect(self.reload)
        except Exception:
            pass
        if self.canvas is not None:
            try:
                self.canvas.extentsChanged.disconnect(self._extent_changed)
            except Exception:
                pass

    # ------------------------------------------------------------ requests
    def _context(self):
        return QgsExpressionContext(QgsExpressionContextUtils.globalProjectLayerScopes(self.layer))

    def filter_expression(self):
        return self.expression if self.mode in (MODE_FIELD, MODE_EXPR) else ""

    def _request(self, attrs=()):
        """The table's filter as a feature request reading only ids (+ the given attributes)."""
        req = QgsFeatureRequest()
        need_geom = False
        sub = set(attrs)
        if self.mode == MODE_SELECTED:
            req.setFilterFids(self.layer.selectedFeatureIds())
        elif self.mode == MODE_VISIBLE and self.canvas is not None and self.layer.isSpatial():
            rect = self.canvas.mapSettings().mapToLayerCoordinates(self.layer, self.canvas.extent())
            req.setFilterRect(rect)
        expr = self.filter_expression()
        if expr:
            e = QgsExpression(expr)
            req.setFilterExpression(expr)
            req.setExpressionContext(self._context())
            need_geom = e.needsGeometry()
            sub.update(e.referencedAttributeIndexes(self.layer.fields()))
        if not need_geom:
            req.setFlags(C.FLAG_NO_GEOMETRY)
        req.setSubsetOfAttributes(sorted(sub))
        return req

    # ------------------------------------------------------------ loading
    def _stop_threads(self):
        for t in (self.loader, self.sorter):
            if t is not None:
                for sig in (t.done, t.failed):
                    try:
                        sig.disconnect()
                    except Exception:
                        pass
                try:
                    t.chunk.disconnect()
                except Exception:
                    pass
                try:
                    t.progress.disconnect()
                except Exception:
                    pass
                t.stop()
                _keep_alive(t)
        self.loader = self.sorter = None

    def reload(self, *_):
        """Start again: the table's filter, sort and the layer's current data."""
        if self._closed:
            return
        self._stop_threads()
        self.complete = False
        self.error = ""
        self._after_complete = []
        self.model.reset([])
        gen = self.model.clear_cache()
        self.fetcher.set_source(QgsVectorLayerFeatureSource(self.layer), gen)
        try:
            self.total = int(self.layer.featureCount())
        except Exception:
            self.total = -1
        if self.mode == MODE_SELECTED and not self.layer.selectedFeatureCount():
            self.complete = True
            self._update_status()
            return
        if self.sort_col is not None:
            self._start_sort()
            return
        self.loader = _IdLoader(QgsVectorLayerFeatureSource(self.layer), self._request())
        self.loader.chunk.connect(self._on_ids)
        self.loader.done.connect(self._on_ids_done)
        self.loader.failed.connect(self._on_failed)
        self.loader.start()
        self.loader.want(self.page.value())
        self._update_status()

    def can_load_more(self):
        return (not self.complete and self.loader is not None and not self.loader.busy()
                and self.sorter is None)

    def load_more(self, *_):
        if self.complete or self.loader is None:
            return
        self.loader.want(len(self.model.fids) + self.page.value())
        self._update_status()

    def load_all(self, *_):
        if self.complete or self.loader is None:
            return
        self.loader.want(_IdLoader.ALL)
        self._update_status()

    def stop_loading(self, *_):
        if self.sorter is not None:
            self.sort_col = None
            self.view.horizontalHeader().setSortIndicatorShown(False)
            self.reload()
            return
        if self.loader is not None:
            self.loader.pause()
        self._after_complete = []
        self._update_status()

    def _on_ids(self, ids):
        sel = self.layer.selectedFeatureIds() if self.layer.selectedFeatureCount() else None
        n0 = len(self.model.fids)
        self.model.append(ids)
        if sel:
            s = set(sel)
            rows = [n0 + i for i, f in enumerate(ids) if f in s]
            if rows:
                self._select_rows(rows, clear=False)
        if self.move_top and sel:
            self._apply_top()
        self._update_status()

    def _on_ids_done(self, complete):
        if complete:
            self.complete = True
            cbs, self._after_complete = self._after_complete, []
            for cb in cbs:
                cb()
        self._update_status()

    def _on_failed(self, msg):
        self.error = msg
        C.log("Fast table (%s): %s" % (self.layer.name(), msg), "warning")
        self._update_status()

    def _when_complete(self, cb, what):
        """Run cb once every id of the filtered features is read (read them all first if needed)."""
        if self.complete:
            cb()
            return
        self._after_complete.append(cb)
        self.status.setText(what)
        if self.loader is not None:
            self.loader.want(_IdLoader.ALL)
        self._update_status()

    def first_values(self):
        if not self._sized and self.model.cache:
            self._sized = True
            hh = self.view.horizontalHeader()
            for c, w in enumerate(self.model.widths):
                if w is not None and w > 0:
                    hh.resizeSection(c, w)
                else:
                    self.view.resizeColumnToContents(c)
                    if hh.sectionSize(c) > 300:
                        hh.resizeSection(c, 300)

    # ------------------------------------------------------------ status
    def _update_status(self, *_):
        if self._closed:
            return
        n = len(self.model.fids)
        busy = (self.loader is not None and self.loader.busy()) or self.sorter is not None
        if self.complete:
            filtered = "%d" % n
        elif self.mode == MODE_ALL and self.total >= 0:
            filtered = "%d" % self.total
        else:
            filtered = "%d+" % n if n else "?"
        title = "%s — Features Total: %s, Filtered: %s, Selected: %d" % (
            self.layer.name(), "%d" % self.total if self.total >= 0 else "?", filtered,
            self.layer.selectedFeatureCount())
        self.titleChanged.emit(title + " (fast table)")
        if self.error:
            msg = "Error: %s" % self.error
        elif self.sorter is not None:
            msg = "Sorting (reading the column for every feature)..."
        elif self.complete:
            msg = "All %s rows" % format(n, ",")
        else:
            of = self.total if self.mode == MODE_ALL and self.total >= 0 else None
            msg = "Loaded %s%s" % (format(n, ","), " of %s" % format(of, ",") if of is not None else "")
            msg += " - loading..." if busy else " - Load next / Load all for more"
        self.status.setText(msg)
        self.progress.setVisible(bool(busy))
        if busy:
            of = self.total if self.mode == MODE_ALL and self.total > 0 and self.sorter is None else 0
            self.progress.setRange(0, of)
            if of:
                self.progress.setValue(min(n, of))
        self.a_more.setEnabled(not self.complete and self.sorter is None)
        self.a_all.setEnabled(not self.complete and self.sorter is None)
        self.a_stop.setEnabled(bool(busy))

    # ------------------------------------------------------------ sorting
    def _header_clicked(self, section):
        fi = self.model.cols[section]
        if self.sort_col == fi:
            self.sort_desc = not self.sort_desc
        else:
            self.sort_col, self.sort_desc = fi, False
        self.reload()

    def sort_by(self, fi, desc):
        self.sort_col, self.sort_desc = fi, desc
        self.reload()

    def _start_sort(self):
        req = self._request([self.sort_col])
        self.sorter = _SortLoader(QgsVectorLayerFeatureSource(self.layer), req, self.sort_col, self.sort_desc)
        self.sorter.progress.connect(lambda n: (self.status.setText("Sorting: %s rows read..." % format(n, ","))))
        self.sorter.done.connect(self._on_sorted)
        self.sorter.failed.connect(self._on_sort_failed)
        self.sorter.start()
        hh = self.view.horizontalHeader()
        if self.sort_col in self.model.cols:
            hh.setSortIndicatorShown(True)
            hh.setSortIndicator(self.model.cols.index(self.sort_col),
                                Qt.SortOrder.DescendingOrder if self.sort_desc else Qt.SortOrder.AscendingOrder)
        self._update_status()

    def _on_sorted(self, fids):
        self.sorter = None
        self.complete = True
        self.model.reset(fids)
        if self.move_top:
            self._apply_top()
        else:
            self._sync_from_layer()
        self._update_status()

    def _on_sort_failed(self, msg):
        self.sorter = None
        self.sort_col = None
        self.view.horizontalHeader().setSortIndicatorShown(False)
        self._on_failed("sort: " + msg)

    # ------------------------------------------------------------ selection (layer <-> table)
    def _fid_at(self, row):
        try:
            return self.model.fids[row]
        except (IndexError, TypeError):
            return None

    def _selected_rows(self):
        rows = set()
        for r in self.view.selectionModel().selection():
            rows.update(range(r.top(), r.bottom() + 1))
        return sorted(rows)

    def _select_rows(self, rows, clear=True):
        sm = self.view.selectionModel()
        sel = QItemSelection()
        last = self.model.columnCount() - 1
        if last >= 0:
            rows = sorted(rows)
            i = 0
            while i < len(rows):
                j = i
                while j + 1 < len(rows) and rows[j + 1] == rows[j] + 1:
                    j += 1
                sel.append(QItemSelectionRange(self.model.index(rows[i], 0), self.model.index(rows[j], last)))
                i = j + 1
        flags = QItemSelectionModel.SelectionFlag.Rows | (
            QItemSelectionModel.SelectionFlag.ClearAndSelect if clear else QItemSelectionModel.SelectionFlag.Select)
        self._syncing = True
        try:
            sm.select(sel, flags)
        finally:
            self._syncing = False

    def _view_selection_changed(self, *_):
        if self._syncing:
            return
        fids = self.model.fids
        chosen = {fids[r] for r in self._selected_rows()}
        mods = QApplication.keyboardModifiers()
        if mods & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier):
            ro = self.model.row_of()
            chosen.update(f for f in self.layer.selectedFeatureIds() if f not in ro)   # not in the table: kept
        self._syncing = True
        try:
            self.layer.selectByIds(list(chosen))
        finally:
            self._syncing = False
        self._update_status()

    def _layer_selection_changed(self, *_):
        if self._syncing:
            if self.move_top:
                QTimer.singleShot(0, self._apply_top)
            self._update_status()
            return
        if self.mode == MODE_SELECTED:
            self._reload_timer.start()
            return
        if self.move_top:
            self._apply_top()
        else:
            self._sync_from_layer()
        self._update_status()

    def _sync_from_layer(self):
        ro = self.model.row_of()
        rows = [ro[f] for f in self.layer.selectedFeatureIds() if f in ro]
        self._select_rows(rows, clear=True)

    def _apply_top(self):
        sel = set(self.layer.selectedFeatureIds())
        if sel:
            fids = self.model.fids
            top = [f for f in fids if f in sel]
            if top and fids[:len(top)] != top:
                self.model.reset(top + [f for f in fids if f not in sel])
        self._sync_from_layer()

    def toggle_top(self, on):
        self.move_top = bool(on)
        if self.move_top:
            self._apply_top()
        elif self.sort_col is not None or self.model.fids:
            self.reload()

    def select_all(self, *_):
        self._when_complete(lambda: self.layer.selectByIds(list(self.model.fids)),
                            "Reading every id to select all...")

    def invert_selection(self, *_):
        def run():
            sel = set(self.layer.selectedFeatureIds())
            tab = set(self.model.fids)
            self.layer.selectByIds(list((sel - tab) | (tab - sel)))
        self._when_complete(run, "Reading every id to invert the selection...")

    def deselect_all(self, *_):
        self.layer.removeSelection()

    def select_by_expression(self, *_):
        from qgis.gui import QgsExpressionSelectionDialog
        d = QgsExpressionSelectionDialog(self.layer, "", self)
        if self.iface is not None:
            try:
                d.setMessageBar(self.iface.messageBar())
                d.setMapCanvas(self.canvas)
            except Exception:
                pass
        self._show(d)

    def select_by_form(self, *_):
        try:
            from qgis.gui import QgsSelectByFormDialog, QgsAttributeEditorContext
        except ImportError:
            return
        ctx = QgsAttributeEditorContext()
        if self.iface is not None:
            try:
                ctx.setVectorLayerTools(self.iface.vectorLayerTools())
                ctx.setMapCanvas(self.canvas)
            except Exception:
                pass
        d = QgsSelectByFormDialog(self.layer, ctx, self)
        if self.iface is not None:
            try:
                d.setMessageBar(self.iface.messageBar())
                d.setMapCanvas(self.canvas)
            except Exception:
                pass
        self._show(d)

    def _show(self, d):
        self._dialogs = [x for x in self._dialogs if x.isVisible()] + [d]
        d.show()
        d.raise_()

    def pan_selected(self, *_):
        if self.canvas is not None and self.layer.selectedFeatureCount():
            self.canvas.panToSelected(self.layer)
            self._flash(self.layer.selectedFeatureIds()[:1000])

    def zoom_selected(self, *_):
        if self.canvas is not None and self.layer.selectedFeatureCount():
            self.canvas.zoomToSelected(self.layer)
            self._flash(self.layer.selectedFeatureIds()[:1000])

    def _flash(self, ids):
        try:
            self.canvas.flashFeatureIds(self.layer, list(ids))
        except Exception:
            pass

    def copy_selected(self, *_):
        """Like QGIS: the layer's selected features to the clipboard (Edit > Paste works with them)."""
        if not self.layer.selectedFeatureCount():
            return
        if self.iface is not None:
            try:
                self.iface.copySelectionToClipboard(self.layer)
                return
            except Exception:
                pass
        self._copy_rows(self._selected_rows())

    def _copy_rows(self, rows):
        fids = [self.model.fids[r] for r in rows]
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            self.model.ensure(fids)
        finally:
            QApplication.restoreOverrideCursor()
        m = self.model
        lines = ["\t".join(m.fields.at(fi).name() for fi in m.cols)]
        for f in fids:
            a = m.cache.get(f) or [None] * m.fields.count()
            lines.append("\t".join(m.text(fi, a[fi]) for fi in m.cols))
        QApplication.clipboard().setText("\n".join(lines))

    # ------------------------------------------------------------ filter (bottom left, like QGIS)
    def _fill_filter_menu(self):
        m = self.filter_menu
        m.clear()
        grp = QActionGroup(m)
        for mode, icon in ((MODE_ALL, "/mActionOpenTable.svg"), (MODE_SELECTED, "/mActionOpenTableSelected.svg"),
                           (MODE_VISIBLE, "/mActionOpenTableVisible.svg")):
            a = m.addAction(_icon(icon), MODE_TEXT[mode])
            a.setCheckable(True)
            a.setChecked(self.mode == mode)
            grp.addAction(a)
            a.triggered.connect(lambda _c=False, md=mode: self.set_mode(md))
        fm = m.addMenu(_icon("/mActionFilter2.svg"), MODE_TEXT[MODE_FIELD])
        for c in self.model.cols:
            fld = self.model.fields.at(c)
            a = fm.addAction(fld.displayName())
            a.setCheckable(True)
            a.setChecked(self.mode == MODE_FIELD and self.filter_field == c)
            a.triggered.connect(lambda _c=False, fi=c: self.set_field_filter(fi))
        m.addSeparator()
        a = m.addAction(_icon("/mIconExpressionFilter.svg"), MODE_TEXT[MODE_EXPR] + "...")
        a.setCheckable(True)
        a.setChecked(self.mode == MODE_EXPR)
        a.triggered.connect(self.advanced_filter)
        stored = []
        try:
            stored = list(self.layer.storedExpressionManager().storedExpressions())
        except Exception:
            pass
        if stored:
            sm = m.addMenu(_icon("/mActionHandleStoreFilterExpressionChecked.svg"), "Stored Filter Expressions")
            for se in stored:
                a = sm.addAction(se.name)
                a.setToolTip(se.expression)
                a.triggered.connect(lambda _c=False, e=se.expression: self.set_expression(e))

    def _update_filter_button(self):
        if self.mode == MODE_FIELD and self.filter_field >= 0:
            t = "Field Filter: %s" % self.model.fields.at(self.filter_field).displayName()
        else:
            t = MODE_TEXT[self.mode]
        self.filter_btn.setText(t)
        icon = {MODE_SELECTED: "/mActionOpenTableSelected.svg", MODE_VISIBLE: "/mActionOpenTableVisible.svg",
                MODE_FIELD: "/mActionFilter2.svg", MODE_EXPR: "/mIconExpressionFilter.svg"}.get(
            self.mode, "/mActionOpenTable.svg")
        self.filter_btn.setIcon(_icon(icon))
        self.filter_edit.setVisible(self.mode in (MODE_FIELD, MODE_EXPR))
        self.a_save_expr.setVisible(self.mode in (MODE_FIELD, MODE_EXPR))
        if self.mode == MODE_FIELD:
            self.filter_edit.setPlaceholderText("Value to look for in this field")
        elif self.mode == MODE_EXPR:
            self.filter_edit.setPlaceholderText("Expression (Enter to apply)")

    def set_mode(self, mode):
        self.mode = mode
        if mode not in (MODE_FIELD, MODE_EXPR):
            self.expression = ""
            self.filter_edit.clear()
        self._update_filter_button()
        self.reload()

    def set_field_filter(self, fi):
        self.mode = MODE_FIELD
        self.filter_field = fi
        self.filter_edit.clear()
        self.expression = ""
        self._update_filter_button()
        self.filter_edit.setFocus()
        self.reload()

    def set_expression(self, expr):
        self.mode = MODE_EXPR
        self.expression = expr or ""
        self._update_filter_button()
        self.filter_edit.setText(self.expression)
        self.reload()

    def advanced_filter(self, *_):
        from qgis.gui import QgsExpressionBuilderDialog
        d = QgsExpressionBuilderDialog(self.layer, self.expression if self.mode == MODE_EXPR else "", self,
                                       "generic", self._context())
        d.setWindowTitle("Filter the table")
        if d.exec():
            self.set_expression(d.expressionText())
        else:
            self._update_filter_button()

    def _apply_filter_text(self):
        self._filter_timer.stop()
        text = self.filter_edit.text()
        if self.mode == MODE_EXPR:
            if text.strip() and QgsExpression(text).hasParserError():
                self.status.setText("Expression error: %s" % QgsExpression(text).parserErrorString())
                return
            self.expression = text.strip()
        elif self.mode == MODE_FIELD:
            self.expression = field_filter_expression(self.layer, self.filter_field, text)
        self.reload()

    def store_expression(self, *_):
        expr = self.filter_expression()
        if not expr:
            return
        name, ok = QInputDialog.getText(self, "Save filter expression", "Name:", text=expr[:60])
        if ok and name:
            try:
                self.layer.storedExpressionManager().addStoredExpression(name, expr)
            except Exception as e:
                QMessageBox.warning(self, "Save filter expression", str(e))

    def _extent_changed(self):
        if self.mode == MODE_VISIBLE:
            self._reload_timer.start()

    # ------------------------------------------------------------ columns / formatting / actions
    def organize_columns(self, *_):
        from qgis.gui import QgsOrganizeTableColumnsDialog
        cfg = self.layer.attributeTableConfig()
        if cfg.isEmpty():
            cfg.update(self.layer.fields())
        d = QgsOrganizeTableColumnsDialog(self.layer, cfg, self)
        if d.exec():
            self.layer.setAttributeTableConfig(d.config())
            self._columns_changed()

    def hide_column(self, fi):
        cfg = self.layer.attributeTableConfig()
        if cfg.isEmpty():
            cfg.update(self.layer.fields())
        name = self.layer.fields().at(fi).name()
        cols = cfg.columns()
        for i, c in enumerate(cols):
            if c.name == name:
                cfg.setColumnHidden(i, True)
        self.layer.setAttributeTableConfig(cfg)
        self._columns_changed()

    def _columns_changed(self):
        self.model.refresh_fields()
        self._sized = False
        self.first_values()
        self._sync_from_layer()

    def toggle_conditional(self, on):
        if on and self._cf_widget is None:
            from qgis.gui import QgsFieldConditionalFormatWidget
            w = QgsFieldConditionalFormatWidget(self)
            w.setLayer(self.layer)
            try:
                w.rulesUpdated.connect(lambda *_: self.model.refresh_styles())
            except Exception:
                pass
            self._cf_widget = w
            self.split.addWidget(w)
        if self._cf_widget is not None:
            self._cf_widget.setVisible(bool(on))

    def _fill_layer_actions(self):
        m = self.actions_menu
        m.clear()
        acts = []
        try:
            acts = [a for a in self.layer.actions().actions("Layer")]
        except Exception:
            pass
        if not acts:
            a = m.addAction("No layer actions")
            a.setEnabled(False)
            return
        for act in acts:
            a = m.addAction(act.icon(), act.name())
            a.triggered.connect(lambda _c=False, x=act: self._run_layer_action(x))

    def _run_layer_action(self, action):
        ctx = self._context()
        scope = QgsExpressionContextScope()
        scope.addVariable(QgsExpressionContextScope.StaticVariable("action_scope", "Layer"))
        ctx.appendScope(scope)
        action.run(ctx)

    def open_help(self, *_):
        f = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "help", "index.html")
        if os.path.isfile(f):
            u = QUrl.fromLocalFile(f)
            u.setFragment("27-fast-table")
            QDesktopServices.openUrl(u)

    def toggle_dock(self, *_):
        d = self.parent()
        if isinstance(d, QgsDockWidget):
            d.setFloating(not d.isFloating())

    # ------------------------------------------------------------ row / header menus
    def _feature(self, fid):
        f = QgsFeature()
        if fid is None:
            return None
        if self.layer.getFeatures(QgsFeatureRequest(fid)).nextFeature(f):
            return f
        return None

    def open_form(self, fid):
        f = self._feature(fid)
        if f is not None and self.iface is not None:
            self.iface.openFeatureForm(self.layer, f, False, False)

    def _cell_menu(self, pos):
        ix = self.view.indexAt(pos)
        if not ix.isValid():
            return
        fid = self._fid_at(ix.row())
        m = QMenu(self)
        text = self.model.data(ix)
        a = m.addAction(_icon("/mActionEditCopy.svg"), "Copy Cell Content")
        a.triggered.connect(lambda: QApplication.clipboard().setText("" if text is None else str(text)))
        a = m.addAction("Copy Selected Rows (text)")
        a.triggered.connect(lambda: self._copy_rows(self._selected_rows() or [ix.row()]))
        m.addSeparator()
        if self.canvas is not None and self.layer.isSpatial():
            a = m.addAction(_icon("/mActionZoomToSelected.svg"), "Zoom to Feature")
            a.triggered.connect(lambda: (self.canvas.zoomToFeatureIds(self.layer, [fid]), self._flash([fid])))
            a = m.addAction(_icon("/mActionPanToSelected.svg"), "Pan to Feature")
            a.triggered.connect(lambda: (self.canvas.panToFeatureIds(self.layer, [fid]), self._flash([fid])))
            a = m.addAction("Flash Feature")
            a.triggered.connect(lambda: self._flash([fid]))
        a = m.addAction(_icon("/mActionFormView.svg"), "Open Form")
        a.triggered.connect(lambda: self.open_form(fid))
        try:
            from qgis.gui import QgsActionMenu
            f = self._feature(fid)
            if f is not None and self.layer.actions().actions("Feature"):
                am = QgsActionMenu(self.layer, f, "Feature", m)
                am.setTitle("Actions on Feature")
                m.addMenu(am)
        except Exception:
            pass
        m.exec(self.view.viewport().mapToGlobal(pos))

    def _header_menu(self, pos):
        hh = self.view.horizontalHeader()
        sec = hh.logicalIndexAt(pos)
        if sec < 0:
            return
        fi = self.model.cols[sec]
        m = QMenu(self)
        a = m.addAction("Sort Ascending")
        a.triggered.connect(lambda: self.sort_by(fi, False))
        a = m.addAction("Sort Descending")
        a.triggered.connect(lambda: self.sort_by(fi, True))
        if self.sort_col is not None:
            a = m.addAction("Clear Sort")
            a.triggered.connect(lambda: self.sort_by(None, False))
        m.addSeparator()
        a = m.addAction("Field Filter on This Column")
        a.triggered.connect(lambda: self.set_field_filter(fi))
        m.addSeparator()
        a = m.addAction("Hide Column")
        a.triggered.connect(lambda: self.hide_column(fi))
        a = m.addAction("Organize Columns...")
        a.triggered.connect(self.organize_columns)
        a = m.addAction("Autosize")
        a.triggered.connect(lambda: self.view.resizeColumnToContents(sec))
        a = m.addAction("Autosize All Columns")
        a.triggered.connect(self.view.resizeColumnsToContents)
        m.exec(hh.mapToGlobal(pos))

    # ------------------------------------------------------------ closing
    def _layer_gone(self):
        self.close_table()
        d = self.parent()
        if isinstance(d, QgsDockWidget):
            d.close()

    def close_table(self):
        if self._closed:
            return
        self._closed = True
        self._stop_threads()
        self.fetcher.stop()
        try:
            self.fetcher.ready.disconnect()
        except Exception:
            pass
        _keep_alive(self.fetcher)
        self._disconnect_layer()
        for d in self._dialogs:
            try:
                d.close()
            except Exception:
                pass


def field_filter_expression(layer, fi, text):
    """QGIS's field filter: text fields contain the text (any case); numbers equal it; fields with a value map
    (domain descriptions) match the descriptions too."""
    text = (text or "").strip()
    if not text or fi < 0:
        return ""
    fld = layer.fields().at(fi)
    col = QgsExpression.quotedColumnRef(fld.name())
    low = text.lower()
    setup = layer.editorWidgetSetup(fi)
    if setup.type() == "ValueMap":
        mp = setup.config().get("map")
        pairs = []
        if isinstance(mp, dict):
            pairs = list(mp.items())
        elif isinstance(mp, list):
            for d in mp:
                if isinstance(d, dict):
                    pairs.extend(d.items())
        codes = [v for k, v in pairs if low in str(k).lower() and not _is_null(v)]
        if codes:
            parts = ["%s IN (%s)" % (col, ", ".join(QgsExpression.quotedValue(v) for v in codes))]
            if fld.isNumeric():
                try:
                    float(text)
                    parts.append("%s = %s" % (col, text))
                except ValueError:
                    pass
            else:
                parts.append("%s ILIKE %s" % (col, QgsExpression.quotedString("%" + text + "%")))
            return " OR ".join(parts)
    if fld.isNumeric():
        try:
            float(text)
            return "%s = %s" % (col, text)
        except ValueError:
            return "to_string(%s) ILIKE %s" % (col, QgsExpression.quotedString("%" + text + "%"))
    if fld.type() == C.make_field_type("string"):
        return "%s ILIKE %s" % (col, QgsExpression.quotedString("%" + text + "%"))
    return "to_string(%s) ILIKE %s" % (col, QgsExpression.quotedString("%" + text + "%"))


# ===================================================================== dock window
class FastTableDock(QgsDockWidget):
    def __init__(self, iface, layer, parent=None):
        super().__init__(parent)
        self.setObjectName("StFastTable_%s" % layer.id())
        self.table = FastAttributeTable(iface, layer, self)
        self.table.titleChanged.connect(self.setWindowTitle)
        self.table._update_status()
        self.setWidget(self.table)

    def closeEvent(self, e):  # noqa: N802
        self.table.close_table()
        super().closeEvent(e)
        self.deleteLater()


def open_fast_table(iface, layer=None):
    """Open the fast attribute table of a vector layer (the active one by default) as a floating window."""
    from qgis.core import QgsVectorLayer
    if layer is None:
        layer = iface.activeLayer()
    if not isinstance(layer, QgsVectorLayer):
        try:
            iface.messageBar().pushInfo("Fast attribute table", "Choose a vector layer first.")
        except Exception:
            pass
        return None
    mw = iface.mainWindow()
    dock = FastTableDock(iface, layer, mw)
    iface.addDockWidget(Qt.DockWidgetArea.BottomDockWidgetArea, dock)
    dock.setFloating(True)
    g = mw.geometry()
    dock.resize(min(1100, int(g.width() * 0.8)), min(650, int(g.height() * 0.7)))
    dock.move(g.x() + (g.width() - dock.width()) // 2, g.y() + (g.height() - dock.height()) // 2)
    dock.show()
    dock.raise_()
    return dock
