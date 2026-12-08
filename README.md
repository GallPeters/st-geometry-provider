<div align="center">

<img width="80" alt="icon" src="icon.png" />

# ST Geometry Provider

**Open Esri ST_Geometry tables from Oracle directly in QGIS. Fast and read-only.**

[![License](https://img.shields.io/badge/License-GPL--2.0-98b023)](LICENSE)
[![QGIS](https://img.shields.io/badge/QGIS-3.34%20–%204.x-589632)](https://qgis.org)

</div>

## Features
- ST_Geometry tables open as normal QGIS layers: styling, labels, attribute table, identify, filters.
- No ArcGIS, no database changes, no conversion to SDO_GEOMETRY.
- Fast by default: local geometry decoding, bulk fetching, parallel sessions, provider-side simplification (QGIS's own *Simplify on provider side*).
- Esri **domain and subtype descriptions** next to the raw codes, exact per subtype.
- Load polygons as **lines** (boundaries) or **points** (centroid, always inside).
- Query layers from your own SQL (joins, GROUP BY, Esri spatial functions), editable from the layer menu.

## Install
1. Download [`releases/st_geometry_provider-2.2.zip`](releases/st_geometry_provider-2.2.zip).
2. QGIS → *Plugins → Manage and Install Plugins → Install from ZIP*. Nothing else to install: the zip brings python-oracledb (the fast driver) for QGIS on Windows 64-bit with Python 3.12, used only when QGIS has none of its own.
3. Click **Add ST_Geometry Layer(s)…**, pick a connection, list tables, add. Three tabs: **Layers** (add, with the per-layer options), **General settings** (applied at once to every layer) and **Scheme** (feature classes, fields × subtypes, domains and their values).

**General settings** tab: **Restore defaults** and **Run tests** (checks the table selected in Layers).

**Connections:** use a QGIS Oracle connection, or fill in `connections.json` in the plugin folder (Settings → User Profiles → Open Active Profile Folder → python/plugins/st_geometry_provider). To keep it when the plugin is re-installed, save it as `st_geometry_connections.json` in the profile folder instead; that copy wins.

## Docs
- [How it works](docs/HOW_IT_WORKS.md)
- [Changelog](docs/CHANGELOG.md)
- [Tests](tests/README.md)

---
<sub>Esri, ArcGIS and ST_Geometry are trademarks of Esri. This project is not affiliated with Esri.</sub>
