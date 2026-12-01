# -*- coding: utf-8 -*-
"""SQL editor of the query layer, with auto-complete from the connection: tables, the columns of a table
after its alias and a dot (t.), Esri functions after sde., Oracle functions and SQL keywords.
Suggestions pop up while typing (2+ letters, or after a dot); Ctrl+Space shows them at any time."""

import re

from qgis.PyQt.QtCore import Qt, QStringListModel
from qgis.PyQt.QtGui import QTextCursor, QFont
from qgis.PyQt.QtWidgets import QPlainTextEdit, QCompleter

KEYWORDS = """SELECT FROM WHERE AND OR NOT IN IS NULL LIKE BETWEEN EXISTS GROUP BY ORDER HAVING DISTINCT AS ON JOIN
INNER LEFT RIGHT FULL OUTER CROSS UNION ALL INTERSECT MINUS CASE WHEN THEN ELSE END ASC DESC OVER PARTITION
FETCH FIRST ROWS ONLY WITH NULLS""".split()
FUNCTIONS = """SUM COUNT AVG MIN MAX ROUND TRUNC NVL NVL2 COALESCE DECODE UPPER LOWER INITCAP TRIM LTRIM RTRIM
SUBSTR INSTR LENGTH REPLACE CONCAT LPAD RPAD TO_CHAR TO_NUMBER TO_DATE SYSDATE ABS CEIL FLOOR MOD POWER SQRT
GREATEST LEAST LISTAGG ROW_NUMBER RANK DENSE_RANK LAG LEAD REGEXP_LIKE REGEXP_SUBSTR REGEXP_REPLACE
EXTRACT CAST""".split()
SHAPE_PARTS = ["len", "area", "minx", "miny", "maxx", "maxy", "srid", "numpts", "entity"]
ESRI_DEFAULT = """st_intersects st_contains st_within st_touches st_crosses st_overlaps st_equals st_disjoint
st_envintersects st_distance st_buffer st_intersection st_union st_difference st_symmetricdiff st_centroid
st_pointonsurface st_envelope st_convexhull st_transform st_length st_area st_x st_y st_srid st_astext
st_asbinary st_geometrytype st_numgeometries st_geometryn st_startpoint st_endpoint st_isempty
st_aggr_union""".split()


class Catalog(object):
    """Names from the database, read once per editor (each lookup may fail quietly)."""

    def __init__(self, backend, owner, table):
        self.backend, self.owner, self.table = backend, owner, table
        self._tables = None
        self._cols = {}
        self._funcs = None

    def _rows(self, sql, params=None):
        conn = self.backend.acquire()
        try:
            return conn.fetchall(sql, params or {})
        finally:
            conn.close()

    def tables(self):
        if self._tables is None:
            try:
                rows = self._rows("SELECT owner, table_name FROM all_tables WHERE owner = :o UNION "
                                  "SELECT owner, view_name FROM all_views WHERE owner = :o", {"o": self.owner})
                self._tables = sorted({r[1] for r in rows} | {"%s.%s" % (r[0], r[1]) for r in rows})
            except Exception:
                self._tables = [self.table, "%s.%s" % (self.owner, self.table)]
        return self._tables

    def columns(self, rel):
        parts = [p.strip('"') for p in rel.split(".")]
        owner, table = (parts[0], parts[1]) if len(parts) > 1 else (self.owner, parts[0])
        key = (owner.upper(), table.upper())
        if key not in self._cols:
            try:
                rows = self._rows("SELECT column_name FROM all_tab_columns WHERE owner = :o AND table_name = :t "
                                  "ORDER BY column_id", {"o": key[0], "t": key[1]})
                self._cols[key] = [r[0] for r in rows]
            except Exception:
                self._cols[key] = []
        return self._cols[key]

    def functions(self):
        if self._funcs is None:
            try:
                rows = self._rows("SELECT object_name FROM all_objects WHERE owner = 'SDE' AND object_type = 'FUNCTION' "
                                  "AND object_name LIKE 'ST\\_%' ESCAPE '\\'")
                self._funcs = sorted({r[0].lower() for r in rows}) or ESRI_DEFAULT
            except Exception:
                self._funcs = ESRI_DEFAULT
        return self._funcs


_REL = re.compile(r'(?:\bFROM\b|\bJOIN\b|,)\s*((?:"[^"]+"|[\w$#]+)(?:\.(?:"[^"]+"|[\w$#]+))?)\s+(?!ON\b|WHERE\b|JOIN\b)([A-Za-z_][\w$#]*)',
                  re.I)


def aliases(text):
    """{ALIAS: relation} written in the SQL (FROM x t, JOIN y s, ...)."""
    out = {}
    for rel, al in _REL.findall(text):
        out[al.upper()] = rel
    return out


class SqlEdit(QPlainTextEdit):
    def __init__(self, parent=None, catalog=None):
        super().__init__(parent)
        self.catalog = catalog
        f = QFont("Consolas")
        f.setStyleHint(QFont.StyleHint.Monospace if hasattr(QFont, "StyleHint") else QFont.Monospace)
        self.setFont(f)
        self.model = QStringListModel(self)
        self.completer = QCompleter(self.model, self)
        self.completer.setWidget(self)
        cs = Qt.CaseSensitivity.CaseInsensitive if hasattr(Qt, "CaseSensitivity") else Qt.CaseInsensitive
        self.completer.setCaseSensitivity(cs)
        try:
            self.completer.setFilterMode(Qt.MatchFlag.MatchContains if hasattr(Qt, "MatchFlag") else Qt.MatchContains)
        except Exception:
            pass
        self.completer.activated.connect(self.insert_completion)

    # ---- what is typed before the cursor: (qualifier or None, prefix)
    def _context(self):
        c = self.textCursor()
        text = self.toPlainText()[:c.position()]
        m = re.search(r'(?:("?[\w$#]+"?)\.)?("?[\w$#]*)$', text)
        return (m.group(1), m.group(2)) if m else (None, "")

    def words(self, qual):
        cat = self.catalog
        if qual is None:
            w = KEYWORDS + FUNCTIONS
            if cat is not None:
                w = w + cat.tables() + cat.columns(cat.table)
            return sorted(set(w), key=str.upper)
        q = qual.strip('"').upper()
        if cat is None:
            return []
        if q == "SDE":
            return cat.functions()
        al = aliases(self.toPlainText())
        if q in al:
            cols = cat.columns(al[q])
            return cols + ["%s.%s" % (c, p) for c in cols if c.upper() == "SHAPE" for p in SHAPE_PARTS]
        if q in (t.upper() for t in cat.tables()):
            return cat.columns(qual)
        cols = cat.columns(cat.table)                        # x.SHAPE. -> stored parts of the shape
        if q in (c.upper() for c in cols):
            return SHAPE_PARTS
        return []

    def show_completions(self, force=False):
        qual, prefix = self._context()
        if not force and qual is None and len(prefix) < 2:
            self.completer.popup().hide()
            return
        words = self.words(qual)
        if not words:
            self.completer.popup().hide()
            return
        self.model.setStringList(words)
        self.completer.setCompletionPrefix(prefix.strip('"'))
        if self.completer.completionCount() == 0:
            self.completer.popup().hide()
            return
        r = self.cursorRect()
        r.setWidth(self.completer.popup().sizeHintForColumn(0) + 30)
        self.completer.complete(r)
        self.completer.popup().setCurrentIndex(self.completer.completionModel().index(0, 0))

    def insert_completion(self, word):
        qual, prefix = self._context()
        c = self.textCursor()
        for _ in range(len(prefix)):
            c.deletePreviousChar()
        c.insertText(word)
        self.setTextCursor(c)

    def keyPressEvent(self, e):  # noqa: N802
        popup = self.completer.popup()
        keys = (Qt.Key.Key_Enter, Qt.Key.Key_Return, Qt.Key.Key_Escape, Qt.Key.Key_Tab) if hasattr(Qt, "Key") else \
            (Qt.Key_Enter, Qt.Key_Return, Qt.Key_Escape, Qt.Key_Tab)
        if popup.isVisible() and e.key() in keys:
            e.ignore()                                           # the completer takes it
            return
        ctrl = Qt.KeyboardModifier.ControlModifier if hasattr(Qt, "KeyboardModifier") else Qt.ControlModifier
        space = Qt.Key.Key_Space if hasattr(Qt, "Key") else Qt.Key_Space
        if e.key() == space and (e.modifiers() & ctrl):
            self.show_completions(force=True)
            return
        super().keyPressEvent(e)
        t = e.text()
        if t and (t[-1].isalnum() or t[-1] in "_.$#"):
            self.show_completions()
        else:
            popup.hide()
