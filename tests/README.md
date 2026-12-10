# Tests

These tests run **headless inside a real QGIS** (no GUI). Oracle is simulated: a fake database answers the plugin's SQL from synthetic data encoded in Esri's ST_GEOMETRY `POINTS` format. No Oracle server or Esri software is needed, and no real data is used.

| File | Covers |
|---|---|
| `test_integration.py` | Loading, the stored layer settings, local decoder vs Esri WKB, holes, multipart polygons, island-in-hole, attributes, attribute-only reads, expression push-down, identify, fid filters, subset string, real map rendering, fast overview mode (activation, pixel setting, exactness outside rendering), index vs scan plan, parallel sessions, Force 2D |
| `test_curves.py` | True curves from extended shape buffers: arc encodings (center and interior point), arcs on holes, the off / true-curve / segmentize modes, segmentation by angle and by distance, rendering |
| `test_geometry_as.py` | Polygons loaded as lines (rings, holes, perimeter, identify) and as points (all inside, L-shapes moved inside, true centroid for convex shapes, Z, Force 2D), rendering with and without fast overview |
| `test_parallel.py` | Parallel sessions 1/2/3/4/8/16 × every plan and view shape (index strips vertical/horizontal, data edge, full extent, plain scan), with expression and layer filters, plus real zoomed-in renders: exactly the expected features, no duplicates |
| `test_evw.py` | Versioned view: hybrid read (unedited rows from the base table, edited through `_EVW`) returns exactly the EVW features with edits, inserts and deletes; wrongly-encoded edited rows and a corrupt base row are never misplaced (envelope check) |
| `test_domains.py` | Esri coded-value domains and subtypes: the same codes in different domains per subtype, default-domain fallback, text domains, NULLs, subset requests, filters, unique values, parallel strips, Value Map widgets only where unambiguous |
| `test_combined.py` | Everything together as used in practice: versioned view (hybrid, misencoded edits), descriptions, value maps through the plugin's project hook, parallel sessions, fast overview, points layer, project save and reload |
| `test_domvalues.py` | Change source > Domain values: codes <-> descriptions per subtype in filters, query SQL, rule filters, data-defined properties, labels, categorized styles (to rule-based when ambiguous), value maps, Undo, the dialog controls |
| `test_selftest.py` | *Run tests*: a healthy setup reports only OK/INFO; typical failures (no `SDE.GDB_ITEMS`, feature class stored as `DATABASE.OWNER.TABLE` or missing, older copy still active, edit tables not visible, wrong password) each get the right plain-language message |
| `test_tune.py` | *Tune on current map view* (6 measured combinations, fastest applied), *Fastest settings* on any machine, and the collapsed *Advanced settings* box |
| `test_fasttable.py` | Fast attribute table: first page only, values on demand, Load next / scrolling / Load all / Stop, sorting (NULLs last), all filters (selected, visible on map, field filter with value-map descriptions, expression), selection both ways, select all / invert, move to top, copy, close; on an ST Geometry layer the id read selects only the key and no shape |
| `test_pg_real.py` | Change source against a **real PostgreSQL** (opt-in; a private cluster is created from the installed binaries on port 55432 and removed after): QGIS's PostgreSQL connection, Check's catalog / table / filter / query-layer SQL run on the server, a missing column FAILED with the server's reason, Apply and Undo both ways. Without PostGIS the moved-to-PostgreSQL layer cannot open, so that Apply must put the layer back unchanged; with PostGIS it must be valid |
| `test_batch_decoder.py` | numpy batch decoder vs per-row decoder on random data: 2D/3D, all Z layouts, points, lines, polygons, truncated rows. Must report 0 mismatches. |

## Running (Windows, OSGeo4W)
Use QGIS's Python launcher, e.g. `python-qgis.bat` from the OSGeo4W `bin` folder:

```
python-qgis.bat -W ignore tests\test_integration.py
python-qgis.bat -W ignore tests\test_curves.py
python-qgis.bat -W ignore tests\test_batch_decoder.py
```

Each script prints one PASS/FAIL line per check and a final `n/n passed` (or `TOTAL MISMATCHES: 0`).

The tests change the plugin's settings (`stgeometry/*` in QGIS settings) of the profile they run under, so use a test profile or reset the options in the plugin dialog afterwards.
