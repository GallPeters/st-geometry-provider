# -*- coding: utf-8 -*-
"""
One short line of codes about the selected layer's domain XML (no private data) - see src/xmldiag.py
for the legend. The same line is shown by Run tests ("Domains code") and can be printed in the
QGIS Python console with:
    from st_geometry_provider.src.xmldiag import run; run()

Run this file in QGIS: select the ST Geometry layer, Plugins > Python Console > Show Editor > open > Run.
"""
import sys

mods = sorted(n for n, m in sys.modules.items() if n.endswith("src.provider") and hasattr(m, "PROVIDER_KEY"))
if not mods:
    print("ST Geometry plugin not loaded")
else:
    __import__(mods[0][:-len("provider")] + "xmldiag", fromlist=["x"]).run()
