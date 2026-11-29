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
- Fast by default: local geometry decoding, bulk fetching, parallel sessions, fast overview.
- Esri **domain and subtype descriptions** next to the raw codes, exact per subtype.
- Load polygons as **lines** (boundaries) or **points** (centroid, always inside).
- Optional fast overview for millions of features, and true curves (arcs).

## Install
1. Download [`releases/st_geometry_provider-1.6.zip`](releases/st_geometry_provider-1.6.zip).
2. QGIS → *Plugins → Manage and Install Plugins → Install from ZIP*.
3. Click **Add ST_Geometry Layer(s)…**, pick a connection, list tables, add. Three tabs: **Layers** (add, with the per-layer options), **General settings** (applied at once to every layer) and **Scheme** (feature classes, fields × subtypes, domains and their values).

**Check:** press **Run tests** (Layers tab) to verify everything on your database in one go.

**Speed:** press **Tune on current map view** (General settings tab) once; it measures your database and applies the fastest settings.

**Connections:** use a QGIS Oracle connection, or copy `connections.example.json` to `connections.json` and fill it in.

## Docs
- [How it works](docs/HOW_IT_WORKS.md)
- [Changelog](docs/CHANGELOG.md)
- [Tests](tests/README.md)

---
<sub>Esri, ArcGIS and ST_Geometry are trademarks of Esri. This project is not affiliated with Esri.</sub>
