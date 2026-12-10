# ST Geometry Provider for QGIS: what it does and how it works

Version 2.4 · read-only · QGIS 3.34 to 4.x · Oracle with Esri SDE.ST_GEOMETRY

**Where to look:** first use → [Quick start](#quick-start-from-opening-qgis-to-a-working-project) · what it can't do → [§11 Limitations and considerations](#11-limitations-and-considerations) · unusual situations → [§24 Edge cases](#24-edge-cases) · before you rely on a project → [§25 Things to check in your project](#25-things-to-check-in-your-project) · something wrong → [§12 Troubleshooting](#12-troubleshooting) · domain codes ↔ descriptions between databases → [§26 Domain values](#26-domain-values-codes--descriptions-between-databases) · attribute table of a layer with millions of features → [§27 Fast attribute table](#27-fast-attribute-table-large-layers).

---

## Quick start: from opening QGIS to a working project

**Install (once).** *Plugins → Manage and Install Plugins → Install from ZIP* → `st_geometry_provider-2.0.zip`. Restart QGIS after an update; if an older copy is still active, QGIS shows a message saying so.

**Connection (once).** Either:
- a QGIS Oracle connection (*Browser → Oracle → New Connection*), or
- `st_geometry_connections.json` in your QGIS profile folder (§13). It survives plugin re-installs, and its `schemas` list keeps the table list short.

Leave the password empty if you want to be asked once per QGIS session.

**Open the dialog.** Use *Database → ST Geometry Provider → Add ST_Geometry Layer(s)...*. The same item is also in the *Layer* menu and on the toolbar. The window opens on the connection you used last time.

**Add tables (Layers tab).**
1. Press *List tables* and search by name.
2. Tick or select tables, set *Force 2D* and *Polygons as* if needed, then press *Add selected*.
3. A table that has a versioned view is read as the DEFAULT version, and its layer name ends with **EVW** (§10). Domain and subtype descriptions are shown automatically (§22).

**Add a query layer (Layers tab → Query layer).** Write Oracle SQL. The table's key (OBJECTID) or the columns to join on give the fast mode; a computed shape gives the in-memory mode (§20). Ctrl+Space suggests tables, columns, `sde.` functions and `SHAPE.` parts. To change the SQL later, right-click the layer and choose *Edit query...*.

**Work with the layers as usual.**
- Style, label, Identify, select, attribute table, filter.
- *Layer filter* is Oracle SQL. On a query layer, the SQL's own columns can be used there too (§20).
- Rule-based and data-defined styles use QGIS expressions, including `@map_scale`, `$area` and `$length` (§7).

**Move a project to another database (Change source tab).**
1. Pick the *Source DB* and *Source scheme* (the layers listed) and the *Target DB* and *Target scheme* (read from the target DB).
2. Fix target tables with a prefix / suffix in the *Target table* column (double-click), a query layer's SQL in **Edit...**. If the new database keeps domain descriptions instead of codes (or the reverse), choose the direction in *Domain values* and tick those fields (§26).
3. Press **Check**: the *Result* column shows each layer's full result (double-click it for a window). Fix a row and press **Check** again.
4. Press **Apply**, then **save the project**. **Undo** puts the layers back.

See §20 for details.

**Check a table on your database (General settings tab).** Select a table in the Layers tab and press *Run tests* (§23). Each result line is short and contains no names, so you can type it out of a closed network.

**Save the project.** Each layer stores its connection name, never a password. The key, type, CRS, extent and decoder settings are stored too, so reopening runs no detection.

---

## 1. In one paragraph

The plugin adds a new QGIS **data provider** called `stgeometry`. It reads Oracle tables whose shape column has the Esri type `SDE.ST_GEOMETRY` and shows them as normal QGIS vector layers. You can draw them, open the attribute table, use Identify, select, filter, label and style them.

It does **not** convert anything to Oracle `SDO_GEOMETRY`, and it never writes to the database. For each feature it asks Oracle for the geometry in the standard OGC **Well-Known Binary (WKB)** format, by calling Esri's own function `sde.st_asbinary`. QGIS reads WKB natively.

---

## 2. Does it convert ST_GEOMETRY to SDO_GEOMETRY?

**No.** Only two formats are involved: the stored Esri format and WKB.

```
 Oracle                                                     QGIS (your PC)
 ──────────────────────────────────────────────────────     ───────────────────────────────
 table row
   SHAPE  (SDE.ST_GEOMETRY object)
     │
     │  sde.st_asbinary(SHAPE)   ← Esri's own C library (st_shapelib),
     │                             called by Oracle through "extproc"
     ▼
   OGC WKB bytes  ──── network, 1000 rows per round trip ──►  QgsGeometry.fromWkb()
                                                              │
                                                              ▼
                                                   QGIS geometry (GEOS compatible)
                                                   drawn / identified / selected
```

Here is how this differs from the query layer you used before:

| | Old query layer | This plugin |
|---|---|---|
| Server-side conversion | `sde.st_astext` makes WKT text, then `SDO_UTIL.FROM_WKTGEOMETRY` (Java inside Oracle) makes SDO_GEOMETRY | `sde.st_asbinary` makes WKB (binary, no text, no Java, no SDO) |
| Transfer | SDO object, one LOB fetched per row | WKB bytes fetched inline, 1000 rows per round trip |
| Client | QGIS Oracle provider decodes SDO | QGIS decodes WKB directly |
| Z | Forced to 2D | Dropped by default ("Force 2D"); can be kept |
| Map extent filter | Envelope of the converted SDO | ST spatial index (`sde.st_envintersects`) |

---

## 3. How ST_GEOMETRY is stored (background)

`SDE.ST_GEOMETRY` is an Oracle object type with these main attributes:

| Attribute | Meaning |
|---|---|
| `ENTITY` | Shape type (point, line, polygon, multipart, has Z / M, …) |
| `NUMPTS` | Number of vertices |
| `MINX, MINY, MAXX, MAXY` (+ `MINZ/MAXZ`, `MINM/MAXM`) | Envelope (bounding box) |
| `AREA`, `LEN` | Pre-computed area and length |
| `SRID` | Id of the Esri spatial reference (`SDE.ST_SPATIAL_REFERENCES`) |
| `POINTS` | BLOB holding the vertices in Esri's compressed binary format: integer coordinates on the spatial reference's grid (false origin + XY units), delta-encoded |

The `POINTS` format is internal to Esri and not officially documented. That's why the plugin lets Esri's own `sde.st_asbinary` decode it, which guarantees exactly the same geometry ArcGIS sees.

A spatial index on an ST_GEOMETRY column is a **grid index**: a side table `S<layer_id>_IDX$` that maps grid cells to rows. `sde.st_envintersects` uses it.

---

## 4. What happens step by step

### 4.1 Adding a layer (done once per layer)

1. **Connection.** The plugin reuses a saved QGIS Oracle connection (Browser → Oracle), including its user and password or authentication config.
2. **Columns.** It reads `ALL_TAB_COLUMNS`. The ST_GEOMETRY column becomes the geometry, and the other columns become fields:

   | Oracle type | QGIS field |
   |---|---|
   | NUMBER(p≤9, 0) | Integer |
   | NUMBER(p>9, 0) / NUMBER(*,0) | Integer64 |
   | NUMBER(p,s>0), NUMBER, FLOAT, BINARY_* | Double |
   | VARCHAR2, NVARCHAR2, CHAR, NCHAR, CLOB, NCLOB | String |
   | DATE, TIMESTAMP* | DateTime |
   | BLOB, RAW, LONG, other object types (e.g. `GDB_GEOMATTR_DATA`) | skipped (logged) |

3. **Feature id (key).** In order of preference:
   - the SDE registration row id column from `SDE.TABLE_REGISTRY` (normally `OBJECTID`)
   - otherwise a column named `OBJECTID`
   - otherwise a single-column unique integer index
4. **CRS.** It reads the SRID from `SDE.ST_GEOMETRY_COLUMNS`, then the matching row of `SDE.ST_SPATIAL_REFERENCES`, and tries these in order:
   - the EPSG code
   - the WKT definition (Esri `GCS_WGS_1984` maps to EPSG:4326)
   - fallback EPSG:4326
5. **Geometry type.** It converts the first 50 non-null shapes and decides Point, Line or Polygon. If any of those shapes has Z or M, the layer gets Z or M too. The layer type is always the **Multi** variant (e.g. `MultiPolygonZ`), so single and multipart shapes can live in one layer.
6. **Extent.** It's read from `SDE.LAYERS` (instant). Only if the table isn't registered there does the plugin compute it from the shape envelopes.
7. **Saved in the layer source.** Key, geometry type and CRS are written into the layer source, so reopening a project skips detection.

### 4.2 Drawing the map

For every redraw (pan or zoom), QGIS asks the provider for the features in the visible extent. The plugin sends one SQL statement, simplified here:

```sql
SELECT t."OBJECTID", <only the columns the style/labels need>, sde.st_asbinary(t."SHAPE")
FROM   "OWNER"."TABLE" t
WHERE  sde.st_envintersects(t."SHAPE", :xmin, :ymin, :xmax, :ymax) = 1   -- ST spatial index
  AND  (<layer filter, if any>)
```

- If the visible extent contains the whole layer, the spatial condition is left out, so a plain scan is used.
- Rows arrive in batches of 1000. Each WKB becomes a `QgsGeometry`, and the feature goes to the QGIS renderer.
- With **parallel sessions** (default 4; 1–16 in the dialog), a big read is split into N parts that run at the same time on N Oracle sessions (§8).

### 4.3 Attribute table, Identify, selection

- **Attribute table.** QGIS asks for features *without geometry*, so the plugin leaves `st_asbinary` out of the SQL entirely. That's the cheapest possible query. On millions of features QGIS's table still reads every row before it shows one; use the **fast attribute table** (§27), which opens at once.
- **Identify / select by rectangle.** The index finds candidates by envelope. Then the plugin tests the **exact** geometry against the rectangle on the client, so only shapes that really intersect are returned.
- **Selection by id** (e.g. "zoom to selected"): `WHERE OBJECTID IN (...)`, in chunks of 1000.

---

## 5. Polygons: rings, holes, multipart

### 5.1 What Esri stores

An Esri polygon is a list of **rings** (closed paths), not a nested structure. A ring is either:

- an **exterior** ring (the outer boundary; Esri's own convention is clockwise), or
- an **interior** ring, which is a **hole** (counter-clockwise in Esri's convention).

### 5.2 What `sde.st_asbinary` returns (OGC model)

OGC WKB is nested. Esri's function groups the rings:

- each exterior ring together with the holes inside it becomes one OGC **Polygon** (exterior ring first, then its interior rings);
- if there is more than one exterior ring, the result is a **MultiPolygon**.

So a "polygon with 2 rings" can be either of two things, and both are handled correctly:

| Case | Rings | WKB from Oracle | In QGIS |
|---|---|---|---|
| Polygon with a hole | 1 exterior + 1 interior | `Polygon` with 2 rings | Hole is empty (not filled), area excludes the hole |
| Two separate parts | 2 exteriors | `MultiPolygon` with 2 polygons | One feature, two filled parts |
| Island inside a hole | exterior + hole + exterior inside the hole | `MultiPolygon`: (exterior + hole), (island) | Drawn correctly |
| Many holes | 1 exterior + N interiors | `Polygon` with N+1 rings | All holes empty |

### 5.3 What the plugin does with them

- **Ring structure is passed through untouched.** No re-ordering, re-orienting, merging, dissolving or "fixing".
- **Single Polygon to MultiPolygon.** A single polygon is wrapped as a MultiPolygon with one part, so the whole layer has one type. This changes no coordinates, rings or holes.
- **Ring orientation doesn't matter in QGIS.** Drawing, area, length, identify and spatial predicates (GEOS) all work whichever way the rings are oriented. The plugin doesn't change orientation.
- **Validity is not changed.** Esri's "simple" rules are close to OGC validity but not identical; some ring self-touching cases are treated differently. If you run QGIS geoprocessing that needs strictly valid input, check first with *Vector → Geometry Tools → Check Validity* and fix with *Fix Geometries* if needed. Plain display and identify don't need this.

### 5.4 Lines and points

- **Lines.** A single path becomes `LineString`, several paths become `MultiLineString`. The layer is always `MultiLineString(Z)`.
- **Points.** `Point` or `MultiPoint`. The layer is always `MultiPoint(Z)`.

---

## 6. Other geometry details

| Topic | Behaviour |
|---|---|
| **Z values** | Kept when the data has Z. "Force 2D" drops Z and M on the client. |
| **M values** | Kept if present, otherwise none. |
| **Precision** | Coordinates come from Esri's integer grid as doubles. The plugin applies **no rounding**; you get what ArcGIS stores. |
| **NULL / empty shapes** | Feature appears in the attribute table without geometry; never drawn. |
| **True curves** | ST_GEOMETRY holds densified vertices. In geodatabases, ArcGIS keeps true-curve parameters separately (the `GDB_GEOMATTR_DATA` BLOB column), which the plugin skips. You see the densified shape that the ST functions also see. If WKB ever contained curves, they'd be segmentized. |
| **CRS** | Auto-detected from the SDE spatial reference (fallback EPSG:4326). If the QGIS project CRS differs, QGIS reprojects on the fly. |
| **Mixed geometry types in one table** | The layer type comes from the first 50 shapes. Shapes of another kind (rare) aren't drawn by the layer's renderer. |

---

## 7. Filters and expressions

- **Layer filter** (*right click → Filter…*): plain **Oracle SQL WHERE clause**, e.g. `"STATUS" = 'A' AND "AREA_M2" > 1000`. It's validated against Oracle first and stored in the layer source (`sql=`). All queries, counts and unique-value lists respect it.
- **QGIS expressions** (select by expression, rule-based styles, attribute table filter). Simple parts are translated to Oracle SQL so filtering happens in the database:
  - `=`, `<>`, `<`, `<=`, `>`, `>=`
  - `LIKE`, `ILIKE`, `NOT LIKE`
  - `IN`, `NOT IN`
  - `IS NULL`, `IS NOT NULL`
  - `AND`, `OR`, `NOT`
  - `+`, `-`, `*`, applied to number and text columns

  Anything else (functions, dates, `$area`, …) is evaluated by QGIS. QGIS always re-checks the **whole** expression on what comes back, so the translation only affects speed, never results.

### Expression variables and geometry functions
ST Geometry layers are ordinary QGIS vector layers, so every expression variable and function works. This covers rule-based and data-defined styles, labels, the field calculator in virtual fields, select by expression, actions and print layouts.

| Kind | Examples | Notes |
|---|---|---|
| Map and project | `@map_scale`, `@map_extent`, `@project_crs` | Rules such as `CASE WHEN @map_scale > 8000 THEN L > 0.8 ELSE L > 0 END` work. On a query layer's SQL columns they are fast (§20). |
| Layer and feature | `@layer_name`, `@id` / `$id`, `@row_number` | `$id` is the layer key (OBJECTID), or the row number of a query layer without a unique key. |
| Geometry | `$area`, `$length`, `$perimeter`, `$x`, `$y`, `area($geometry)` | Computed by QGIS from the geometry. `$area` / `$length` use the project's ellipsoid and units (*Project → Properties → General*). `area($geometry)` uses layer units, which are degrees for EPSG:4326. |
| Stored measures | `SHAPE.len`, `SHAPE.area` | These are **Oracle**, not QGIS expressions. Use them in a query layer's SQL (no per-row Esri call). In QGIS expressions, use the SQL column they produce. |

**Two places do not take QGIS variables:**
- **Layer filter.** It is Oracle SQL, so `@map_scale` can't be used there. Put scale logic in renderer rules or in scale-dependent visibility instead.
- **Fast overview.** When zoomed out with *Simplify on provider side* ticked (§15), a feature smaller than one pixel arrives as a pixel-sized square. Styles that use `$area`, `$length` or a geometry generator see that square, not the real shape. Untick the option, or set its *maximum scale*, if a style depends on exact geometry at small scales.

`$area` and `$length` are computed per feature on every redraw. On millions of features, a value precomputed in a query layer (`SUM(t.SHAPE.len)`) or a stored field is much cheaper.

---

## 8. Performance design (everything that makes it fast)

Early measurements with the Qt OCI driver showed that reading the raw LOB, `st_asbinary` and `st_astext` all cost about the same per row. So the time went into **per-row LOB fetching**, not into the conversion itself. For small views, the ST spatial index was an order of magnitude faster than a plain envelope-column filter. The design follows from that:

**Database side**

1. **LOBs fetched inline.** The python-oracledb driver is told to return BLOB/CLOB values as plain bytes/strings inside each batch, instead of LOB handles that each need an extra round trip. This was the main bottleneck.
2. **Batches of 1000 rows** (array size + prefetch) per network round trip.
3. **ST spatial index** for the map extent (`sde.st_envintersects`); skipped when the whole layer is visible.
4. **Parallel sessions** (default 4). A big map read is split into N parts fetched concurrently, each on its own Oracle session.
   - With the spatial index, the **view is cut into N strips**. Each session searches the index only inside its strip, and each feature belongs to exactly one strip: the one containing its envelope corner, clipped to the view. The index work is **divided** between the sessions, never repeated.
   - Without the index (plain scan or whole layer), rows are split by OBJECTID ranges, so each session reads only its own part of the table.
   - The first and last ranges are open-ended, so rows added later are never missed.
5. **Pipelining.** Background threads fetch the next batches while QGIS builds features from the current one. A bounded queue keeps memory constant. Cancelling a redraw stops the threads.
6. **Connection pool** (up to 64 sessions, kept open), so redraws don't reconnect.
7. **Only the needed columns.** Rendering asks only for the columns the style and labels use, and the attribute table asks for no geometry.
8. **Bind variables** for the extent and filter values, so Oracle reuses the parsed statement on every pan.
9. **Row limits pushed to Oracle** (`FETCH FIRST n ROWS ONLY`), only when that's provably exact.
10. **Metadata is cheap.** The extent comes from `SDE.LAYERS`, the OBJECTID range from the unique index, and detected key, type and CRS are saved in the project, so a reopen runs no detection.

**Client side (per feature)**

11. WKB is handed straight to QGIS's C++ parser (`fromWkb`); there's no Python-side geometry parsing.
12. The geometry is converted to Multi or Z only when its type differs from the layer type.
13. Attributes are copied as one list; only DATE/TIMESTAMP columns need conversion.
14. Fields are attached without re-initialising, and the coordinate transform is skipped when not needed.

**Settings in the dialog**

- **Driver:** always Auto (python-oracledb, fallback Qt OCI); not a user choice since 1.7.
- **Parallel sessions** (General settings tab): 1 to 16. 1 means a single session and no background threads.

**QGIS settings that also help** (Settings → Options → Rendering):

- **Render layers in parallel:** on (default).
- **Use render caching where possible:** on (default). Redraws after selection or labelling changes reuse the cache.
- **Simplify geometry / threshold:** on (default). It's done on the client and greatly speeds up drawing of detailed polygons when zoomed out.
- Use **scale-dependent visibility** on very large layers, so they aren't drawn at small scales.
- Keep the **project CRS = EPSG:4326** if possible to avoid on-the-fly reprojection.

> **Note for the DBA:** while a big layer is being drawn, the plugin may use up to *N* (parallel setting) extra sessions for that layer. Idle sessions stay in a pool, up to 48 per connection, until QGIS closes. Set "Parallel sessions" to 1 to use one session per read.

---

## 9. Drivers and connections

| Driver | When used | Notes |
|---|---|---|
| **python-oracledb thin** | Default | Pure Python, needs no Oracle client. Fastest path. |
| **python-oracledb thick** | Automatic if the server refuses thin mode (e.g. some network-encryption setups) | Uses the Oracle client libraries QGIS ships with (`oci.dll`) |
| **Qt OCI (QOCISPATIAL)** | Automatic fallback, or chosen in the dialog | The driver QGIS uses itself. Slower (LOBs fetched row by row, no parallel). |

python-oracledb is taken from QGIS's own Python when it has it; otherwise the copy bundled in the plugin's `ext/` folder is used (python-oracledb 3.3.0, plus cryptography 45.0.7, cffi 1.17.1 and pycparser 2.22 for thin mode, built for Python 3.12 / Windows 64-bit - see `vendor/README.md`). With neither, the Qt OCI driver is used.

Credentials come from the QGIS connection or authentication config. If none are saved, the plugin asks once per QGIS session and keeps them only in memory.

---

## 10. Versioned data

- By default the plugin reads the **base table**. With **traditional versioning**, edits that sit in the version delta tables (`A<n>` / `D<n>`) and haven't been compressed into the base table are **not visible** there.
- Since 1.7 a table that has a versioned view is **always read through `<TABLE>_EVW`** (the **DEFAULT** version), and the layer name ends with **EVW**. Tables without one are read directly. Other named versions aren't supported.

### Fast and exact: the hybrid read
`_EVW` is a complex view (base table, minus deletes, plus adds, across version states). Oracle can't use the ST spatial index through it efficiently, so querying it directly is slow. The plugin therefore splits each read in two:

| Features | Read from | Why it's exact |
|---|---|---|
| **Never edited** (OBJECTID in neither delta table `A<n>` nor `D<n>`) | the **base table**, with the ST index, parallel strips and the local decoder | Without any edit, the base row *is* the DEFAULT row |
| **Edited** (OBJECTID in `A<n>` or `D<n>`) | **`<TABLE>_EVW`**, shapes converted by Esri (`sde.st_asbinary`) in the same query | Esri's view decides their DEFAULT state (updated, inserted or deleted); edit tables may be written by other clients, so their shapes never go through the local decoder |

Edited shapes stored with another SRID than the layer (e.g. written by an SQL/ETL process) are converted with `sde.st_transform`, or not drawn if that fails; every Esri-converted shape must also match Esri's stored envelope - a building is never drawn in the wrong place.

The same protection applies on every path (1.7):
- **Local decoder off** (not verified for the table): Esri converts every shape, and Esri's stored envelope is read with it; a shape that does not match it is not drawn.
- **Versioned view read directly** (the delta tables are not visible to the user, so no hybrid read): shapes with another SRID than the layer are not drawn (whether `sde.st_transform` works for them cannot be checked cheaply there).
*Run tests* → **EVW code** ends with `L=1/0` (local decoder on/off).

**Which version:** Esri's `<TABLE>_EVW` shows the version state set in the Oracle session, and keeps it while the session lives. The plugin reuses sessions (pool), so each time a session is taken it is set to the **current state of DEFAULT** with `sde.version_util.set_current_version` - the map shows what ArcGIS shows on DEFAULT. Without versions, or without the right to call it, nothing is set (reported as `V=0` / `V=-` in the Sea code).

**Features in the wrong place you can see:** select a few on the map (keep them in view) and press *Run tests* on that table. Each selected feature is drawn again with the map's own view, overview and parallel settings (and once by its id alone) and compared with Esri's envelope in `<TABLE>_EVW` and in the table, its rows in the A/D delta tables and its SRID. The result is the **Sea code** line: `W=H S=<srid> L=1 P=4 n=2 | #1:a1d0v1t1 s11 e1 F=v R=v | ...` - `F`/`R` say whether the shape read by id / drawn on the map sits on the versioned view's envelope (`v`), the table's (`t`), both (`b`), neither (`0`), and `kK` how far away (10^K map units).

`<n>` is the feature class's registration id in `SDE.TABLE_REGISTRY`; the match is always on its registered row id column (the one `D<n>.SDE_DELETES_ROW_ID` refers to), even when the layer uses another key. The unedited part uses two separate `NOT IN` subqueries (one per delta table), which Oracle runs as hash anti-joins on every version. The edited set is re-read on every map read, so edits show up as soon as they're saved. Unless edits are never compressed, the edited share is small, and the read costs about the same as a plain table read.

The log shows `versioned view read as hybrid …` when the layer loads, and the timing log shows `evw=hybrid`. If the delta tables aren't visible to your user, the plugin reads `_EVW` directly (slower, same result).

---

## 11. Limitations and considerations

### What it does not do
- **Read-only:** no editing, no inserts, no deletes. Use ArcGIS, or move the layer to PostgreSQL with *Change source*, if you need to edit.
- **QGIS Server:** not supported yet. The provider is designed so it can be loaded there later, but that isn't packaged yet.
- **Versions:** it reads the base table, or the **DEFAULT** version through `<TABLE>_EVW`. Other named versions and historical moments are not supported (§10).
- **True curves:** shapes are drawn densified, as Esri stores them (§17).
- **Raster, annotation, dimension, topology and network** datasets are not read. Only feature classes and tables with an ST_GEOMETRY column are read.
- **SDO_GEOMETRY tables** are not handled by this plugin. Use QGIS's own Oracle provider for them.

### Data and keys
- Tables with **no integer unique key** need `key='COLUMN'` in the layer source.
- **Layer extent:** the exact extent is computed when the layer is added and refreshed in the background on every project open. Until then, *Zoom to layer* uses the stored extent.
- **Mixed geometry types** in one table: the layer type comes from the first 50 shapes. Shapes of another kind are not drawn (§6).
- **CRS:** detected from the SDE spatial reference, with EPSG:4326 as the fallback. If a layer appears in the wrong place, set its CRS by hand (*Layer Properties → Source*) and look at the ST_Geometry log.
- **Domains:** descriptions are read when the project opens. Domains changed in ArcGIS later appear after a reopen or *Refresh*. If a field's domain differs between subtypes, it gets no Value Map (§22B).

### Query layers
- **SQL columns are a snapshot.** The SQL runs when the layer loads, on *Reload* and on *Edit query*. Shapes and table columns are always live, but values computed by the SQL (e.g. `TOTAL_LEN`) and the list of kept keys change only when the SQL runs again. To refresh, press *Update* in *Edit query...* (same SQL), reopen the project, or run `iface.activeLayer().reload()` in the Python console.
- **Computed-shape mode keeps every row in memory.** That's fine for thousands of rows but not for millions. For big tables, prefer the fast mode: return the key or join columns, not a computed shape.
- **The 5,000 limit.** Up to 5,000 keys or names are sent to Oracle as an IN list, so only those rows are read. Above that, the rows are read and dropped on your PC before decoding. That is still correct but slower. Narrow the SQL's WHERE if you can.
- **Mixed filter parts** (a table column and an SQL column in one OR) are tested on each feature. That is slower, and it turns off the pixel merging of the fast overview. Prefer top-level ANDs.
- **Feature count** with a filter on SQL columns is one Oracle COUNT when ≤ 5,000 values pass. Above that, the plugin counts by reading the rows, which is slow on millions.
- **Oracle SQL only:** the layer filter and query SQL are Oracle syntax. QGIS expression syntax is used only for the filter parts on the SQL's own columns.

### Change source
- **Which layers move:** only ST Geometry and PostgreSQL layers. Other layers (files, QGIS Oracle, WMS) stay as they are.
- **Feature ids differ** between databases. Anything saved by feature id (e.g. a stored selection) won't match. Relations and joins by field values are kept.
- **Geometry and key come from the target.** Esri's ST_GEOMETRY column and registered row id in Oracle; `geometry_columns` and the primary key in PostgreSQL. A PostgreSQL table without a primary key needs one (or a unique integer column) to load well.
- **SQL translation is common syntax only.** Oracle-only or PostgreSQL-only constructs fail Check with the reason, and you fix them with *Edit...* (§20, §24).
- **Moving a query layer to PostgreSQL** needs the layer to have been loaded once in this session, so its SQL is analysed. Otherwise Check says *open it once first*.
- **Value maps moved to PostgreSQL** stay as copies of the descriptions. They aren't refreshed from the geodatabase there.
- **Domain values** (codes <-> descriptions): only plain comparisons (`=`, `<>`, `IN`, `NOT IN` with values) are changed; ordered comparisons, `LIKE` and the short `CASE "F" WHEN` are reported and stay as they are; calculations, map tips, actions and layouts stay as they are without a report (§26). The descriptions must be stored exactly as in the geodatabase XML (spaces, case).
- **Nothing is saved** until you save the project. *Undo* works until QGIS closes.

### Performance and the database
- **Sessions:** a large layer uses up to *Parallel sessions* (default 4) Oracle sessions while drawing. Idle sessions stay pooled until QGIS closes (§8). Lower it on a shared database.
- **Very large layers:** use scale-dependent visibility or provider-side simplification (§15). Drawing millions of features at full detail will always cost time on the network.
- **Spatial filtering** uses the envelope index. Exact geometry tests are done in QGIS only where QGIS asks for them (identify, selection).
- **Credentials:** a password in `connections.json` is plain text (§13). Project files hold only the connection name.

---

## 12. Troubleshooting

- **View → Panels → Log Messages → "ST_Geometry"**: connection and driver used, detection results, skipped columns, and the full SQL of any failed query.
- **Run tests** (General settings tab) gives short code lines without coordinates or names, safe to share.
- If anything misbehaves after an update, set **Parallel sessions = 1** (General settings tab). This switches to the simplest single-session code path. The driver is not a choice since 1.7: Qt OCI is used automatically when python-oracledb can't connect.
- **A layer is empty or slow after reopening a project:** look in *Log Messages → ST_Geometry*. A filter that no longer fits the table (e.g. a renamed column) shows as `invalid filter '…'`, or as an Oracle error with the full SQL. Fix it in *Filter…*.

### Layer source format (advanced)

```
stconn='MyOracleConn' table="OWNER"."PARCELS" (SHAPE) key='OBJECTID' type=MultiPolygonZ stcrs='EPSG:4326'
   optional:  stforce2d='1'   stevw='1'   stgeomtype='polygon|line|point'   sql=<Oracle WHERE clause>
```

Python: `QgsVectorLayer(source, "Parcels", "stgeometry")`

---

## 13. Spatial plan per view and standalone connections

### Index or plain scan, chosen for every map read
On a large table, the ST grid index (`sde.st_envintersects`) costs roughly a fixed amount **per returned row** (tens of µs). A full scan comparing the envelope columns (`SHAPE.MINX … MAXY`) has a fixed cost that depends on table size, not on the view. For views holding millions of features, the scan wins; for small views, the index wins.

So for every map read the plugin estimates the rows in view:

`estimate = (view ∩ data extent area / data extent area) × table rows (Oracle statistics)`

It then picks one of three plans:

| Situation | Plan |
|---|---|
| View contains the whole data extent | no spatial condition at all |
| Estimated rows > threshold (Auto: 10 % of the table, at least 50,000) | plain scan with envelope conditions (`minx <= :x2 AND maxx >= :x1 …`) |
| Otherwise | ST grid index (`sde.st_envintersects`) |

For this to work the plugin needs the **exact data extent**. `SDE.LAYERS` can hold a much larger extent than the data (yours did). When a layer is added, the plugin runs a scan (always on since 1.7; earlier versions had a dialog option *"Compute exact data extent"*) (`MIN/MAX` of the envelope columns; for a versioned view: the unedited base rows plus the edited rows) and stores the result in the layer source (`stext=`). From then on, *Zoom to layer* is exact too. Because the data is live, each time the layer opens (e.g. a saved project) it starts at once with the stored extent and recomputes it in the background (a silent QGIS task, one per table within two minutes); the new extent replaces the old one when it is ready.

When a layer is added, its detected key, geometry type, CRS and extent are now written into the layer source. Saved projects reopen with **no detection queries**.

### Standalone connections: `connections.json`
The plugin no longer needs a QGIS Oracle connection. Fill in `connections.json` in the plugin folder (the zip ships it as a template). To keep it when the plugin is re-installed, save it as `st_geometry_connections.json` in your QGIS profile folder; that copy is used first:

```json
{
  "connections": [
    { "name": "GIS production", "host": "db-server", "port": 1521, "service_name": "ORCL",
      "username": "gis_reader", "password": "", "schemas": ["GIS_OWNER"] }
  ]
}
```

- **Where the file is looked for** (the first that exists wins):
  1. the path in the environment variable `ST_GEOMETRY_CONFIG`
  2. `connections.json` in the plugin folder
  3. `st_geometry_connections.json` in the QGIS profile folder, which survives plugin re-installs
- Instead of `host`/`port`/`service_name`, you can give a `dsn` (TNS alias or full descriptor).
- `schemas` (optional) limits the table list to those owners.
- **Credentials:** if `username` or `password` is empty, the user is asked once per QGIS session. Layers store only the connection *name* (`stcfg='GIS production'`), never the password, so project files contain no credentials.
- **Security:** a password written in the file is plain text, readable by anyone who can read the file. Prefer an empty password (asked once per session), or a read-only database account limited to the needed schemas.

### Timing log
Off by default and not in the dialog since 1.7. When on, every map read writes two lines to *Log Messages → ST_Geometry*:

- a `start` line with the chosen plan (`spatial=index|scan|none`);
- an end line with `rows`, `wait_db` (Oracle plus network), `build` (Python), `qgis` (drawing) and `total`.

---

## 14. Local decoder for the Esri POINTS blob

Measurements showed that the **per-row conversion on the server** (`sde.st_asbinary`, run in Esri's external process) was a main cost: many parallel sessions made drawing much faster. The plugin can skip that conversion. It reads the stored `POINTS` bytes and decodes them in Python on your PC.

### The format (reverse engineered from synthetic samples, no real data)
| Part | Content |
|---|---|
| Bytes 0–7 | Header (payload length, flags). Not needed for decoding. |
| Bytes 8… | A stream of variable-length signed integers. **First byte:** `0x80` = more bytes follow, `0x40` = negative, low 6 bits = value. **Next bytes:** `0x80` = more, low 7 bits = value. |
| Vertices | The first vertex is absolute. Every following vertex is the **difference to the previous one**, and the chain continues across rings and parts. |
| Coordinates | `x = value / XYUNITS + FALSEX`, `y = value / XYUNITS + FALSEY`. The parameters come from `SDE.ST_SPATIAL_REFERENCES`. |
| Z | Follows the X/Y values. The exact layout is detected per layer. |
| Polygon rings | **No ring markers.** A ring ends where it returns to its own start point (an exact integer comparison). Rings inside an earlier ring become its holes; rings outside start a new part (MultiPolygon). |

### Safety: it never guesses silently

**Envelope check on every row.** Esri stores each shape's bounding box (`MINX … MAXY`) next to its `POINTS`. Every locally decoded geometry, in batch or per row, must reproduce that box (within the coordinate grid). If it doesn't (for example an edit-table row written differently), the row is converted by Esri on the server instead. A wrongly decoded shape can therefore never be drawn in the wrong place. Cost: about 0.3 µs per feature.

1. **Verification at layer load.** For each layer, 300 rows are decoded locally *and* converted by Esri (`sde.st_asbinary`), then compared vertex by vertex: same parts, same rings, same coordinates within the grid resolution. Ring orientation is ignored, because it doesn't matter to QGIS.
   - The decoder is switched on only for the shape types (entity codes) whose sample rows **all** matched.
   - The Z layout is chosen the same way. If Z can't be verified but X/Y can, the decoder is used only for layers with **Force 2D** ticked.
2. **Unverified shape types go to Esri.** The SQL asks Oracle to convert only those rows:
   `CASE WHEN SHAPE.entity IN (<verified>) THEN NULL ELSE sde.st_asbinary(SHAPE) END`
3. **Per-row fallback.** If a single row doesn't decode cleanly (unexpected value count, unclosed ring), it's fetched once from Esri by its OBJECTID. For polygons with several rings, the decoded area is also checked against Esri's stored `AREA`.
4. **Status** is written to *Log Messages → ST_Geometry* when the layer loads (`local decoder ON entities=[8] … verified 300/300 rows` or the reason it's off). Every timing line shows `decoder=local|server` and `fallback=<rows sent to Esri>`.

### Settings
- Always *local decoder where verified* (since 1.7 not a user choice): shapes the decoder can't verify still go to Esri's `st_asbinary`.

### Refinements
- **Verify once, not on every open.** When a layer is added, the verified decoder settings and spatial-reference parameters are stored in the layer source (`stdec=`). So is the OBJECTID range used for splitting reads (`stkeys=`). Reopening a project runs no verification and no spatial-reference or key-range queries. Protection stays the same: only verified shape types are decoded locally, and any row that doesn't decode cleanly still goes to Esri. To re-verify (e.g. after changing Force 2D), re-add the layer.
- **The decoder writes the layer's Multi type directly** (`MultiPolygon(Z)`, `MultiPoint(Z)`, `MultiLineString(Z)`), so features need no type conversion afterwards.
- **Faster inner loops:** iterator-based integer parsing; ring splitting by integer closure without building a tuple per vertex; scaling by a precomputed inverse; and X/Y(/Z) interleaving through array slice assignment.

---

## 15. Provider-side simplification (fast overview) inside the single live layer

**Goal:** one live layer that stays fast when millions of features are in view, with no second layer and no cache.

**How:** when QGIS draws a layer with *Simplify geometry* on, its request carries the simplification threshold in map units (threshold pixels × the size of one pixel). The plugin keeps **one query** (the spatial filter runs once), but the geometry columns depend on each feature's stored envelope:

| Feature | What Oracle returns |
|---|---|
| **Large** (envelope ≥ cell) | full geometry (local decoder / Esri) |
| **Sub-cell** (envelope < cell) | only the id, the style attributes and its cell (`FLOOR(minx/cell), FLOOR(miny/cell)`). **No geometry bytes, no Esri conversion, no decoding.** |

On your PC, sub-cell features with the **same cell and the same style values are merged**, and only the first one is drawn. Each merged cell is drawn as **one cell-sized square** (or a point/short line for point and line layers). A sub-pixel feature can't look different from a pixel anyway, so the map looks the same. The rows returned depend on **screen size**, not table size.

**Exact everywhere else.** Identify, selection, attribute table, export, processing and labels all use requests without the pixel information. They always get real geometries and real feature counts.

**Side effects at small scales, worth knowing:**
- A *selected* feature that is smaller than a pixel may not be highlighted, because its pixel may be represented by a neighbour's id.
- Styles based on geometry (e.g. colour by `$area`, geometry generators) see the pixel square for sub-pixel features.
- Labels on sub-pixel features are placed on the pixel square. Such labels are usually hidden by label collision anyway.

**Control: QGIS's own layer setting** (1.7; no plugin setting) - Layer Properties → Rendering → **Simplify geometry**:
- **Simplify on provider side if possible** - ticked: sub-threshold features are not fetched (this section); unticked: every shape is fetched and QGIS simplifies on your PC as for any provider. The plugin ticks it **once** for every ST Geometry layer that enters a project (marked in the project, so unticking it is kept).
- **Simplification threshold** (pixels, default 1) - the cell size. Higher = faster but coarser when zoomed out.
- **Maximum scale at which the layer should be simplified** - zoomed in past it, QGIS asks for no simplification and every shape is read.
- **Simplification algorithm** - QGIS's own simplification of the shapes it draws; the plugin only decides which shapes are fetched.
- *Simplify geometry* unticked: no simplification at all.

The timing log shows `provider-simplify threshold=<N>px cell=<cell size>` on the start line and `cells=<merged rows>` on the end line.


---

## 16. Shapes supported (tested in QGIS 4.2.3)

| Shape | Supported | Notes |
|---|---|---|
| Polygon with one or more holes | ✅ | Holes stay empty. Tested: 1 hole, 2 holes. |
| Multipart polygon | ✅ | Each exterior becomes its own part. Tested: 2 parts with a hole in one. |
| Island inside a hole | ✅ | Becomes a separate part, like Esri's own output |
| Lines, multipart lines, points, multipoints | ✅ | Each type is decoded locally only if verification passes; otherwise Esri converts it |
| **Arcs / true curves** | ✅ (optional) | See §17. With curves off, the ArcGIS densified shape is shown. |

**Test method:** a synthetic table (3,000 features: buildings, parcels, holes, multipart, island-in-hole, Z values) encoded in Esri's `POINTS` format was served by a simulated Oracle to the real QGIS 4.2.3 engine. The results were compared with the reference geometry: parts, holes and coordinates matched, with 0 mismatches.


---

## 17. Arcs

Esri stores every shape with its arcs already as short segments; that is what ArcGIS draws and what the plugin draws. Since 1.7 the plugin no longer reads the separate true-curve column (`SE_ANNO_CAD_DATA` / `GDB_GEOMATTR_DATA`) and has no arc settings - one way to draw, the same as ArcGIS, nothing to configure. Layers saved with arcs by an older version open with Esri's shape (their `starcs=` / `stcurve=` are dropped from the source).

---

## 18. Profiled optimisation (QGIS 4.2.3)

Profiled with cProfile on 20,000 features inside QGIS 4.2.3. Each change was checked against the previous behaviour.

| Change | Effect |
|---|---|
| **Batch decoding with numpy.** Rows are consumed 1,000 at a time. The Esri `POINTS` blobs of a whole batch are decoded in one pass (integer parsing, signs, difference sums, grid scaling, ring-closure checks), and each feature then only gets its bytes sliced and handed to QGIS. | Local decoding **~2.5× faster** (≈9 µs vs 23 µs per feature). Tested byte-identical to the per-feature decoder on 24,000 random features: 2D/3D, all four Z layouts, points, lines, polygons, truncated rows. **0 differences.** |
| Rows the batch can't handle (multi-ring polygons, truncated or mixed 2D/3D rows) | Fall through to the unchanged per-feature path |
| Raw WKB handed to QGIS directly (no `QByteArray` wrapper) | −0.8 µs per feature |
| Overview pixel cells written directly as WKB in the layer's type | **2.2× faster** per cell, identical geometry |
| numpy missing | Automatically falls back to per-feature decoding |

**Result:** the plugin plus QGIS costs about **9 µs per feature with geometry** and about 5.6 µs for attribute-only reads. Rows are handed over in whole batches (no per-row Python call); each binary geometry is one struct-packed header plus one slice of the coordinate buffer; batch-decoded geometries already have the layer type and skip the per-feature type check. An attempt to also build all binary geometries in a single numpy buffer turned out slower and was dropped. All test suites pass: 36/36 functional and 14/14 true-curve tests.


---

## 19. Loading polygons as lines or points

Add-layer dialog → **Load polygons as** (polygon tables only):

| Mode | Geometry per feature | Layer type |
|---|---|---|
| Polygons (default) | as stored | MultiPolygon(Z) |
| **Lines** | the polygon's boundary: every ring (outer rings and holes) becomes a line | MultiLineString(Z) |
| **Points** | the **centroid**. If the centroid falls outside the polygon (U/L shapes, multipart features), QGIS's *point on surface* is used, a point guaranteed to lie inside. Z is taken from the polygon. | Point(Z) |

- **Per layer, not global.** The mode is stored in the layer source (`stgeomas='boundary'` or `'point'`), so the same table can be added several times, e.g. as polygons and as labelled points.
- **Where it happens.** The conversion runs on your PC right after the geometry is decoded, so identify, selection and distance tools work on the lines or points. Spatial filtering still uses the polygon's envelope, which always contains its boundary and its interior point. In fast overview mode, merged pixel cells are drawn as points or short lines to match the layer type.
- **Attributes and feature ids** are unchanged.


---

## 20. The dialog (1.7) and the defaults

*Add ST_Geometry Layer(s)…* opens one window with the connection on top and three tabs. The connection list shows every connection of `connections.json` (marked `[connections.json]`) and then the QGIS Oracle connections; the window opens on the one used last time. Each layer stores its own connection, so a project can mix connections.

**Layers** - *List tables*, search, the table list, *Query layer* and *Add selected*.

*Query layer* adds a layer defined by your own Oracle SQL, like a QGIS SQL query layer: it has **exactly the columns and the records the SQL returns** - columns, WHERE, GROUP BY / HAVING, ORDER BY, functions, joins with other tables and Esri spatial tests (`sde.st_intersects`, ...). Right-click the layer > **Edit query...** changes the SQL in place (name and style kept; a wrong SQL shows Oracle's reason and the layer stays as it was). The editor suggests tables, the columns of a table after its alias and a dot (`t.`), Esri functions after `sde.` and the stored parts of a shape after `SHAPE.` (`len`, `area`, ...); Ctrl+Space shows them at any time.

The fastest way to give every road that passes the WHERE the total length of all roads with its name (layer units, degrees for EPSG:4326):

```sql
SELECT t.NAME,
       SUM(t.SHAPE.len) AS TOTAL_LEN
FROM "GIS"."ROADS_EVW" t
WHERE t.NAME IS NOT NULL
GROUP BY t.NAME
```

The layer: OBJECTID, NAME, TOTAL_LEN. Oracle sends one row per name (no sort, unlike `OVER (PARTITION BY ...)`); every road is joined to its name's row. For a SQL on the layer's own table, its WHERE also decides which roads are in the layer and is sent with every read, so roads it leaves out are never fetched.

How it is read:

* **Fast** - the SQL returns the table's key (OBJECTID) or table columns to join on, and no computed shape. The SQL runs **once** (when the layer loads, on reload and on *Edit query*); its rows are kept by key / join columns. Shapes and table columns come from the plugin's normal reader (spatial index, parallel sessions, local decoder) and only the SQL's records are shown. A one-table WHERE is sent with every read; with up to 5,000 keys (e.g. buildings intersecting sites) only those keys are read. The SQL's own columns can be used in the layer **Filter** (e.g. `"TOTAL_LEN" > 1000`): the table has no such column, so the filter is split at its top-level ANDs - parts on table columns only go to Oracle, parts on SQL columns only filter the kept rows once in memory (QGIS expression syntax; then only the remaining keys are read), and a part using both (e.g. with OR) is tested on each feature. They are typed like Oracle columns, so expressions, labels and data-defined properties work on them. With GROUP BY, table columns selected but not grouped (e.g. `t.TYPE` next to `SUM(t.SHAPE.len) ... GROUP BY t.NAME`, which Oracle refuses with ORA-00979) are columns of each feature: the plugin leaves them out of the SQL it sends and reads them with the feature. **Renderer rules on SQL columns are fast**: a rule such as `CASE WHEN @map_scale > 8000 THEN L > 0.8 ... END` is tested once per row of the SQL (per name) at the current scale; only the features of the names that pass are read (up to 5,000 names: an IN list sent to Oracle; more: the others are dropped before their shapes are decoded).

  ```sql
  SELECT b.OBJECTID, s.SITE_NAME
  FROM "GIS"."BLDG_EVW" b, "GIS"."SITES" s
  WHERE sde.st_intersects(b.SHAPE, s.SHAPE) = 1
  ```
* **Computed shapes** - the SQL returns a shape it computes (`sde.st_buffer`, `st_intersection`, ...) or no key: it runs once, Esri converts the shapes (`sde.st_asbinary`) and the features are kept in memory. The feature id is the key when the SQL returns it with unique values, otherwise the row number.

`t.SHAPE.len` / `t.SHAPE.area` are the length / area Esri stores with every shape, so no Esri function runs per row. Values kept from the SQL cost nothing when drawing, filtering or labelling - unlike a virtual field with an aggregate, which QGIS computes again on every redraw. The layer is named *TABLE query* and the SQL is saved in the project (`stquery=`, base64). Python console: `iface.activeLayer().reload()` runs the SQL again. The feature count is done by Oracle: `COUNT(*)` with the SQL's WHERE for a one-table SQL without HAVING (e.g. totals per name), otherwise with the SQL as a sub-query - no rows are sent, so it stays quick on millions of features.

The options below are fixed for each layer when it is added:

| Option | Default | |
|---|---|---|
| Force 2D | **Ticked** | Smaller geometries; the decoder needs no Z verification |
| Polygons as | Polygons | Lines (boundaries) or points (centroid inside); polygon tables only, ignored for others |

**General settings** - saved in your QGIS profile and applied **at once to every ST Geometry layer in the project** (they are redrawn):

| Option | Fastest / default | Reason |
|---|---|---|
| Parallel sessions | **4** | Large reads split into view strips (index plan) or OBJECTID ranges (scan). |
| Plain scan above | **10 %** of the table (at least 50,000 rows) | Measured break-even: the ST index costs ~70 µs per row in view, a full envelope scan ~7 µs per table row. |

Simplification is QGIS's own layer setting (Layer Properties → Rendering → *Simplify on provider side*, section 15).

Two buttons: *Restore defaults* resets parallel sessions and plain scan to their defaults (the fastest values) and removes settings of older versions; *Run tests* checks the table selected in the Layers tab (section 23).

**Change source** - moves the project's layers of one connection to another, e.g. from the dev database to the production one. *Source DB*: the connections the project's layers use, with their number of layers. *Source scheme*: the schemes of those layers (with their number) - only the layers of the chosen scheme are listed, each with a tick box, **all ticked**; untick the ones to leave where they are (*Select / Clear all*). *Target DB*: any connection. *Target scheme*: read from the target DB (schemes with ST_GEOMETRY / PostGIS tables), the same name as the source scheme by default (in the target's case); choosing another one renames every target table at once - the typed ones too - and inside query layers' SQL (never inside quoted text). The table has six columns: **Layer, Source table, Source filter, Target table, Target filter, Result**. Target table and Target filter are filled **at once** (a preview: catalog reads only, nothing run) and follow every choice - target DB and scheme, Oracle <-> PostgreSQL translation of filters and query layers, ticked domain fields. Only these two columns can be changed: double-click to type another table (e.g. one with a suffix, `public.buildings_poly`) or filter; a query layer's SQL is fixed in **Edit...** (or double-click its target table). Emptying a typed table goes back to the found name. **Check** tests every layer on the new connection without changing anything: the table with its geometry and key columns exists, the layer's columns exist (missing ones → WARNING, the layer is still moved), its filter and a query layer's SQL are valid there (parsed only, no rows read). **Change** moves the layers that passed; each keeps its id, name, style, labels, filter, query, joins, forms and place in the Layers panel, and what was measured on the old database (extent, row count, verified decoder) is measured again on the new one. **Undo** puts them back. Save the project to keep the change. **Edit...** (or a double-click on a layer of the results) changes by hand what a layer gets on the new connection - its table (`OWNER.TABLE`), a query layer's SQL and the filter, prefilled with what Check found; the next **Check** tests those values (a second Check is the validation), and *Change* stays off until then. *Reset* in that window goes back to what Check finds.

**Between PostgreSQL (PostGIS) and ST Geometry.** *Source DB* also lists the project's PostgreSQL layers (by saved connection or service); *Target DB* also lists QGIS's saved PostgreSQL connections and the services of `pg_service.conf` (`PGSERVICEFILE`, `%APPDATA%\postgresql\.pg_service.conf`, `~/.pg_service.conf`, `PGSYSCONFDIR`). Scheme and table names take the target's case (`a.buildings` <-> `B.BUILDINGS`; the target scheme follows the target DB). The geometry column and key come from the target: Esri's ST_GEOMETRY column and registered row id in Oracle, `geometry_columns` and the primary key in PostgreSQL. Filters and query layers are translated (`src/sqlconv.py`): `t.SHAPE.len` <-> `ST_Length(t.geom)` (also `.area`, `.minx`...), `sde.st_intersects(a, b) = 1` <-> `ST_Intersects(a, b)`, `sde.st_*` <-> `st_*`, `NVL` -> `COALESCE`, `MINUS` <-> `EXCEPT`, `LIMIT n` -> `FETCH FIRST n ROWS ONLY`, quoted names' case; text in quotes is never changed. Oracle-only (ROWNUM, DECODE, CONNECT BY, `(+)`, DUAL) or PostgreSQL-only (`::` casts, ILIKE, ST_DWithin) SQL fails Check with the reason. A plugin query layer becomes a PostgreSQL SQL layer returning the same features and columns: the table's rows joined to the SQL (by key, or by the GROUP BY columns with the same WHERE), keyed by the table's primary key; a PostgreSQL SQL layer becomes a plugin query layer (its key column -> the Esri row id). Check runs every new source on the target (no rows read). Style and labels are kept even when the old database cannot be reached; field aliases and form widgets are kept when only the case of a field name changes. Feature ids differ between the two databases (saved selections by id do not carry over). Moved layers get the fixed options of the Add dialog (versioned view, domain / subtype descriptions); choosing the same connection as source and target DB adds them to layers that lack them. QGIS DB Manager's `_uid_` wrapper is removed, `AS` before table aliases dropped, tables without scheme get the target scheme, and the PostgreSQL key column (`gid`, `id`, ...) becomes Esri's row id.

**Domain values (2.1)** - between the owners and the results: when the new database keeps a domain's *description* in a field where this one keeps the *code* (or the reverse), tick those fields and Check / Change rewrite the values written in the project. See **§26**.

**Scheme** - the geodatabase scheme read directly from the XML in `SDE.GDB_ITEMS` (ArcSDE XML storage too), in ArcGIS terms: **Feature Classes**, **Tables** and **Domains** (Coded Value / Range). Click a feature class or table to see its **Subtype Field**, **Default Subtype** and a grid with its **fields as rows and subtypes as columns** (`code - description`); each cell is the **domain** of that field in that subtype (the field's default domain where the subtype sets none). Click a domain - in the grid or in the list - to see **Domain Type, Description, Field Type, Split / Merge Policy** and its **Code / Description** list (or **Minimum / Maximum Value** of a range domain). Items are read when opened, and read again each time a project is opened (or with *Refresh*). Only the **tables *List tables* shows** are listed (the `schemas` of the connection in `connections.json`), and only the **domains they use** (from `SDE.GDB_ITEMRELATIONSHIPS`; every domain if that is not readable).

**Fixed (not in the dialog):**

| | Always | |
|---|---|---|
| Driver | Auto: python-oracledb, fallback Qt OCI | Bulk fetch with inline LOBs |
| Geometry decoding | Local decoder where verified | Unverifiable shapes still go to Esri |
| Versioned view | `<TABLE>_EVW` when it exists; layer name ends with **EVW** | Hybrid read keeps it fast |
| Geometry type | Auto-detected | |
| Domain / subtype descriptions | On, read again each time the project is opened | Table shows descriptions, queries use codes |
| Exact data extent | On, recomputed in the background each time the project is opened | Needed for the index/scan choice; data is live |
| `<FIELD>_DESC` fields | Not added | Descriptions are shown instead of codes |
| Timing log | Off | |
| Connection pool | up to 64 sessions | Room for several layers drawing in parallel |

> **Note for the DBA:** drawing one large layer can use up to 4 sessions by default. If that's too many for a shared database, lower *Parallel sessions* (1 = a single session).


---

## 21. Tuning on your own database

The ideal settings depend on your Oracle server: CPU, load, network and index behaviour. *Fastest settings* applies values measured on typical servers; if a shared database needs fewer sessions, lower *Parallel sessions*. (The *Tune*, *Diagnostics* and *Benchmark* buttons were removed in 1.7 to keep the dialog simple.)

**Why the strategy changed in 1.3.** Earlier versions split parallel index reads with `MOD(OBJECTID, N)`, which repeated the full ST index search in every session. The fast overview also used two queries, which ran the spatial filter twice. Both multiplied work on the database server. In 1.3:
- parallel index reads are split into **view strips**, so the index work is divided between sessions;
- the overview is a **single query**.


---

## 22. Domain and subtype descriptions

Add-layer dialog → **Domain / subtype descriptions** (ticked by default). The plugin reads the geodatabase's standard Esri XML **once when the layer loads** from `SDE.GDB_ITEMS`:
- the **feature class item**: each field's default domain, the subtype field, and per subtype the domain of each field;
- the **coded-value domain items**: code → description.

### A: description fields (raw values kept)
*(Since 1.7 not offered in the dialog: the table shows descriptions instead of codes - see B. A layer source with `stdesc='1'` still gets these fields.)* Every field that has a domain gets a text field **`<FIELD>_DESC`**, and the subtype field gets **`<SUBTYPE>_DESC`** with the subtype names. For each feature:

```
(feature's subtype code, field)  →  domain  →  code  →  description
```

So the **same code can mean different things in different subtypes**, and each feature gets the description of *its own* subtype's domain. If a subtype defines no domain for a field, the field's default domain applies, as in ArcGIS. NULL codes give NULL descriptions.

The description fields behave like any other field: attribute table, identify, labels, styles (e.g. categorized by `LANDUSE_DESC`), filters and unique values. They're computed on your PC with a dictionary lookup per value; when only a description field is requested, the plugin fetches the raw and subtype columns it needs automatically.

### B: Value Map widgets (descriptions instead of codes)
Applied automatically to **every** ST Geometry layer with descriptions that enters a project: added from the dialog, the Browser, a script, or a reloaded project. Widgets you've changed yourself are kept.

Raw fields whose domain is **the same for every subtype**, and the subtype field itself, also get a QGIS **Value Map** widget, so the attribute table and forms show descriptions instead of codes. Fields whose domain **differs between subtypes** don't get one: QGIS gives a field only one value list, so a value map there would be wrong for some features. Their `_DESC` field is exact.

**What you see:** the attribute table and forms show the description instead of the code (Value Map); *Filter… / Query Builder* lists values as `code - description` and inserts the code (`TYPE = 11`); the expression builder shows `description [code]`. Where a code means different things per subtype, all meanings are shown (`Res-1 / Com-1`). The **Scheme** tab shows which domain each subtype uses.

The raw values are never changed. (Databases that store the *description* itself in the field: see §26 - such fields get no value map.) If `SDE.GDB_ITEMS` isn't readable for your user, the layer loads without descriptions and the log says why.

Geodatabases created with ArcSDE XML storage (`XML_COLUMN_STORAGE = SDE_XML`) keep only a document ID in `GDB_ITEMS.DEFINITION`; the plugin then reads the document from `SDE.SDE_XML_DOC<n>` (plain or compressed). Your user also needs SELECT on that table (and ideally on `SDE.SDE_XML_COLUMNS`).

*Run tests* also prints a **Domains code** line: short codes only, with no table, field or domain names, so it can be typed by hand from a closed network (legend in `src/xmldiag.py`).


---

## 23. Run tests (self-check on your database)

General settings tab → **Run tests** checks the table selected in the Layers tab end to end and prints one line per check: **OK**, **INFO** (works, with a note), **WARNING** (works, but slower or incomplete) or **PROBLEM** (with the reason and what to do).

| Check | What it verifies |
|---|---|
| Plugin | The installed version is the one QGIS is using. An older copy still loaded after an update → *restart QGIS*. Two copies installed → uninstall both, install once. |
| Driver, numpy | python-oracledb (fast, parallel) and numpy (batch decoding) available |
| Connection | Connects. Typical Oracle errors are explained: wrong password, unknown service, network, locked account… |
| Table | The table opens as a layer (key column, fields) |
| Geometry decoding | The local decoder is active, or why Esri converts on the server |
| Esri ST functions | `sde.st_envintersects` works (Esri's extproc library is set up) |
| Reading | Features read in a test area = Oracle's count, and every shape is where Esri's envelope says |
| Parallel sessions | N sessions return exactly the same features as one session |
| Versioned view | The fast hybrid read is active **and** returns exactly the same features as `<TABLE>_EVW`; otherwise why it reads `_EVW` directly |
| Domains | `SDE.GDB_ITEMS` readable (if not: *GRANT SELECT ON SDE.GDB_ITEMS* for your user), feature class found and how, number of description fields, value maps and subtypes |
| Rendering | A real QGIS render of the test area finishes without errors |

The test area is a small square around the table's first feature, so the checks stay quick on large tables. The check is read-only. The full report is also written to *Log Messages → ST_Geometry*.

**If a layer has no descriptions:** run the tests on that table. The *Domains* line names the cause. For a console check of an existing layer there's also `tools/st_domains_check.py`.


---

## 24. Edge cases

| Situation | What happens | What to do |
|---|---|---|
| **NULL or empty shape** | The row is in the attribute table but is not drawn. | Nothing. Filter with `SHAPE IS NOT NULL` in a query layer if you don't want those rows. |
| **Shape the local decoder can't verify** (new entity type, unusual Z layout, edit-table row written differently) | Esri converts it on the server (`sde.st_asbinary`). It is never guessed. | Nothing. The log shows `fallback=<n>` and `decoder=server`. |
| **Edited row with another SRID** in a versioned table | Converted with `sde.st_transform`. If that fails, it is not drawn. | Run tests; check the **Sea code** line (§10). |
| **Feature drawn in the wrong place** | Shapes are checked against Esri's stored envelope on every path, so this means a CRS problem, not decoding. | Check the layer CRS and the project CRS. Select the feature, then Run tests → Sea code. |
| **Table registered as versioned but delta tables not visible to your user** | `_EVW` is read directly. The result is correct but slower. | Ask for SELECT on `A<n>` / `D<n>`, or accept the speed. |
| **`SDE.GDB_ITEMS` not readable** | The layer loads without descriptions; the log says why. | `GRANT SELECT ON SDE.GDB_ITEMS` (and `SDE.SDE_XML_DOC<n>` for XML storage). |
| **Same code with different meanings per subtype** | No Value Map on that field (it would be wrong for some features). | Use the *Scheme* tab, or a layer with `stdesc='1'` for `<FIELD>_DESC` fields. |
| **GROUP BY with columns that are not grouped** (ORA-00979 in Oracle) | Plain table columns are read per feature, and the SQL Oracle runs leaves them out. | Nothing. Computed columns that are not grouped must still be aggregated (`MAX(...)`). |
| **Query SQL returns duplicate keys** | Fast mode keeps one SQL row per key, so the feature gets one of them and the others are dropped. In computed-shape mode the feature id falls back to the row number. | Make the SQL return one row per key (GROUP BY or DISTINCT). |
| **Query layer filter uses an SQL column with Oracle functions** | That part is QGIS expression syntax (it runs on your PC). `NVL(L,0) > 1` fails; `coalesce("L",0) > 1` works. | Use QGIS functions in parts that use the SQL's columns. |
| **Rule uses `@map_scale` on a query layer** | Tested once per SQL row at each scale (fast). | Nothing. In the layer filter use plain SQL; `@map_scale` is not allowed there. |
| **More than 5,000 keys / names pass a filter** | Rows are read and dropped on your PC before decoding; the count is done by reading. | Narrow the SQL, or accept slower first draws at small scales. |
| **Saved project opened on a PC without the connection** | The layer can't connect; the ST_Geometry log says why. | Create the connection with the **same name**, or use *Change source*. |
| **Credentials not saved** | Asked once per QGIS session for each connection. | Expected. Save them in a QGIS auth config if you prefer. |
| **Change source to the same connection** (source DB = target DB) | Adds the fixed options (versioned view, descriptions) to layers that lack them (moved by 1.8, or older). Nothing else changes. | Use it as a repair. |
| **Scheme differs only in case** (`gis` ↔ `GIS`) | Follows the target's case automatically, also inside query SQL. | Check the *Target scheme* before *Check*. |
| **PostgreSQL SQL layer from QGIS DB Manager** | The `_uid_` wrapper is removed and the key column (`gid`, `id`, …) becomes Esri's row id. | If the key isn't one of those names, fix it with *Edit...*. |
| **SQL with `ROWNUM`, `DECODE`, `CONNECT BY`, `(+)`, `DUAL`** (to PostgreSQL) or **`::`, `ILIKE`, `ST_DWithin`** (to Oracle) | Check fails with the reason. | *Edit...* → rewrite the SQL in the target's syntax → *Check*. |
| **Geometry column named differently** in the two databases (`geom` ↔ `SHAPE`) | Renamed inside the translated SQL. | Check the translated SQL in *Edit...* if the SQL uses more than one table's shape. |
| **Old database not reachable** during *Change source* | Style, labels, aliases and widgets are still kept. Columns of the old layer can't be compared. | Check the moved layers' styles once. |
| **Field names change case** (Oracle `NAME` ↔ PostgreSQL `name`) | Aliases and form widgets are moved. Expressions in styles and labels that quote the old case (`"NAME"`) may need updating. | Look at styles and labels after a move. |
| **Domain values: the same code means different things per subtype** | Each comparison is written per subtype with the subtype field; a categorized style becomes rule-based. | Make sure the subtype field is a column of the layer (query layers) and tick it if it holds names on the target. |
| **Domain values: a description used in a filter does not exist** (typo, other spelling) | *Descriptions -> codes* leaves it and reports `no code has this value`. | Fix the value by hand. |
| **Domain values: `"F" > 10`, `LIKE`, `CASE "F" WHEN`** | Not changed, reported as WARNING by Check. | Rewrite by hand after *Change* (e.g. `"F" IN (...)`). |
| **A Check result edited and then From / To changed** | The edits are cleared (they named tables of the old target). | Edit again after choosing the new target. |

---

## 25. Things to check in your project

**Once per PC / profile**
- [ ] The plugin version in *Plugins → Installed* is the one you installed, with no "older copy still active" message. Otherwise restart QGIS.
- [ ] The connection names match the ones the project uses (QGIS Oracle connection, or `st_geometry_connections.json` in the profile folder).
- [ ] *Run tests* on one large table of each database: all lines are **OK** or **INFO**. Read every **WARNING** and **PROBLEM** line (§23).

**Per database (ask the DBA if a test fails)**
- [ ] Esri's `extproc` is working: the *Esri ST functions* test is OK.
- [ ] SELECT on `SDE.GDB_ITEMS` for domains, on `SDE.TABLE_REGISTRY` and `SDE.LAYERS` for keys and extents, and on `A<n>` / `D<n>` for the fast versioned read.
- [ ] Table statistics are up to date (the row estimate used to choose between index and scan comes from them).
- [ ] An index on columns that query layers group or join by (e.g. `NAME`) when the 5,000-value IN list is used.
- [ ] The DBA accepts up to *Parallel sessions* (default 4) sessions per drawing layer.

**Per layer**
- [ ] The layer name ends with **EVW** for versioned tables (otherwise it's reading the base table, which misses uncompressed edits).
- [ ] Domain fields show descriptions in the attribute table.
- [ ] The CRS is right, and the layer sits where ArcGIS shows it.
- [ ] Large layers have scale-dependent visibility, or *Simplify on provider side* ticked with a sensible *maximum scale* (§15).
- [ ] Styles that depend on exact geometry (`$area`, geometry generators) are not used at scales where the fast overview is active (§7).
- [ ] Query layers: the feature count is what you expect, and SQL columns have values. Remember to refresh them after the data changes (§11).

**After Change source**
- [ ] Every row was OK or WARNING. Read each WARNING (missing columns).
- [ ] Open the attribute table of a few moved layers; style, labels, filters and forms look as before.
- [ ] Layers moved by version 1.8 (or older) have the fixed options. If not, run *Change source* with the same source and target DB as a repair.
- [ ] Expressions that quote field names in another case (Oracle ↔ PostgreSQL) still work.
- [ ] Domain values (codes ↔ descriptions): read every WARNING of Check (comparisons it could not change), then look at the filters and rule-based styles of a few layers; the counts in the attribute table / rules should match the old database.
- [ ] **Save the project** (*Undo* is only kept until QGIS closes).


---

## 26. Domain values: codes ↔ descriptions between databases

### When you need it
Some databases keep a domain's **description** in the field instead of its **code**: `BUILDINGS_TYPE = 'Agriculture building'` where the geodatabase you work on keeps `100`. A project made on one cannot simply be moved to the other: every value written in it (filters, rules, labels, styles) names codes where the other database has descriptions. *Domain values* in the **Change source** tab rewrites those values while the layers move.

The codes and descriptions come from the geodatabase XML (`SDE.GDB_ITEMS`, the same as the *Scheme* tab shows): the layer's own geodatabase for ST Geometry layers, the target's for PostgreSQL layers moving to ST Geometry. Moving between two PostgreSQL databases there is no geodatabase to read, so nothing is listed.

### Step by step
1. *Change source* tab: choose the source and target DB and scheme, as usual.
2. **Domain values** row (above the layer table):
   - **Direction:** *Codes -> descriptions* (the new database keeps descriptions) or *Descriptions -> codes* (back).
   - **Fields:** the drop-down list of tick boxes holds every field with a domain, and the subtype field (marked *(subtype)*), of the From layers, with the number of layers that have it. It shows *n of m ticked*; *Select / Clear all* ticks all fields, or unticks all when all are ticked. Tick the fields whose values the new database keeps the other way - the *Target filter* (and query SQL) changes at once. Tick the subtype field too if it holds subtype **names** there.
   - Fields of loaded ST Geometry layers are listed at once. PostgreSQL layers' fields are listed after the first *Check* (the target's XML is read then): Check, tick, Check again.
3. **Check** - nothing changes yet. Each layer's result shows `domains: N value(s) changed`; anything that could not be changed is listed after `check:` and the layer is a **WARNING** (it can still be moved). The new filter and query SQL are run on the target like any other Check.
4. **Apply** - the layers move and their values are rewritten. **Undo** puts back the sources **and** the previous styles.
5. Save the project. Then look at a few layers (§25).

Same connection in From and To with ticked fields rewrites the values only - for a project already moved to the other database without them.

### What is rewritten

| Where | How |
|---|---|
| Layer filter | In the target's SQL (Oracle or PostgreSQL), checked on the target |
| Query layer SQL (plugin query layer or PostgreSQL SQL layer) | Every table column of a ticked field, also columns the layer does not show (`WHERE t.ZONE IN (...)`) |
| Rule-based styles and rule-based labels | Each rule's filter |
| Label expression, data-defined properties (colour, size, visibility...) | The expression |
| Virtual fields, default values, constraints, conditional styles, display expression | The expression |
| Categorized style on a ticked field | Category values become descriptions (or codes). If a category's code means different things per subtype, the style becomes **rule-based** with one exact rule per category, keeping each symbol and label. |
| Value Map widgets | Removed from fields that now hold descriptions; the plugin adds none there (the layer source lists them: `stdescvals=`). Back to codes, the plugin's value maps return. |

Only comparisons with plain values are changed: `=`, `<>`, `!=`, `IN (...)`, `NOT IN (...)`, in either order (`10 = "F"`), anywhere in an expression (inside `CASE WHEN`, with `AND` / `OR` / `NOT`).

### Examples
Domains of the examples: `BUILDINGS_TYPE` (subtype field) 100 = Agriculture building, 200 = Resident building. `MATERIALS` 10 = Wood for agriculture buildings, Stone for resident buildings; default domain (other subtypes): 10 = Wood. `ZONE` has one domain for all subtypes: A = Zone A.

| Before (codes) | After (*Codes -> descriptions*) |
|---|---|
| `"ZONE" = 'A'` | `"ZONE" = 'Zone A'` (same meaning everywhere: one plain comparison) |
| `"BUILDINGS_TYPE" = 100` | `"BUILDINGS_TYPE" = 'Agriculture building'` (subtype field ticked) |
| `"MATERIALS" = 10` | `(("BUILDINGS_TYPE" = 'Resident building' AND "MATERIALS" = 'Stone') OR (("BUILDINGS_TYPE" IS NULL OR "BUILDINGS_TYPE" NOT IN ('Resident building')) AND "MATERIALS" = 'Wood'))` |
| `"MATERIALS" <> 10` | the same with `<>` in each part |
| `"MATERIALS" IN (10, 20)` | per subtype: `"MATERIALS" IN ('Stone', 'Brick')` ... |
| `"MATERIALS" = 99` (no description) | unchanged: the code stays |
| `"MATERIALS" > 10` | unchanged, reported |

Back (*Descriptions -> codes*), `"MATERIALS" = 'Stone'` becomes the code of *Stone* in each subtype, e.g. `(("BUILDINGS_TYPE" = 100 AND "MATERIALS" = 30) OR ("BUILDINGS_TYPE" = 200 AND "MATERIALS" = 10))`; a description with several codes becomes `IN (...)`.

### How the subtype case is made exact
- One part per group of subtypes in which the value means the same; the **last part** covers rows of any other subtype or with no subtype, where ArcGIS uses the field's **default domain**. Subtypes whose meaning equals the default's are merged into that last part, so the result stays short.
- The subtype field is written in its form on the **new** database: names when it is ticked (*Codes -> descriptions*), codes otherwise.
- **NULLs** give the same result as before: a row with NULL `MATERIALS` is not matched by `= 10` nor by `<> 10`, exactly as before. Under an outer `NOT`, each part also gets `"BUILDINGS_TYPE" IS NOT NULL`, so rows without a subtype are never miscounted.
- *Descriptions -> codes*, `<>` / `NOT IN`: in a subtype where the description has no code, every row with a value is kept (`... AND "MATERIALS" IS NOT NULL`); with `=` / `IN` that subtype simply drops out.
- **Codes without a description** (no domain in that subtype, or not in it) stay the code: a number in QGIS expressions (`9`), text in SQL (`'9'` - the column holds text on a description database, and Oracle / PostgreSQL refuse comparing text with a number).
- Field names keep their case and quoting (`t."materials"` gives `t."buildings_type"`).

### Not changed - reported by Check, fix by hand after Change
- `>`, `<`, `>=`, `<=`, `BETWEEN`, `LIKE` / `ILIKE` on a ticked field: descriptions are not in code order (nor codes in description order). Use `IN (...)` instead.
- `CASE "F" WHEN 10 THEN ...` (the short CASE): write `CASE WHEN "F" = 10 THEN ...`.
- A ticked field compared with another field, a variable or a function result (`"F" = "G"`, `"F" = @x`).
- *Descriptions -> codes*: a description that is not in the domain (typo, other spelling) - `no code has this value`.
- A comparison whose meaning depends on the subtype, in a layer without the subtype column (a query layer that does not select it).
- Graduated styles on a ticked field.

**Left as they are without a report** - look at them yourself: a ticked field used in a calculation (`"F" + 1 = 11`); map tips, actions and diagrams; print layouts, atlas filters and anything else outside the layer. (A ticked field only shown - a label `"F"` or `'Type: ' || "F"` - needs no change: it simply shows the description.)

### Good to know
- **Nothing ticked: nothing happens.** Check then reads no domain XML for ST Geometry layers, and a plain move is exactly as before - also where `SDE.GDB_ITEMS` is not readable. With ticked fields that cannot be read there, the layer is a WARNING with the reason (`domains not read: ...`).
- **Safe to run twice**: values already in the new form are left as they are and not counted.
- **Exact spelling**: the database must store the descriptions exactly as in the geodatabase XML (spaces, case, accents). Compare a few values with the *Scheme* tab.
- **Edit...**: a filter or SQL you typed in *Edit...* is final and not rewritten again; the layer's style still is.
- **Order of the work**: owners and SQL translation (Oracle <-> PostgreSQL) come first, the domain values are rewritten in the translated SQL.
- **Undo** keeps the previous style until QGIS closes; after saving the project, keep a copy of the old project file if you may need to go back.
- Rule-based styles made from a categorized one keep the categories' symbols and labels; their filters are longer, but QGIS evaluates them per feature as before.

---

## 27. Fast attribute table (large layers)

QGIS's own attribute table reads **every** feature before it shows the first row, on the thread that draws the QGIS window, so QGIS freezes until the read ends; on a layer with millions of features this can take minutes. QGIS has no option to show only the first rows. The **fast attribute table** opens at once, reads more only when you ask, and never freezes QGIS. It is read only, like the rest of the plugin, and works for **any vector layer** (ST Geometry, PostgreSQL, files).

**Open it:** right-click a layer → **Open Attribute Table (Fast)**, the toolbar button, *Database → ST Geometry Provider → Open Attribute Table (Fast)*, or **Ctrl+Alt+F6** (active layer). It opens as a window; *Dock / undock* puts it in the QGIS window and back.

### How it reads

| Step | What happens |
|---|---|
| Opening | Only the **ids** of the first page (*Page*, default 1,000) are read, in the background. On an ST Geometry table that is `SELECT t."OBJECTID" FROM ...`: no shape, no other column. |
| Values | Read only for the rows on the screen, 200 at a time, by id (`OBJECTID IN (...)`), in the background. Up to 60,000 rows of values are kept; scrolling back reads them again if needed. |
| **Load next** / scrolling to the end | One more page. |
| **Load all** | Every id, in the background, with a progress bar. **Stop** keeps what was read; *Load next* / *Load all* continue from there. |
| Sorting (click a column header) | That column is read for every feature that passes the table's filter, in the background, then sorted (text without case, NULLs last). Click again for descending; *Clear Sort* in the header's menu goes back to paging. |

The title shows **Features Total, Filtered, Selected** like QGIS. *Filtered* ends with `+` while not every id has been read yet. Bottom right: rows loaded, the progress bar, *Page*, *Load next*, *Load all*, *Stop*.

Measured on 500,000 features (headless test, memory layer): opens in 0.05 s, *Load all* 1.8 s with no pause of the QGIS window longer than 30 ms, sorting all rows by a text column 1.3 s.

### Toolbar (QGIS's, without the edit tools)

| Button | Shortcut | |
|---|---|---|
| Reload the table | F5 | Reads again with the same filter and sort. |
| Copy selected rows to clipboard | Ctrl+C | QGIS's own copy of the selected features (*Settings → Options → Data Sources → Copy features as*), so *Paste* works as usual. |
| Select features using an expression | Ctrl+E | QGIS's dialog. |
| Select all | Ctrl+A | The features that pass the table's filter (every id is read first, in the background). |
| Invert selection | Ctrl+R | Within the table's filter. |
| Deselect all | Ctrl+Shift+A | |
| Select features using a form | Ctrl+F | QGIS's dialog. |
| Move selection to top | Ctrl+T | Follows the selection while on. |
| Pan / Zoom map to the selected rows | Ctrl+P / Ctrl+J | The features flash. |
| Organize columns | | QGIS's dialog: order, show / hide. Saved in the layer's attribute table settings, as in QGIS. |
| Conditional formatting | | QGIS's panel, at the right of the table. Row and field rules, colours, fonts, icons. |
| Actions | | The layer's actions with *Layer* scope. |
| Help, Dock / undock | | |

### Filter (bottom left, like QGIS)
- **Show All Features**
- **Show Selected Features**: follows the selection made on the map.
- **Show Features Visible on Map**: follows the map as you pan and zoom.
- **Field Filter → field**: type a value. Text fields: contains it (any case); number fields: equal to it; fields with descriptions (domains, value maps): the description is matched too (`tw` finds the code of *Two*).
- **Advanced Filter (Expression)...**: QGIS's expression builder. The expression can also be typed in the box (Enter applies it). On ST Geometry layers the simple parts go to Oracle (§7).
- **Stored Filter Expressions**: the layer's stored expressions; the star next to the box saves the current one.

**Right-click a row:** Copy Cell Content, Copy Selected Rows (text of the shown columns), Zoom to / Pan to / Flash Feature, Open Form (also by double-click), Actions on Feature. **Right-click a column header:** Sort Ascending / Descending, Clear Sort, Field Filter on This Column, Hide Column, Organize Columns..., Autosize, Autosize All Columns.

The table follows the layer: its selection (both ways), its layer filter, value maps (domain descriptions, §22), virtual fields and joins.

### Differences from QGIS's attribute table
- **No editing tools**: toggle editing, save, add / delete feature, field calculator, new / delete field, paste. The plugin is read only.
- **No form view** (QGIS's table / form switch at the bottom right): double-click a row to open its form.
- **Clicking rows**: a plain click selects that row only (as in QGIS). With Ctrl or Shift, selected features that are not in the table yet (not loaded) stay selected.
- **Conditional formatting rules that use the geometry** (`$area`, ...) do not apply: values are read without geometry.
- **Memory:** the table keeps one id per row (about 40 bytes a row: 40 MB for a million rows) and at most 60,000 rows of values.
