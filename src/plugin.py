# -*- coding: utf-8 -*-
"""Plugin GUI glue: menu / toolbar actions."""

import os

from qgis.core import QgsApplication
from qgis.PyQt.QtGui import QIcon

try:
    from qgis.PyQt.QtGui import QAction
except ImportError:
    from qgis.PyQt.QtWidgets import QAction

from .provider import register_provider
from . import valuemaps
from . import compat as C

MENU = "ST Geometry Provider"


class StGeometryPlugin(object):
    def __init__(self, iface):
        self.iface = iface
        self.action = None
        self.dlg = None
        self.edit_action = None
        self.table_action = None

    def initGui(self):  # noqa: N802
        register_provider()
        valuemaps.connect_project()          # value maps for every ST Geometry layer added to a project
        try:
            from . import querybuilder
            querybuilder.register()          # Filter...: values listed as "code - description"
        except Exception as e:
            C.log("query builder with descriptions not available: %s" % e, "info")
        from .provider import STALE, PLUGIN_VERSION
        if STALE[0]:
            try:
                self.iface.messageBar().pushWarning(
                    "ST Geometry Provider", "An older copy of the plugin is still active - restart QGIS to use %s."
                    % PLUGIN_VERSION)
            except Exception:
                pass          # value maps for every ST Geometry layer added to a project
        icon_path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "icon.png")
        icon = QIcon(icon_path) if os.path.exists(icon_path) else QgsApplication.getThemeIcon("/mActionAddOracleLayer.svg")
        self.action = QAction(icon, "Add ST_Geometry Layer(s)...", self.iface.mainWindow())
        self.action.triggered.connect(self.run)
        self.iface.addToolBarIcon(self.action)
        try:
            self.iface.addPluginToDatabaseMenu(MENU, self.action)
        except Exception:
            self.iface.addPluginToMenu(MENU, self.action)
        try:
            self.iface.addLayerMenu().addAction(self.action)
        except Exception:
            pass
        # Open Attribute Table (Fast): any vector layer - toolbar, plugin menu, layer right-click menu
        try:
            self.table_action = QAction(QgsApplication.getThemeIcon("/mActionOpenTable.svg"),
                                        "Open Attribute Table (Fast)", self.iface.mainWindow())
            self.table_action.setToolTip("Open Attribute Table (Fast): opens at once and reads more only when asked "
                                         "(Load next / Load all) - for layers with millions of features.")
            self.table_action.triggered.connect(self.open_fast_table)
            self.iface.addToolBarIcon(self.table_action)
            try:
                self.iface.addPluginToDatabaseMenu(MENU, self.table_action)
            except Exception:
                self.iface.addPluginToMenu(MENU, self.table_action)
            try:
                self.iface.registerMainWindowAction(self.table_action, "Ctrl+Alt+F6")
            except Exception:
                pass
            try:
                from qgis.core import Qgis
                vt = Qgis.LayerType.Vector
            except AttributeError:
                from qgis.core import QgsMapLayerType
                vt = QgsMapLayerType.VectorLayer
            self.iface.addCustomActionForLayerType(self.table_action, "", vt, True)
        except Exception as e:
            C.log("Fast attribute table menu not available: %s" % e, "info")
        # right-click a query layer > Edit query... (like QGIS's "Update SQL Layer")
        try:
            from qgis.core import QgsProject
            self.edit_action = QAction("Edit query...", self.iface.mainWindow())
            self.edit_action.setToolTip("Change the SQL of this query layer.")
            self.edit_action.triggered.connect(self.edit_query)
            try:
                from qgis.core import Qgis
                vt = Qgis.LayerType.Vector
            except AttributeError:
                from qgis.core import QgsMapLayerType
                vt = QgsMapLayerType.VectorLayer
            self.iface.addCustomActionForLayerType(self.edit_action, "", vt, False)
            QgsProject.instance().layersAdded.connect(self._query_layers_added)
            self._query_layers_added(QgsProject.instance().mapLayers().values())
        except Exception as e:
            C.log("Edit query menu not available: %s" % e, "info")

    def _query_layers_added(self, layers):
        for lyr in layers:
            try:
                if lyr.providerType() == "stgeometry" and "stquery=" in lyr.source():
                    self.iface.addCustomActionForLayer(self.edit_action, lyr)
            except Exception:
                pass

    def edit_query(self):
        lyr = self.iface.activeLayer()
        if lyr is None or lyr.providerType() != "stgeometry":
            return
        from .dialog import edit_query
        edit_query(lyr, self.iface.mainWindow())

    def open_fast_table(self):
        try:
            from .fasttable import open_fast_table
            open_fast_table(self.iface)
        except Exception as e:
            import traceback
            C.log("Cannot open the fast attribute table: %s\n%s" % (e, traceback.format_exc()), "critical")

    def unload(self):
        valuemaps.disconnect_project()
        if self.table_action is not None:
            for fn in (lambda a: self.iface.removeCustomActionForLayerType(a),
                       lambda a: self.iface.unregisterMainWindowAction(a),
                       lambda a: self.iface.removePluginDatabaseMenu(MENU, a),
                       lambda a: self.iface.removePluginMenu(MENU, a),
                       lambda a: self.iface.removeToolBarIcon(a)):
                try:
                    fn(self.table_action)
                except Exception:
                    pass
            self.table_action = None
        try:
            from . import fasttable
            from qgis.PyQt.QtWidgets import QApplication
            for w in QApplication.allWidgets():
                if isinstance(w, fasttable.FastTableDock):
                    w.close()
        except Exception:
            pass
        try:
            from . import querybuilder
            querybuilder.unregister()
        except Exception:
            pass
        if self.edit_action is not None:
            try:
                from qgis.core import QgsProject
                QgsProject.instance().layersAdded.disconnect(self._query_layers_added)
            except Exception:
                pass
            try:
                self.iface.removeCustomActionForLayerType(self.edit_action)
            except Exception:
                pass
            self.edit_action = None
        if self.action is None:
            return
        try:
            self.iface.removePluginDatabaseMenu(MENU, self.action)
        except Exception:
            pass
        try:
            self.iface.removePluginMenu(MENU, self.action)
        except Exception:
            pass
        try:
            self.iface.addLayerMenu().removeAction(self.action)
        except Exception:
            pass
        self.iface.removeToolBarIcon(self.action)
        self.action = None
        # Note: QGIS has no API to unregister a data provider; it stays registered until restart.

    def run(self):
        try:
            from .dialog import AddLayerDialog
            if self.dlg is None:
                self.dlg = AddLayerDialog(self.iface, self.iface.mainWindow())
            self.dlg.show()
            self.dlg.raise_()
            self.dlg.activateWindow()
        except Exception as e:
            import traceback
            C.log("Cannot open dialog: %s\n%s" % (e, traceback.format_exc()), "critical")
            raise
