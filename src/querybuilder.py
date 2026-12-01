# -*- coding: utf-8 -*-
"""
Query builder (layer Filter... / Properties > Source > Query Builder) for ST Geometry layers: QGIS's own
dialog, but the value list (Sample / All) shows coded values as "code - description" while a double
click still inserts the code (e.g. TYPE = 11). The table and forms show the description (value maps);
QGIS's expression builder shows "description [code]" by itself.
"""

from qgis.core import QgsVectorLayer
from qgis.gui import QgsGui, QgsQueryBuilder, QgsSubsetStringEditorProvider
from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtWidgets import QListView

from . import compat as C

PROVIDER_KEY = "stgeometry"
_ROLE = Qt.ItemDataRole.UserRole + 1 if hasattr(Qt, "ItemDataRole") else Qt.UserRole + 1
_registered = []


def _domains(layer):
    """{field index: DescField} of an ST Geometry layer with descriptions."""
    from .provider import DOMAIN_INFO
    from .valuemaps import _label
    from qgis.core import QgsDataSourceUri
    u = QgsDataSourceUri(layer.source())
    if not (u.hasParam("stdomains") and u.param("stdomains") == "1"):
        return {}
    from .valuemaps import layer_domains
    return {d.src: d for d in layer_domains(layer)}


def decorate(dlg, layer):
    """Label the values of coded fields 'code - description' in a QgsQueryBuilder (insert stays the code)."""
    doms = _domains(layer)
    if not doms:
        return dlg
    views = {w.objectName(): w for w in dlg.findChildren(QListView)}
    fields_view, values_view = views.get("lstFields"), views.get("lstValues")
    if fields_view is None or values_view is None:
        C.log("query builder: value list not found - codes shown without descriptions", "info")
        return dlg
    model = values_view.model()
    src = model.sourceModel() if hasattr(model, "sourceModel") and model.sourceModel() is not None else model

    def on_rows(parent, first, last):
        try:
            name = fields_view.currentIndex().data()
            d = doms.get(layer.fields().lookupField(str(name))) if name is not None else None
            if d is None:
                return
            for r in range(first, last + 1):
                it = src.item(r) if hasattr(src, "item") else None
                if it is None:
                    continue
                desc = d.describe(it.data(_ROLE))
                if desc and " - " + desc not in it.text():
                    it.setText("%s - %s" % (it.text(), desc))
        except Exception as e:
            C.log("query builder descriptions: %s" % e, "info")

    src.rowsInserted.connect(on_rows)
    dlg._st_on_rows = on_rows             # keep the slot alive with the dialog
    return dlg


class StSubsetEditorProvider(QgsSubsetStringEditorProvider):
    def name(self):
        return "stgeometry_querybuilder"

    def providerKey(self):  # noqa: N802
        return PROVIDER_KEY

    def canHandleLayer(self, layer):  # noqa: N802
        return isinstance(layer, QgsVectorLayer) and layer.providerType() == PROVIDER_KEY

    def canHandleLayerStorageType(self, layer):  # noqa: N802
        return self.canHandleLayer(layer)

    def createDialog(self, layer, parent=None, fl=None):  # noqa: N802
        dlg = QgsQueryBuilder(layer, parent) if fl is None else QgsQueryBuilder(layer, parent, fl)
        decorate(dlg, layer)
        try:                                   # QGIS owns and deletes the dialog
            from qgis.PyQt import sip
            sip.transferto(dlg, None)
        except Exception:
            pass
        return dlg


def register():
    if _registered:
        return
    try:
        reg = QgsGui.subsetStringEditorProviderRegistry()
        p = StSubsetEditorProvider()
        reg.addProvider(p)
        _registered.append(p)
    except Exception as e:
        C.log("query builder with descriptions not available: %s" % e, "info")


def unregister():
    while _registered:
        p = _registered.pop()
        try:
            QgsGui.subsetStringEditorProviderRegistry().removeProvider(p)
        except Exception:
            pass
