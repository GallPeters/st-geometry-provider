# -*- coding: utf-8 -*-
"""
Option B: Value Map widgets (descriptions instead of codes in the attribute table and forms).

Applied to EVERY ST Geometry layer that enters a project with domain descriptions enabled - added
from the plugin dialog, the Browser, a script or a loaded project - for the subtype field and for raw
fields whose domain is the same for every subtype. Widgets the user configured are left alone.
"""

from qgis.core import QgsDataSourceUri, QgsEditorWidgetSetup, QgsProject

from . import compat as C

PROVIDER_KEY = "stgeometry"
_connected = False


def _label(layer):
    u = QgsDataSourceUri(layer.source())
    return ("%s.%s" % (u.schema().strip('"'), u.table().strip('"'))).upper()


def layer_domains(layer):
    """The layer's own domain description fields (a query layer has fewer columns than its table)."""
    info = getattr(layer.dataProvider(), "_dom_info", None)
    if info is None:
        from .provider import DOMAIN_INFO
        info = DOMAIN_INFO.get(_label(layer))
    return info or []


def apply_value_maps(layer):
    """Set Value Map widgets from the layer's domain information. Returns the number of fields set."""
    try:
        if layer is None or layer.providerType() != PROVIDER_KEY or not layer.isValid():
            return 0
        u = QgsDataSourceUri(layer.source())
        if not (u.hasParam("stdomains") and u.param("stdomains") == "1"):
            return 0                                       # descriptions option off for this layer
        info = layer_domains(layer)
        fields = layer.fields()
        # fields whose values are descriptions on this database (Change source > domain values): no value map
        desc = set(x.upper() for x in (u.param("stdescvals").split(",") if u.hasParam("stdescvals") else []) if x)
        n = 0
        for d in info:
            if not d.valuemap or d.src >= fields.count():
                continue
            if fields.at(d.src).name().upper() in desc:
                continue
            idx = d.src                                    # raw column index == field index
            current = layer.editorWidgetSetup(idx).type()
            if current not in ("", "TextEdit", "ValueMap"):
                continue                                   # the user chose another widget: keep it
            layer.setEditorWidgetSetup(idx, QgsEditorWidgetSetup(
                "ValueMap", {"map": [{str(desc): code} for desc, code in d.valuemap]}))
            n += 1
        if n:
            C.log("%s: value maps (descriptions) on %d field(s)" % (layer.name(), n))
        return n
    except Exception as e:
        C.log("value maps not applied to %s: %s" % (getattr(layer, "name", lambda: "?")(), e), "warning")
        return 0


def provider_simplify_default(layer):
    """Layer Properties > Rendering > Simplify geometry > "Simplify on provider side": ticked once for every
    ST Geometry layer (features smaller than the threshold are not fetched when drawing zoomed out). Done
    once per layer (marked in the project), so a user who unticks it keeps it unticked."""
    try:
        if layer is None or layer.providerType() != PROVIDER_KEY or not layer.isValid():
            return False
        if layer.customProperty("stgeometry/simplify") is not None:
            return False
        if C.CAP_SIMPLIFY is None or not (layer.dataProvider().capabilities() & C.CAP_SIMPLIFY):
            return False
        m = layer.simplifyMethod()
        m.setForceLocalOptimization(False)
        layer.setSimplifyMethod(m)
        layer.setCustomProperty("stgeometry/simplify", "provider")
        return True
    except Exception as e:
        C.log("provider-side simplification not set: %s" % e, "info")
        return False


def _on_layers_added(layers):
    for lyr in layers:
        provider_simplify_default(lyr)
        apply_value_maps(lyr)


def _on_project_cleared():
    """A project is closed / another one opened: read domains and subtypes from SDE again (they may have
    been edited), so the descriptions are always the current ones."""
    try:
        from . import domains as DOM
        DOM._CACHE.clear()
    except Exception:
        pass
    try:
        from . import schema
        schema.clear()                   # the Scheme tab reads the geodatabase scheme again
    except Exception:
        pass


def connect_project():
    global _connected
    if not _connected:
        QgsProject.instance().layersAdded.connect(_on_layers_added)
        QgsProject.instance().cleared.connect(_on_project_cleared)
        _connected = True


def disconnect_project():
    global _connected
    if _connected:
        for sig, slot in ((QgsProject.instance().layersAdded, _on_layers_added),
                          (QgsProject.instance().cleared, _on_project_cleared)):
            try:
                sig.disconnect(slot)
            except Exception:
                pass
        _connected = False
