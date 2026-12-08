# -*- coding: utf-8 -*-
"""
"Run tests": checks one table end to end on the real database and reports every problem in one plain sentence.
Read-only. Uses a small test area around the first feature so it stays quick on big tables.
"""

import math
import sys
import time

from qgis.core import (QgsDataSourceUri, QgsVectorLayer, QgsFeatureRequest, QgsRectangle, QgsMapSettings,
                       QgsMapRendererSequentialJob, Qgis)
from qgis.PyQt.QtCore import QSize

from . import compat as C
from . import backend as B

OK, INFO, WARN, PROBLEM = "OK", "INFO", "WARNING", "PROBLEM"


def explain(e):
    """Short, clear reason for common Oracle / driver errors."""
    t = str(e)
    codes = {
        "ORA-01017": "wrong user name or password",
        "ORA-28000": "the Oracle account is locked",
        "ORA-28001": "the Oracle password has expired",
        "ORA-12154": "the database (TNS name) could not be found - check host / service name",
        "ORA-12514": "the service name is unknown to the database listener - check service_name",
        "ORA-12505": "the SID is unknown to the database listener",
        "ORA-12541": "no database listener at that host/port",
        "ORA-12170": "connection timed out - network or firewall",
        "ORA-00942": "table or view does not exist, or no SELECT privilege for this user",
        "ORA-01031": "insufficient privileges",
        "ORA-28575": "Oracle cannot start Esri's external procedure (extproc) - ask the DBA to check the ST_Geometry library setup",
        "ORA-28576": "Esri's external procedure (extproc) connection was lost - ask the DBA to check extproc",
        "ORA-06520": "Esri's ST_Geometry library could not be loaded by Oracle (extproc)",
        "DPY-6005": "cannot reach the database server - network, host or port",
        "DPY-4008": "internal bind error (please report)",
    }
    for code, msg in codes.items():
        if code in t:
            return "%s (%s)" % (msg, code)
    if "DPY-3" in t:
        return "this server needs python-oracledb thick mode, and the Oracle client could not be loaded (%s)" % t.split(":")[0]
    return t.splitlines()[0][:200] if t else "unknown error"


def _layer(base_uri, extra=""):
    return QgsVectorLayer(base_uri + (" " + extra if extra else ""), "selftest", "stgeometry")


def _ids(layer, rect):
    return [f.id() for f in layer.getFeatures(QgsFeatureRequest().setFilterRect(rect))]


def run(conn_uri, owner, table, geom, progress=None):
    """conn_uri: QgsDataSourceUri with the connection (stcfg / stconn / host...). Returns [(status, check, message)]."""
    from . import provider as P
    from . import domains as DOM
    R = []

    def add(st, check, msg):
        R.append((st, check, msg))
        if progress:
            progress()

    label = ("%s.%s" % (owner, table)).upper()
    # ---- 1. plugin
    mods = [n for n, m in sys.modules.items() if n.endswith("src.provider") and hasattr(m, "PROVIDER_KEY")]
    if P.STALE[0]:
        add(PROBLEM, "Plugin", "an older copy of the plugin is still the active one - restart QGIS to use version %s"
            % P.PLUGIN_VERSION)
    elif len(mods) > 1:
        add(PROBLEM, "Plugin", "%d copies of the plugin are installed - uninstall all, install %s once, restart QGIS"
            % (len(mods), P.PLUGIN_VERSION))
    else:
        add(OK, "Plugin", "version %s active" % P.PLUGIN_VERSION)
    # ---- 2. libraries
    if B.oracledb is None:
        add(INFO, "Driver", "python-oracledb is not installed - the slower Qt OCI driver is used, without parallel sessions")
    else:
        add(OK, "Driver", "python-oracledb %s available%s" % (getattr(B.oracledb, "__version__", "?"),
                                                            " (bundled with the plugin)" if B.ORACLEDB_FROM == "plugin" else ""))
    try:
        from .st_decoder import _np
        add(OK if _np is not None else INFO, "numpy",
            "available (fast batch decoding)" if _np is not None else "not available - geometries are decoded per row (slower)")
    except Exception:
        add(INFO, "numpy", "not available - geometries are decoded per row (slower)")
    # ---- 3. connection
    try:
        be = B.get_backend(conn_uri)
        add(OK, "Connection", "connected with %s" % be.kind)
    except Exception as e:
        add(PROBLEM, "Connection", "cannot connect: %s" % explain(e))
        return R
    base = QgsDataSourceUri(conn_uri.uri(False))
    base.setDataSource(owner, table, geom, "", "")
    base_uri = base.uri(False)
    conn = be.acquire()
    try:
        # ---- 4. table
        t0 = time.time()
        lyr = _layer(base_uri)
        if not lyr.isValid():
            add(PROBLEM, "Table", "cannot open %s: %s" % (label, P.LAST_ERRORS.get(label, "see Log Messages > ST_Geometry")))
            return R
        add(OK, "Table", "%s opens (%d fields, key %s, %.1fs)" % (label, lyr.fields().count(),
                                                               QgsDataSourceUri(lyr.dataProvider().dataSourceUri()).keyColumn(),
                                                               time.time() - t0))
        # ---- 5. decoder
        dinfo = P.DEC_INFO.get(label, "")
        if dinfo.startswith("ON"):
            add(OK, "Geometry decoding", "local decoder active (%s)" % dinfo)
        else:
            add(INFO, "Geometry decoding", "Esri converts geometries on the server (slower): %s" % (dinfo or "decoder off"))
        # ---- test area around the first feature
        g = 't."%s"' % geom
        rel = '"%s"."%s"' % (owner, table)
        r = conn.fetchone("SELECT %s.minx, %s.miny, %s.maxx, %s.maxy FROM %s t WHERE %s IS NOT NULL AND ROWNUM = 1"
                          % (g, g, g, g, rel, g))
        if not r or r[0] is None:
            add(INFO, "Test area", "the table has no geometries - remaining checks skipped")
            return R
        cx, cy = (float(r[0]) + float(r[2])) / 2, (float(r[1]) + float(r[3])) / 2
        half = max((float(r[2]) - float(r[0])) * 50, (float(r[3]) - float(r[1])) * 50, 1e-6)
        rect = QgsRectangle(cx - half, cy - half, cx + half, cy + half)
        # ---- 6. Esri spatial functions
        try:
            t0 = time.time()
            n_sql = conn.fetchone("SELECT COUNT(*) FROM %s t WHERE sde.st_envintersects(%s, :x1, :y1, :x2, :y2) = 1"
                                  % (rel, g), {"x1": rect.xMinimum(), "y1": rect.yMinimum(),
                                               "x2": rect.xMaximum(), "y2": rect.yMaximum()})[0]
            add(OK, "Esri ST functions", "spatial index query works (%d features in the test area, %.2fs)" % (n_sql, time.time() - t0))
        except Exception as e:
            add(PROBLEM, "Esri ST functions", "sde.st_envintersects failed: %s" % explain(e))
            n_sql = None
        # ---- 7. reading + placement
        old_par = B.parallel_degree()
        B.set_parallel_degree(1)
        t0 = time.time()
        feats = list(lyr.getFeatures(QgsFeatureRequest().setFilterRect(rect)))
        dt = time.time() - t0
        ids1 = [f.id() for f in feats]
        env = {}
        if feats:
            for row in conn.fetchall("SELECT t.\"%s\", %s.minx, %s.maxx FROM %s t WHERE sde.st_envintersects(%s, :x1, :y1, :x2, :y2) = 1"
                                     % (QgsDataSourceUri(lyr.dataProvider().dataSourceUri()).keyColumn(), g, g, rel, g),
                                     {"x1": rect.xMinimum(), "y1": rect.yMinimum(), "x2": rect.xMaximum(), "y2": rect.yMaximum()}):
                env[int(row[0])] = (float(row[1]), float(row[2]))
        misplaced = [f.id() for f in feats if f.id() in env and f.hasGeometry()
                     and abs(f.geometry().boundingBox().xMinimum() - env[f.id()][0]) > 1e-6 * max(1.0, abs(env[f.id()][0]))]
        if n_sql is not None and len(ids1) != n_sql:
            add(PROBLEM, "Reading", "the plugin read %d features but Oracle counts %d in the test area" % (len(ids1), n_sql))
        elif misplaced:
            add(PROBLEM, "Reading", "%d feature(s) not where Esri's envelope says - please report" % len(misplaced))
        else:
            add(OK, "Reading", "%d features read correctly and in place (%.2fs)" % (len(ids1), dt))
        # ---- 8. parallel sessions
        if not getattr(be, "threaded", False):
            add(INFO, "Parallel sessions", "not available with the Qt OCI driver (python-oracledb needed)")
        else:
            par = max(old_par, 4)
            B.set_parallel_degree(par)
            try:
                idsp = _ids(lyr, rect)
                if sorted(idsp) == sorted(ids1) and len(set(idsp)) == len(idsp):
                    add(OK, "Parallel sessions", "%d sessions return exactly the same features as one session" % par)
                else:
                    add(PROBLEM, "Parallel sessions", "%d sessions returned %d features instead of %d - set Parallel sessions to 1"
                        % (par, len(idsp), len(ids1)))
            except Exception as e:
                add(PROBLEM, "Parallel sessions", "failed: %s - set Parallel sessions to 1" % explain(e))
        B.set_parallel_degree(old_par)
        # ---- 9. versioned view
        has_evw = conn.fetchone("SELECT COUNT(*) FROM all_views WHERE owner = :o AND view_name = :v",
                                {"o": owner, "v": table + "_EVW"})
        if not has_evw or not int(has_evw[0]):
            add(INFO, "Versioned view", "no %s_EVW view visible (table not versioned, or no privilege) - nothing to check" % table)
        else:
            ev = _layer(base_uri, "stevw='1'")
            how = P.EVW_INFO.get(label, "")
            if not ev.isValid():
                add(PROBLEM, "Versioned view", "cannot open %s_EVW: %s" % (table, P.LAST_ERRORS.get(label, "see log")))
            else:
                try:
                    ids_h = _ids(ev, rect)
                    key = QgsDataSourceUri(ev.dataProvider().dataSourceUri()).keyColumn()
                    ids_v = [int(x[0]) for x in conn.fetchall(
                        'SELECT t."%s" FROM %s."%s_EVW" t WHERE sde.st_envintersects(%s, :x1, :y1, :x2, :y2) = 1'
                        % (key, '"%s"' % owner, table, g),
                        {"x1": rect.xMinimum(), "y1": rect.yMinimum(), "x2": rect.xMaximum(), "y2": rect.yMaximum()})]
                    same = sorted(ids_h) == sorted(ids_v)
                    if how.startswith("hybrid ("):              # "hybrid (delta tables ...)" = active
                        if same:
                            add(OK, "Versioned view", "fast hybrid read active and identical to %s_EVW (%d features in the test area)"
                                % (table, len(ids_h)))
                        else:
                            add(PROBLEM, "Versioned view", "hybrid read differs from %s_EVW (%d vs %d features) - please report"
                                % (table, len(ids_h), len(ids_v)))
                    else:
                        add(WARN if same else PROBLEM, "Versioned view",
                            "read directly through %s_EVW (slower): %s" % (table, how or "hybrid not available"))
                except Exception as e:
                    add(PROBLEM, "Versioned view", "reading %s_EVW failed: %s" % (table, explain(e)))
                try:
                    _evw_placement(add, conn, ev, owner, table, geom, label, how.startswith("hybrid ("))
                except Exception as e:
                    add(PROBLEM, "Versioned view placement", "check failed: %s" % explain(e))
        # ---- 9a. which version the versioned views show
        if has_evw and int(has_evw[0]):
            vi = B.VERSION_INFO.get(id(be), "")
            if vi.startswith("set"):
                add(OK, "Version", "sessions are set to the current DEFAULT version (same as ArcGIS on DEFAULT)")
            elif vi.startswith("failed"):
                add(WARN, "Version", "cannot set the DEFAULT version (%s) - edits posted while QGIS is open show "
                    "after a restart" % vi[8:])
            else:
                add(INFO, "Version", "no versions found in SDE.VERSIONS - nothing to set")
        # ---- 9b. features the user selected on the map (e.g. buildings drawn in the sea)
        try:
            _sea_probe(add, conn, owner, table, geom, label, be)
        except Exception as e:
            add(INFO, "Sea code", "not available: %s" % explain(e))
        # ---- 10. domains / subtypes
        try:
            DOM._CACHE.clear()
            res = DOM.load(conn, owner, table, [(c.name, c.kind) for c in _cols_of(lyr)])
            d = DOM.DIAG.get(label, {})
            if not d.get("found_by"):
                add(PROBLEM, "Domains", d.get("error") or "feature class not found in SDE.GDB_ITEMS")
            elif not d.get("fields_with_domain"):
                add(INFO, "Domains", "this feature class has no coded-value domains (found in SDE.GDB_ITEMS by %s)" % d["found_by"])
            elif d.get("domains_loaded", 0) < d.get("domains_requested", 0):
                add(WARN, "Domains", "%d of %d domains could not be read (%d description fields, %d value maps)"
                    % (d["domains_requested"] - d["domains_loaded"], d["domains_requested"], len(res), d["valuemaps"]))
            else:
                add(OK, "Domains", "%d coded field(s) shown as descriptions (%d value map(s)); subtype field %s with "
                    "%d subtypes; %d domain(s) (feature class found by %s)"
                    % (len(res), d["valuemaps"], d["subtype_field"] or "-", d["subtypes"], d["domains_loaded"], d["found_by"]))
            # every step of the lookup and parsing: where it found the class, or where it stopped
            for line in d.get("trace", []):
                add(INFO, "Domains (details)", line)
        except Exception as e:
            d = DOM.DIAG.get(label, {})
            if d.get("gdb_items") is False:
                add(PROBLEM, "Domains", "SDE.GDB_ITEMS is missing or not readable for this user (%s) - ask the DBA: "
                    "GRANT SELECT ON SDE.GDB_ITEMS TO <your user>" % explain(e))
            else:
                add(PROBLEM, "Domains", "reading domains failed: %s" % explain(e))
        # one short line of codes, no private data - can be typed from a closed network (legend: xmldiag.py)
        try:
            from . import xmldiag
            add(INFO, "Domains code", xmldiag.code_line(conn, be.kind, owner, table,
                                                        [(c.name, c.kind) for c in _cols_of(lyr)], P.PLUGIN_VERSION))
        except Exception as e:
            add(INFO, "Domains code", "not available: %s" % explain(e))
        # ---- 11. render
        errs = []
        orig = C.log

        def capture(msg, level="info"):
            if level == "critical":
                errs.append(str(msg).splitlines()[0])
            orig(msg, level)

        C.log = capture
        try:
            ms = QgsMapSettings()
            ms.setLayers([lyr])
            ms.setDestinationCrs(lyr.crs())
            ms.setExtent(rect)
            ms.setOutputSize(QSize(800, 600))
            ms.setFlag(Qgis.MapSettingsFlag.UseRenderingOptimization, True)
            job = QgsMapRendererSequentialJob(ms)
            t0 = time.time()
            job.start()
            job.waitForFinished()
            dt = time.time() - t0
        finally:
            C.log = orig
        if errs:
            add(PROBLEM, "Rendering", errs[0][:200])
        else:
            add(OK, "Rendering", "test area drawn without errors (%.2fs)" % dt)
    finally:
        conn.close()
    return R


def _box_match(b, e):
    """Does a drawn bounding box b (QgsRectangle) sit on Esri's stored envelope e (minx, miny, maxx, maxy)?"""
    if b is None or e is None or e[0] is None:
        return False
    e = [float(v) for v in e]
    tol = max(1e-3 * math.hypot(e[2] - e[0], e[3] - e[1]), 1e-6 * max(1.0, max(abs(v) for v in e)))
    return all(abs(a - x) <= tol for a, x in zip(e, (b.xMinimum(), b.yMinimum(), b.xMaximum(), b.yMaximum())))


def _box_match_env(e1, e2):
    return _box_match(QgsRectangle(*[float(v) for v in e1]), e2)


def _sea_probe(add, conn, owner, table, geom, label, be=None):
    """Features the user SELECTED on the map (e.g. buildings drawn in the sea), in any loaded layer of this
    table. Each one is drawn again exactly as the map draws it (map view, overview, parallel sessions) and by
    its id alone, and compared with what Esri stores. One short 'Sea code' line, no private data:
      W=H hybrid / D direct / T table (no versioned view)   S layer SRID   L local decoder   P parallel sessions
      V=1 sessions set to the current DEFAULT version / 0 that failed / - no versions
      per feature  #<n>:aAdDvVtT gG sXY eE F=f R=r kK xX
        a/d  rows of this feature in the A / D delta tables      v/t  rows with this id in <TABLE>_EVW / the table
        g    A rows of this feature that belong to the DEFAULT version (its state lineage)
        x    how far the _EVW shape is east (+) / west (-) of the table's shape, in km (when they differ)
        sXY  X: SRID of the _EVW row = layer SRID (1/0, - none), Y: same for the table row
        eE   Esri's own conversion (st_asbinary) of the _EVW row sits on its envelope (1/0)
        F    shape read by its id alone        R  shape(s) drawn on the map now (+count when drawn more than once)
             v = on Esri's _EVW envelope, t = on the table's envelope, b = both, 0 = neither, - = not drawn,
             c = one-pixel overview cell
        kK   distance between the drawn shape and Esri's place, 10^K map units"""
    from qgis.core import QgsProject, QgsCoordinateTransform
    from . import provider as P
    lyrs = []
    for l in QgsProject.instance().mapLayers().values():
        try:
            if l.providerType() != P.PROVIDER_KEY or not l.selectedFeatureCount():
                continue
            u = QgsDataSourceUri(l.source())
            if ("%s.%s" % (u.schema(), u.table())).upper() == label:
                lyrs.append(l)
        except Exception:
            continue
    if not lyrs:
        add(INFO, "Selected features", "none selected - to check features drawn in the wrong place: select a few of "
            "them on the map (keep them in view), then Run tests again on this table")
        return
    ul = lyrs[0]
    pv = ul.dataProvider()
    want = sorted(ul.selectedFeatureIds())[:5]
    u = QgsDataSourceUri(ul.source())
    key = u.keyColumn() or QgsDataSourceUri(pv.dataSourceUri()).keyColumn()
    evw_on = u.hasParam("stevw") and u.param("stevw") == "1"
    S = None
    try:
        S = pv._srid(conn, owner, table, geom)
    except Exception:
        pass
    hyb = bool(getattr(pv, "_changed_sql", None))
    W = ("H" if hyb else "D") if evw_on and getattr(pv, "_relation", "").endswith('_EVW"') else "T"
    try:
        src = P.StFeatureSource(pv)
        Lf = int(src.dec is not None)
    except Exception:
        Lf = -1
    vi = B.VERSION_INFO.get(id(be), "") if be is not None else ""
    V = "1" if vi.startswith("set") else "0" if vi.startswith("failed") else "-"
    head = "W=%s S=%s L=%d P=%d V=%s n=%d" % (W, S, Lf, B.parallel_degree(), V, ul.selectedFeatureCount())

    # ---- drawn: render the layer exactly like the map canvas does, recording the selected features
    rec = {i: [] for i in want}
    orig = P.StFeatureIterator.fetchFeature

    def spy(self, f):
        ok = orig(self, f)
        if ok and f.id() in rec:
            g = f.geometry() if f.hasGeometry() else None
            rec[f.id()].append((QgsRectangle(g.boundingBox()) if g is not None else None,
                                bool(getattr(self, "_ov", False)) and getattr(self, "_tol", 0) > 0
                                and g is not None and g.boundingBox().width() <= getattr(self, "_tol", 0) * 1.001))
        return ok

    drawn_ok = True
    try:
        from qgis.utils import iface
        cms = iface.mapCanvas().mapSettings()
        ext = QgsCoordinateTransform(cms.destinationCrs(), ul.crs(), QgsProject.instance()).transformBoundingBox(
            cms.visibleExtent())
        ms = QgsMapSettings(cms)
        ms.setLayers([ul])
        ms.setDestinationCrs(ul.crs())
        ms.setExtent(ext)
        P.StFeatureIterator.fetchFeature = spy
        try:
            job = QgsMapRendererSequentialJob(ms)
            job.start()
            job.waitForFinished()
        finally:
            P.StFeatureIterator.fetchFeature = orig
    except Exception:
        drawn_ok = False

    # ---- Esri's facts
    g = 't."%s"' % geom
    reg = rid = None
    r = conn.fetchone("SELECT registration_id, rowid_column FROM sde.table_registry WHERE owner = :o AND table_name = :t",
                      {"o": owner, "t": table})
    if r and r[0] is not None:
        reg, rid = int(r[0]), (r[1] or key)
    has_evw = conn.fetchone("SELECT COUNT(*) FROM all_views WHERE owner = :o AND view_name = :v",
                            {"o": owner, "v": table + "_EVW"})
    has_evw = bool(has_evw and int(has_evw[0]))
    evw = '"%s"."%s_EVW"' % (owner, table)
    base = '"%s"."%s"' % (owner, table)

    def rows(rel, k):
        sel = "%s.minx, %s.miny, %s.maxx, %s.maxy, %s.srid" % (g, g, g, g, g)
        if rid:
            sel += ', t."%s"' % rid
        return conn.fetchall('SELECT %s FROM %s t WHERE t."%s" = :k' % (sel, rel, key), {"k": k})

    def cnt(sql, k):
        try:
            r = conn.fetchone(sql, {"k": k})
            return str(int(r[0])) if r else "?"
        except Exception:
            return "?"

    def where(b, ev, tb, cell):
        if b is None:
            return "-"
        if cell:
            return "c"
        inv, inb = _box_match(b, ev), _box_match(b, tb)
        return "b" if inv and inb else "v" if inv else "t" if inb else "0"

    out, bad = [], 0
    for n, fid in enumerate(want, 1):
        vr = rows(evw, fid) if has_evw else []
        tr = rows(base, fid)
        ev = vr[0][:4] if vr else None
        tb = tr[0][:4] if tr else None
        rv = (vr[0][5] if vr and rid else tr[0][5] if tr and rid else fid)
        a = d = gl = "-"
        if reg is not None and rid:
            a = cnt('SELECT COUNT(*) FROM "%s"."A%d" WHERE "%s" = :k' % (owner, reg, rid), rv)
            d = cnt('SELECT COUNT(*) FROM "%s"."D%d" WHERE SDE_DELETES_ROW_ID = :k' % (owner, reg), rv)
            gl = cnt('SELECT COUNT(*) FROM "%s"."A%d" a WHERE a."%s" = :k AND a.sde_state_id IN ('
                     'SELECT l.lineage_id FROM sde.state_lineages l, sde.states s, sde.versions v '
                     "WHERE v.name = 'DEFAULT' AND s.state_id = v.state_id AND l.lineage_name = s.lineage_name "
                     'AND l.lineage_id <= v.state_id)' % (owner, reg, rid), rv)
        sx = "-" if not vr or vr[0][4] is None or S is None else str(int(int(vr[0][4]) == S))
        sy = "-" if not tr or tr[0][4] is None or S is None else str(int(int(tr[0][4]) == S))
        e = "-"
        if vr:
            try:
                w = conn.fetchone('SELECT sde.st_asbinary(%s) FROM %s t WHERE t."%s" = :k' % (g, evw, key), {"k": fid})
                eg = P.wkb_to_geometry(w[0]) if w and w[0] is not None else None
                e = str(int(eg is not None and _box_match(eg.boundingBox(), ev)))
            except Exception:
                e = "x"
        try:
            fg = ul.getFeature(fid)
            fb = fg.geometry().boundingBox() if fg.hasGeometry() else None
        except Exception:
            fb = None
        F = where(fb, ev, tb, False)
        drawn = rec.get(fid, [])
        if not drawn_ok:
            R = "?"
        elif not drawn:
            R = "-"
        else:
            R = "".join(sorted(set(where(b, ev, tb, c) for b, c in drawn))) + (str(len(drawn)) if len(drawn) > 1 else "")
        k = ""
        ref = ev or tb
        far = [b for b, c in drawn if b is not None and not c] + ([fb] if fb is not None else [])
        if ref is not None and ref[0] is not None and far:
            cx, cy = (float(ref[0]) + float(ref[2])) / 2, (float(ref[1]) + float(ref[3])) / 2
            dist = max(math.hypot(b.center().x() - cx, b.center().y() - cy) for b in far)
            if dist > 0 and not all(_box_match(b, ref) for b in far):
                k = " k%d" % int(round(math.log10(dist)))
        x = ""
        if ev is not None and tb is not None and ev[0] is not None and tb[0] is not None and not _box_match_env(ev, tb):
            km = int(round((float(ev[0]) - float(tb[0])) / 1000.0))
            x = (" x%+d" % km) if km else ""
        if "0" in F or "0" in R or k:
            bad += 1
        out.append("#%d:a%sd%sv%dt%d g%s s%s%s e%s F=%s R=%s%s%s" % (n, a, d, len(vr), len(tr), gl, sx, sy, e, F, R, k, x))
    add(PROBLEM if bad else OK, "Selected features",
        "%d of %d selected feature(s) drawn away from Esri's place - type the Sea code line" % (bad, len(want)) if bad
        else "%d selected feature(s) drawn where Esri says - type the Sea code line anyway" % len(want))
    add(INFO, "Sea code", head + " | " + " | ".join(out))


def _evw_placement(add, conn, ev, owner, table, geom, label, hybrid):
    """Where are EDITED features drawn? (the test area rarely contains them). Compares up to 300 edited
    features with Esri's envelope and SRID, and prints the short 'EVW code' (no private data):
      W=H hybrid / D direct   N edited features checked   S layer SRID
      O=<count>:<T converted | N not drawn> edited shapes with another SRID (R= those SRIDs)
      P misplaced (drawn away from Esri's envelope)   X drawn outside the layer extent
      G without geometry   B not drawn because Esri's shape and envelope disagree
      L=1 local decoder on / 0 Esri converts"""
    from . import provider as P
    g = 't."%s"' % geom
    evw = '"%s"."%s_EVW"' % (owner, table)
    key = QgsDataSourceUri(ev.dataProvider().dataSourceUri()).keyColumn()
    r = conn.fetchone("SELECT registration_id, rowid_column FROM sde.table_registry WHERE owner = :o AND table_name = :t",
                      {"o": owner, "t": table})
    if not r or r[0] is None:
        add(INFO, "Versioned view placement", "table not in SDE.TABLE_REGISTRY - edited features not checked")
        return
    rid = r[1] if len(r) > 1 and r[1] else key
    ids = [int(x[0]) for x in conn.fetchall(
        'SELECT t."%s" FROM %s t WHERE t."%s" IN (SELECT "%s" FROM "%s"."A%d") FETCH FIRST 300 ROWS ONLY'
        % (key, evw, rid, rid, owner, int(r[0])))]
    S, n_other, conv = P.EVW_INFO.get(label + "#srid", (None, 0, False))
    if not ids:
        add(INFO, "Versioned view placement", "no edited features in %s_EVW - nothing to check" % table)
        add(INFO, "EVW code", "W=%s N=0 S=%s" % ("H" if hybrid else "D", S))
        return
    esri = {}
    for row in conn.fetchall('SELECT t."%s", %s.minx, %s.miny, %s.maxx, %s.maxy, %s.srid FROM %s t WHERE t."%s" IN (%s)'
                             % (key, g, g, g, g, g, evw, key, ",".join(str(i) for i in ids))):
        esri[int(row[0])] = row[1:]
    P.BAD_SHAPES.pop(label, None)
    feats = {f.id(): f for f in ev.getFeatures(QgsFeatureRequest().setFilterFids(ids))}
    ext = ev.extent()
    ext.scale(1.5)
    mis = out = nogeom = 0
    other = {}
    for i in ids:
        f, e = feats.get(i), esri.get(i)
        if f is None or e is None:
            continue
        if not f.hasGeometry():
            nogeom += 1
            continue
        b = f.geometry().boundingBox()
        if not ext.isEmpty() and not ext.intersects(b):
            out += 1
        if e[4] is not None and S is not None and int(e[4]) != int(S):
            other[int(e[4])] = other.get(int(e[4]), 0) + 1
        elif e[0] is not None and abs(b.xMinimum() - float(e[0])) > 1e-6 * max(1.0, abs(float(e[0]))):
            mis += 1
    bad = P.BAD_SHAPES.get(label, 0)
    code = "W=%s N=%d S=%s O=%d:%s P=%d X=%d G=%d B=%d" % (
        "H" if hybrid else "D", len(ids), S, sum(other.values()), "T" if conv else "N", mis, out, nogeom, bad)
    if other:
        code += " R=" + ",".join("%dx%d" % kv for kv in sorted(other.items()))
    try:                                   # L local decoder on
        src = P.StFeatureSource(ev.dataProvider())
        code += " L=%d" % (src.dec is not None)
    except Exception:
        pass
    if mis or out:
        add(PROBLEM, "Versioned view placement", "%d of %d edited features are drawn in the wrong place - "
            "type the EVW code line" % (mis + out, len(ids)))
    elif nogeom:
        add(WARN, "Versioned view placement", "%d of %d edited features are drawn correctly; %d not drawn "
            "(no usable shape - see the log) - type the EVW code line" % (len(ids) - nogeom, len(ids), nogeom))
    else:
        add(OK, "Versioned view placement", "%d edited features all drawn where Esri says%s" % (
            len(ids), (" (%d converted from another SRID)" % sum(other.values())) if other else ""))
    add(INFO, "EVW code", code)


def _cols_of(lyr):
    """Real columns (name, kind) of a layer, without description fields."""
    class Col(object):
        def __init__(self, name, kind):
            self.name, self.kind = name, kind
    out = []
    for f in lyr.fields():
        if f.typeName() == "description":
            continue
        tn = f.typeName().upper()
        kind = "string" if tn in ("NVARCHAR2", "VARCHAR2", "CHAR", "NCHAR", "CLOB", "NCLOB", "VARCHAR", "ROWID") else (
            "datetime" if tn == "DATE" or tn.startswith("TIMESTAMP") else "int64")
        out.append(Col(f.name(), kind))
    return out


def report(results):
    problems = sum(1 for r in results if r[0] == PROBLEM)
    warnings = sum(1 for r in results if r[0] == WARN)
    head = ("ALL CHECKS PASSED" if not problems and not warnings else
            "%d PROBLEM(S), %d WARNING(S) - see below" % (problems, warnings))
    lines = [head, ""]
    for st, check, msg in results:
        lines.append("[%s] %s: %s" % (st, check, msg))
    return "\n".join(lines)
