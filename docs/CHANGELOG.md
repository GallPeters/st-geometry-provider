# Changelog

## 2.4

- **Fast attribute table** for layers with millions of features (right-click a layer → *Open Attribute Table (Fast)*, the toolbar, the plugin menu or Ctrl+Alt+F6; any vector layer). QGIS's own table reads every feature before it shows one and freezes QGIS meanwhile; this one opens at once with the first page (default 1,000 rows) and reads more only on request: **Load next**, scrolling to the end, or **Load all** in the background with a progress bar and **Stop**. Only ids are kept per row; values are read for the rows on screen, 200 at a time by id. On ST Geometry the id read is `SELECT t."OBJECTID"` only. Measured on 500,000 features: opens in 0.05 s, *Load all* 1.8 s with no pause of QGIS over 30 ms.
  - QGIS's toolbar without the edit tools: reload, copy selected rows, select by expression / all / invert / deselect / by form, move selection to top, pan / zoom to selected, organize columns, conditional formatting, actions, dock / undock, help.
  - QGIS's filters: all, selected, visible on map (follows the map), field filter (matches domain descriptions too), advanced filter (expression), stored filter expressions.
  - Sorting by any column (read for every filtered feature in the background, NULLs last); selection kept in step with the map both ways; value maps, virtual fields, joins, the layer's column settings; row and header menus (zoom / pan / flash, open form, actions, hide / autosize column).
  - Details in HOW_IT_WORKS §27.

## 2.3

- **Change source tab, redesigned for moving a scheme at a time.** *From / To* are now **Source DB / Target DB**, and *owner* is **scheme** everywhere in the plugin.
  - **Source scheme / Target scheme** drop-downs (one each): the source scheme lists only its layers; the target schemes are read from the target DB, the same name is chosen by default (in the target's case). Another target scheme renames every target table at once - the typed ones too - and inside query SQL.
  - The layer table has six columns: **Layer, Source table, Source filter, Target table, Target filter, Result**. Target table and filter are shown **at once** (a preview: catalog reads only, nothing run on the target) and follow every choice: target DB and scheme, Oracle <-> PostgreSQL translation of filters and query layers, ticked domain fields.
  - Only **Target table** and **Target filter** can be changed - double-click and type (e.g. a table with a suffix); a query layer's SQL in *Edit...*. A typed table no longer stops the domain values of its filter from being translated (each part typed is final on its own).
  - **Result** shows Check's whole message (no longer cut at 150 characters); double-click it for a window.
  - *Change* is now **Apply**.
- Fix: a PostgreSQL SQL layer moved to Oracle got its source scheme in the SQL instead of the chosen one when only the case differed (`a` -> `A`).

## 2.2

- **python-oracledb comes with the plugin.** The release zip carries python-oracledb 3.3.0 with cryptography 45.0.7, cffi 1.17.1 and pycparser 2.22 (for its thin mode) in `st_geometry_provider/ext/`, unpacked from the wheels in `vendor/` - for a QGIS without them (QGIS 4.4 on Windows: Python 3.12, 64-bit), e.g. in a closed network where `pip` is not an option. Nothing is installed: the folder is added to the end of Python's path only when `import oracledb` fails and the bundle matches the running Python (`ext/PYTHON_TAG`); QGIS's own packages always win, and uninstalling the plugin removes it. Versions chosen to also work with an older `cffi` / `typing_extensions` already on the path. *Run tests* says "(bundled with the plugin)". With another Python the bundle is ignored and the Qt OCI driver is used, as before.
- **Change source: domain values in a filter that fails on the target.** A layer filter with codes failed the check on a target whose fields hold descriptions (e.g. PostgreSQL) and was then skipped by the domain step. Now it is translated and checked again; failures not about domain values stay FAILED.
- **Change source: the "n of m ticked" count of the domain fields follows every tick at once** (a click on the box or Space did not update it, nor clear the last Check, until Check was pressed).

## 2.1

- **Change source: domain codes <-> descriptions.** For databases that keep the domain **description** in a field instead of its code (`BUILDINGS_TYPE = 'Agriculture building'` instead of `100`): *Domain values* (between the owners and the results) - choose *Codes -> descriptions* or *Descriptions -> codes* and tick the fields in the drop-down list (every field with a domain and the subtype field of the layers; *Select / Clear all*). *Check* shows per layer how many values change and what cannot; *Change* rewrites the values in the layer filter, query layer SQL, rule filters (symbols and labels), label and data-defined expressions, virtual fields, conditional styles and categorized styles; *Undo* puts everything back.
  - **Per subtype**: where the same code means different things per subtype, a comparison is written per subtype (with the subtype field), plus the field's default domain for rows of other / no subtype - exact, NULLs included. `"MATERIALS" = 10` -> `(("BUILDINGS_TYPE" = 'Agriculture building' AND "MATERIALS" = 'Wood') OR ("BUILDINGS_TYPE" = 'Resident building' AND "MATERIALS" = 'Stone') OR (...default...))`; also `<>`, `IN`, `NOT IN`.
  - A code without a description (no domain in that subtype) stays the code - a number in QGIS expressions, `'10'` in SQL (the column holds text).
  - A categorized style whose codes mean different things per subtype becomes rule-based with exact rules; otherwise its categories get the descriptions.
  - Not changed and reported: `>`, `<`, `BETWEEN`, `LIKE` on a ticked field, `CASE "F" WHEN ...`, comparisons with another field or a variable. Left as is without a report: calculations on a ticked field, map tips, actions, layouts.
  - Value maps are removed from (and no longer added to) fields that hold descriptions.

## 2.0

- **Change source: fix the results by hand.** *Edit...* (or double-click a layer in the results) opens what the layer gets on the new connection, prefilled with what *Check* found or translated: the **table** (`OWNER.TABLE` - e.g. a table with another name there), a query layer's **SQL** (as the new database runs it - fix what the translation could not) and the **filter**. Edited layers show *EDITED - press Check*; *Change* stays off until *Check* runs again, and that Check tests your values (result marked *(edited)*). *Reset* in the edit window forgets the edits of that layer; edits are kept until another From or To is chosen. Works for every direction (ST Geometry / PostgreSQL).

## 1.9

- **Change source, PostgreSQL -> ST Geometry: domain / subtype descriptions and versioned views.** Moved layers now get the same fixed options as layers added from the dialog (read through `<TABLE>_EVW` when there is one, domain / subtype descriptions). **Repair of layers moved by 1.8:** choose the same connection in From and To, *Check*, *Change*, save the project.
- **PostgreSQL SQL layers move to ST Geometry**: QGIS DB Manager's wrapper (`SELECT row_number() over () AS _uid_,* FROM (...) AS _subq_1_`) is removed, `AS` before table aliases dropped (Oracle refuses it), tables without owner get the target owner, `ST_Length(geom)` without alias -> `sde.st_length(SHAPE)`, `true` / `false` -> 1 / 0, `now()` -> `SYSDATE`, `row_number() over ()` -> `over (ORDER BY NULL)`, the PostgreSQL key column (`gid`, `id`, ...) -> Esri's row id; the owner of a DB Manager layer is listed for renaming. The owner is never added inside functions (`EXTRACT(YEAR FROM d)`, `TRIM(... FROM x)`); a bare `ON true` / `WHERE false` becomes `1 = 1` / `1 = 0`.
- **Scheme tab**: rows a little higher - capitals and accents no longer cropped.

## 1.8

- **Query layer columns usable everywhere.** The SQL's own columns (e.g. `TOTAL_LEN`) are typed (`NUMBER`, `VARCHAR2`, `DATE`, `TIMESTAMP`) and work in the **layer Filter** (parts on SQL columns filter the SQL's rows in memory, parts on table columns go to Oracle, a part mixing both is tested per feature; the feature count stays an Oracle `COUNT(*)`), expressions, Identify, labels and **data-defined properties** (also when small features are merged by provider-side simplification).
- **GROUP BY with more table columns** (`SELECT t.NAME, t.TYPE, t.ROAD_NO, SUM(t.SHAPE.len) AS L ... GROUP BY t.NAME`): columns not in the GROUP BY are read with each feature and left out of the SQL sent to Oracle - no ORA-00979, Oracle still returns one row per name.
- **Fast renderer rules on SQL columns**: a rule such as `CASE WHEN @map_scale > 8000 THEN L > 0.8 ... END` is tested once per row of the SQL (per name) at the current scale; only the features of the names that pass are read (up to 5,000 names: an IN list sent to Oracle; more: the others are dropped before their shapes are decoded).
- **Change source between PostgreSQL and ST Geometry, both ways** (`a.buildings` <-> `B.BUILDINGS`): *To* also lists QGIS's saved PostgreSQL connections and `pg_service.conf` services, *From* the project's PostgreSQL layers. Owner / table case converted; geometry and key from the target's catalog; filters and query layers translated (Esri <-> PostGIS functions, `SHAPE.len` <-> `ST_Length`, `= 1` predicates <-> booleans; text in quotes never changed); Oracle- or PostgreSQL-only SQL reported by *Check*. A plugin query layer becomes a PostgreSQL SQL layer with the same features and columns, and back. Style and labels kept even when the old database cannot be reached; aliases and form widgets kept across the case of field names. ST -> ST unchanged.
- Fixes: a wrong saved filter on a query layer no longer breaks drawing (read without it, logged); owners written only inside SQL layers are listed for renaming; the Change source tab reads the saved PostgreSQL connections once (faster with many layers).

## 1.7

- **New dialog with three tabs** (connection on top):
  - **Layers** - list and add tables; the options fixed per layer are shown, not hidden: *Force 2D*, *Polygons as* (shown only when a selected table can hold polygons, from Esri's geometry type). *Add selected*.
  - **General settings** - applied at once to every ST Geometry layer in the project (redrawn): parallel sessions, plain scan above **% of the table** (was a row count). *Restore defaults* (the fastest values), *Run tests*.
  - **Scheme** - compact grids (small cell margins); the geodatabase in ArcGIS terms: Feature Classes, Tables and Domains, read from the XML in `SDE.GDB_ITEMS`. A feature class shows its Subtype Field, Default Subtype and fields (rows) × subtypes (columns) with the domain in each cell; a domain shows Domain Type, Description, Field Type, Split / Merge Policy and its Code / Description list (or Minimum / Maximum Value). Read again each time a project is opened.
- **No longer user choices** (fixed defaults; values saved by older versions are ignored, *Fastest settings* removes them): driver Auto (python-oracledb, fallback Qt OCI), local decoder, timing log off, geometry type auto, domain/subtype descriptions on, exact extent on, no `_DESC` fields.
- **Buildings in the sea - remaining cases fixed.** The protection against misplaced shapes (another SRID, shape not matching Esri's envelope) only worked with the local decoder on and the hybrid read. It now also applies when the local decoder is off for a table, and when the versioned view is read directly (delta tables not visible). *Run tests* EVW code adds `L=` (local decoder).
- **New tab *Change source*** (before Scheme): moves the ST Geometry layers of one connection to another (dev → prod; its layers are listed, all ticked - untick the ones to leave), with owner (schema) renaming, also inside query layers' SQL. *Check* first (nothing changes), *Change*, *Undo*; layers keep id, name, style, labels, filter and query.
- **`connections.json` in the zip** (was `connections.example.json`, to copy): fill it in directly. `st_geometry_connections.json` in the QGIS profile folder is used first and survives re-installs.
- **Simplification and arcs like any other provider.** The fast overview is now QGIS's own layer setting: Layer Properties → Rendering → *Simplify geometry* → **Simplify on provider side** (ticked once for every ST Geometry layer; threshold and maximum scale are QGIS's). The plugin's *Fast overview* and pixel-size settings are removed. Arcs are no longer read: shapes are drawn as Esri stores them, like ArcGIS (the *Arcs* option, *Draw arcs* and *Arc segments* are removed; older layers with arcs open with Esri's shape).
- **Simpler dialog**: short labels, no explanation texts (a short tooltip on every option, choice, button and tab instead), no *Close* button (use the window's ×). Buttons: *List tables* and *Add selected* (Layers), *Fastest settings* and *Run tests* (General settings), *Refresh* (Scheme). *Tune on current map view*, *More* → Diagnostics / Benchmark removed.
- **Query layer** (Layers tab), like a QGIS SQL query layer: exactly the columns and records your Oracle SQL returns - WHERE, GROUP BY, ORDER BY, functions, joins and Esri spatial tests (`sde.st_intersects`), and computed shapes (`sde.st_buffer`, ...). Right-click > **Edit query...** changes the SQL in place. The editor auto-completes tables, columns (after `t.`), Esri functions (after `sde.`) and shape parts (`SHAPE.len`). Fastest per-name total: `SELECT t.NAME, SUM(t.SHAPE.len) AS TOTAL_LEN FROM ... t WHERE ... GROUP BY t.NAME` - one row per name, joined to every road that passes the WHERE; the WHERE is sent with every read. The SQL runs once (load, reload, Edit query); drawing uses the plugin's fast reader. Stored in the layer source (`stquery=`). Feature count by Oracle (`COUNT(*)`, no rows sent) - quick on millions of features.
- **Versioned view always shows the current DEFAULT version.** Esri's `<TABLE>_EVW` view shows the version state fixed in the Oracle session; the plugin keeps sessions open (pool), so edits could be shown from another state than ArcGIS shows on DEFAULT (e.g. buildings in the sea). Every session is now set to the current DEFAULT state (`sde.version_util.set_current_version`) each time it is used. *Run tests* shows a **Version** line (OK, or a WARNING when the database does not allow it: then posted edits show after a QGIS restart); *Sea code* adds `V=` (version set) and per feature `g` (edits that belong to DEFAULT) and `x` (km east/west between the versioned and the table shape).
- **Run tests checks the features you select on the map** (e.g. buildings drawn in the sea): each one is drawn again exactly like the map draws it and by its id alone, and compared with Esri's place in the versioned view and in the table. Short **Sea code** line (legend in `src/selftest.py`, `_sea_probe`).
- **Scheme tab shows only the tables *List tables* shows** (`schemas` in `connections.json`) and only the domains those tables use.
- The window opens on the **connection used last time** (if it still exists; otherwise the first one).
- **Versioned view always used when it exists** - the layer name ends with **EVW**; tables without one are read directly.
- Layer name gets *(lines)* / *(points)* only when the polygons are really loaded that way.

## 1.6

- **Live schema and extent:** people keep editing the geodatabase, so
  - domains and subtypes are read from SDE again whenever a project is opened (also without restarting QGIS); the descriptions in the table and the query builder are the current ones;
  - the exact data extent stored in a layer is recomputed **in the background** each time the layer opens - the project opens as fast as before, and the extent is updated when the scan finishes. For a versioned view it includes the edited features.
- **New *Run tests* button** (Advanced settings). It checks the selected table end to end on your database and explains every problem in one sentence:
  - plugin version active (an older copy still loaded → "restart QGIS");
  - python-oracledb and numpy available;
  - connection (typical Oracle errors in plain words);
  - table opens;
  - local decoder status;
  - Esri ST functions (extproc) work;
  - reading a test area matches Oracle's count, and every shape sits where Esri's envelope says;
  - **parallel sessions** return the same features as one session;
  - **versioned view**: the fast hybrid read is active and identical to `_EVW`, or the reason it isn't;
  - **domains**: `SDE.GDB_ITEMS` readable (if not, the exact GRANT to ask for), feature class found and how, descriptions and value maps counted;
  - a real render.
- **Domains found more reliably:**
  - the feature class is looked up by `PHYSICALNAME`, `NAME = OWNER.TABLE` and `NAME = <database>.OWNER.TABLE`;
  - the XML column is read with `XMLSERIALIZE`, `getClobVal()` or directly (`XMLTYPE` or `CLOB`);
  - tolerant parsing: `<Field>` elements, domain names nested in `<Domain>`, coded values written inline;
  - domain items are matched case-insensitively.
- **Domains always logged:** every layer logs what was found ("domains - feature class found by …; N description field(s), M value map(s)") or why nothing was found.
- **Warning when an older version is still active:** after installing without restarting QGIS (or with a second copy installed), a message bar and the log say "restart QGIS".
- New `tools/st_domains_check.py` (console check script) and tests: `test_selftest.py` (19 checks, healthy setup plus typical failures); an alternative XML layout in `test_domains.py`.
- **Descriptions instead of codes (no extra fields by default):**
  - the attribute table and forms show the description instead of the code (Value Map) for the subtype field and **every** coded field; a code whose meaning differs per subtype shows all meanings (`Res-1 / Com-1`);
  - **Filter… / Query Builder** lists values as **`code - description`** (e.g. `11 - Buildings`) and a double click inserts **the code only** (`TYPE = 11`) - the plugin registers its own query builder for ST Geometry layers;
  - QGIS's expression builder shows `description [code]` and inserts the code (QGIS's own format);
  - the `<FIELD>_DESC` text fields are now optional (*Also add <FIELD>_DESC text fields*, off by default; `stdesc='1'` in the layer source).
- **Versioned view: buildings never drawn in the sea:**
  - edited shapes stored with **another SRID** than the layer (e.g. written by an SQL/ETL process) are converted with `sde.st_transform`; if that fails they are not drawn (and the log says so) instead of landing in another coordinate system;
  - **every** shape converted by Esri is now checked against Esri's stored envelope too (before: only locally decoded shapes); one that disagrees is not drawn, counted and logged;
  - *Run tests* checks where up to 300 **edited** features are drawn (the earlier check compared IDs in a small area only) and prints a short **EVW code** (`W=H N=52 S=… O=6:T P=0 X=0 G=1 B=1 R=999x6`, no private data).
- **Review fixes (versioned view, domains):**
  - *Edited features* in the hybrid read are converted by Esri in the same query: never the local decoder (edit tables can be written by other clients), no per-row round trips to the server, and their `POINTS` blob is no longer transferred.
  - The unedited part uses two separate `NOT IN` subqueries (`A<n>`, `D<n>`) instead of one `NOT IN (… UNION ALL …)`, so Oracle always runs hash anti-joins rather than a possible per-row filter on large tables.
  - The hybrid read matches on the registered row id column (what `D<n>.SDE_DELETES_ROW_ID` holds), even when the layer uses a different key column; previously deletes could be missed with a custom `key=`.
  - A server fallback for an unedited row reads the base table instead of `_EVW`.
  - Value maps are applied only to layers with the descriptions option on (previously a second layer of the same table without the option got them too); table names with mixed case are found.
  - No field-wide value map when a domain is set on some subtypes only and the field has no default domain (the `_DESC` field stays exact).
  - Feature class lookup by `<database>.OWNER.TABLE` escapes `_` in the `LIKE` pattern.
  - **ArcSDE XML storage (`SDE_XML`) supported** - the cause of "XML not parsable" on geodatabases created with `XML_COLUMN_STORAGE = SDE_XML`: there `SDE.GDB_ITEMS.DEFINITION` holds only a document ID. The document is now read from `SDE.SDE_XML_DOC<n>` (the table registered for that column in `SDE.SDE_XML_COLUMNS`; if that registry is not readable, every `SDE_XML_DOC` table is tried and a document is accepted only if it names its item) and unpacked (plain, zlib, deflate, gzip, or after a small header). Applies to the feature class and to every domain item.
  - Large documents (e.g. a feature class with many fields): the compressed stream may follow a small header, or be split into several pieces or rows; all are joined. A decompression is accepted only if it ends properly and gives XML (before, a raw-deflate attempt could "succeed" on such a document and return 3 bytes of garbage). If the format is still unknown, *Run tests* adds `R=rows:bytes:first 8 bytes in hex` to the Domains code.
  - **Feature class found in more geodatabase layouts** (all matching is case-insensitive): after `OWNER.TABLE` in `PHYSICALNAME`/`NAME` and `<database>.OWNER.TABLE`, the bare `TABLE` is tried, then a **broad search** of every item whose `NAME`, `PHYSICALNAME` or `PATH` contains the table name. An item is accepted when it is a feature class/table definition whose last name part is exactly the table name, and the choice is unambiguous (the owner decides between several; otherwise nothing is guessed).
  - Each lookup runs on its own: one that fails (e.g. no `PHYSICALNAME` column in an older geodatabase) no longer stops the others.
  - **Domain details in *Run tests* and the log:** items visible in `SDE.GDB_ITEMS`, every search with its row count, every candidate (`NAME`, `PHYSICALNAME`, `PATH`, item type, XML root element) and why it was rejected; once found, what the XML parser sees (element counts), the parsed fields/subtypes, and any domain or field that was not found.
  - **XML the strict parser refuses is repaired or re-read:**
    - a declaration naming another encoding (e.g. `UTF-16`) is ignored;
    - control characters, unescaped `&` and anything after the root element (e.g. NUL padding) are removed;
    - if still unreadable, attributes and namespace prefixes are ignored (undeclared prefixes are common in Esri XML; only element names and text are needed); then the text is read **tag by tag**, which needs no well-formed XML at all (bad entities, mismatched or unclosed tags, broken attributes);
    - text that was cut off while being read is **never** "recovered" (that would silently drop fields and subtypes): the item is read again as UTF-8 `BLOB`, as `DOCUMENT`/`CONTENT` `CLOB`, with `getClobVal()`, directly, and finally in 1000-character pieces (`DBMS_LOB.SUBSTR`, for drivers that cut long text), until one reading parses (feature class and domain items);
    - the details show the parser error with line, column and the text around it, each repair applied and each re-read attempt.
  - **Domains code** (in *Run tests*, and in the Python console with `from st_geometry_provider.src.xmldiag import run; run()`; `tools/st_xml_dump.py` does the same): prints **one short line of codes** about the domain XML (driver, character set, each way of reading it with type/length/result, the error position, structure around the error with letters masked) - **no private data**, short enough to type by hand from a closed network.
  - Tests: 4 new checks in `test_evw.py`, 11 in `test_domains.py`, 7 in `test_selftest.py`.

## 1.5

- **Domain and subtype descriptions** (add-layer option, on by default), read once from `SDE.GDB_ITEMS` (standard Esri XML):
  - **A:** `<FIELD>_DESC` text fields for every field with a coded-value domain, plus `<SUBTYPE>_DESC` with the subtype names. **Per-subtype domains are handled exactly:** each feature's description comes from its own subtype's domain, so the same code can mean different things per subtype. Raw values are kept.
  - **B:** Value Map widgets (descriptions instead of codes in the attribute table and forms) on the subtype field and on raw fields whose domain is the same for every subtype.
- **Value maps on every ST Geometry layer:** they're applied automatically whenever such a layer enters a project (dialog, Browser, script or a loaded project). Widgets you've changed yourself are kept.
- **Simpler dialog:** it opens showing only the connection, *List tables*, the table list and *Add selected layer(s)*. All options and tools (Fastest settings, Tune, Diagnostics, Benchmark) are in a collapsible **Advanced settings** box, collapsed on open, as in QGIS processing tools.
- New `test_combined.py` (18 checks, everything together: versioned view with misencoded edits, descriptions, value maps through the plugin's project hook, parallel, fast overview, points layer, and a project save/reload round trip).
- New `test_domains.py` (13 checks: the same codes in different domains per subtype, fallback to the field's default domain, text-coded domains, NULLs, subset requests, filters, unique values, parallel strips, value maps).
- **Fix: features in the wrong place (e.g. "in the sea") when reading through the versioned view.** Rows from ArcGIS's edit tables could be stored in a way the local decoder (verified on the base table only) decoded wrongly. Every decoded geometry must now reproduce Esri's stored envelope (`MINX…MAXY`); otherwise that row is converted by Esri on the server. This protects plain tables too. Cost: about 0.3 µs per feature.
- **Much faster versioned view (`_EVW`): hybrid read.** Never-edited features (not in the `A<n>`/`D<n>` delta tables) are read from the base table, with the ST index, parallel strips and the local decoder. Only edited features are read through `_EVW`. The result is identical to reading `_EVW`; feature counts use the same split.
- **Tests:** new `test_evw.py` (edits, inserts and deletes; parallel 1 and 4; wrongly-encoded edited rows; a corrupt base row). Without the envelope check it reproduces the problem: 25 buildings misplaced.

## 1.4

- **Fix: parallel sessions on zoomed-in views.** With *Parallel sessions per layer* above 1, zoomed-in views (spatial index plan) showed no features. Each parallel strip query was sent with a view coordinate it didn't use, and python-oracledb rejects unused bind values (DPY-4008). The database layer now sends only the bind values that appear in each statement.
- **Automatic scan threshold (new default).** *Use plain scan above* = **Auto**: the plain scan is used when the view holds more than 10 % of the table (at least 50,000 rows), the measured break-even between the ST index (~70 µs per row in view) and a full envelope scan (~7 µs per table row). A fixed number can still be entered. *Fastest settings* sets Auto.
- **Tests:**
  - new `test_parallel.py` (63 checks: parallel 1/2/3/4/8/16 × index strips, horizontal strips, data edge, full extent, plain scan, expression and layer filters, real zoomed-in renders);
  - `test_tune.py` extended (fresh profile, corrupt saved settings, no python-oracledb, no numpy);
  - the simulated database now rejects unused bind values like Oracle does.

## 1.3

- **Parallel sessions no longer repeat index work.** With the ST spatial index, the view is cut into strips: each session searches only its own strip, and each feature belongs to exactly one strip. Previously, `MOD(OBJECTID, N)` repeated the full index search in every session.
- **Fast overview is a single query.** Sub-cell features return no geometry columns (no blob, no Esri conversion) and are merged per cell and style value on the client. Previously, two queries ran the spatial filter twice.
- **New *Tune on current map view* button.** It measures real renders of the current view with parallel 1/4/8 × overview off/on, and applies the fastest.
- **Default parallel sessions: 4** (was 8). Use *Tune* to find the best value for your database.
- New tests: parallel strips return identical features with no duplicates; tune and fastest-settings buttons.

## 1.2

- **Fastest settings by default:**
  - parallel sessions 8 (was 1);
  - fast overview on (1 px);
  - Force 2D ticked for new layers;
  - connection pool up to 64 sessions.
- **New dialog button, *Fastest settings*:** applies the fastest configuration to every option, including settings saved earlier in your QGIS profile.
- **Faster reading, profiled in QGIS 4.2.3:**
  - rows are handed over in whole batches, with no per-row Python call;
  - rows are selected for the batch decoder with comprehensions;
  - each feature's binary geometry header is one struct pack instead of several concatenations;
  - batch-decoded geometries skip the per-feature type check.

  The plugin plus QGIS now costs about **9 µs per feature with geometry** (was about 12) and about 5.6 µs for attribute-only reads. Output is unchanged: 0 mismatches against the per-feature decoder.

## 1.1

- **Load polygons as lines or points.** In the add-layer dialog, *Load polygons as*:
  - **Lines:** the polygon boundaries; every ring (holes included) becomes a line.
  - **Points:** one point per feature, the centroid. If the centroid falls outside the polygon (U/L shapes, multipart), QGIS's *point on surface* is used instead, so the point is always inside.

  The same table can be added several times in different modes. Identify, selection, filters and fast overview work on the converted geometry, and the mode is stored in the layer source.

## 1.0 — first public release

A read-only QGIS data provider (`stgeometry`) for Oracle tables that store geometry in Esri `SDE.ST_GEOMETRY`.

**Reading**
- Tables become ordinary QGIS layers: rendering, attribute table, identify, selection, layer filter (Oracle SQL), expressions, labels and styles.
- Bulk fetching with python-oracledb (thin, or thick automatically), with LOBs returned inline. Automatic fallback to QGIS's Qt OCI driver.
- Optional parallel sessions per map read (1–16).

**Geometry**
- Local decoder for the Esri `POINTS` storage format: a numpy batch decoder with a per-row fallback. It is verified against `sde.st_asbinary` when a layer is added and used only for shape types that verified; any other row is converted by Esri on the server.
- Polygons with holes, multipart polygons, islands in holes, lines and points. Optional Force 2D.
- Optional true curves (circular arcs) from `SE_ANNO_CAD_DATA` / `GDB_GEOMATTR_DATA`: either kept as curves (QGIS segmentation settings) or segmented by the plugin with a maximum angle or maximum distance.

**Performance**
- The ST grid index (`sde.st_envintersects`) or a plain envelope scan is chosen per view, from the exact data extent and the row count.
- Optional fast overview: features smaller than *N* pixels are merged in Oracle per pixel and style value (map drawing only).
- Expression push-down to Oracle SQL; only the needed columns are fetched; detected layer settings are stored in the layer source.

**Usability**
- "Add layer" dialog with table search, diagnostics and a benchmark of the current map view.
- Standalone connections through `connections.json` (passwords optional; never stored in projects).
- Timing log per map read.
