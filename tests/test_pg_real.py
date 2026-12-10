"""Change source against a REAL PostgreSQL server (opt-in): ST Geometry -> PostgreSQL and back.

A private PostgreSQL cluster is created in a temporary folder from the installed binaries (initdb / pg_ctl,
port 55432, trust login, removed at the end); the running PostgreSQL service is not touched. Oracle is the
fake of test_integration.py.

What runs for real: QGIS's PostgreSQL connection API (the plugin's pg_exec), every catalog query Check sends
(columns, geometry column, primary key, schemes), the validation of the new table, of the translated filter and
of a translated query layer on PostgreSQL, Apply / Undo on the layers. PostGIS is NOT needed: the geometry
column is bytea, `geometry_columns` is a view, and ST_Length / ST_Intersects / ST_Touches are SQL stubs - so
the last step (QGIS's PostgreSQL provider opening the moved layer) can only be fully checked with PostGIS
installed: then the test also requires the layer to be valid and to read the same features.

Run:  python-qgis.bat -W ignore tests\\test_pg_real.py      (PG_BIN=<postgres bin folder> to choose one)
"""
import glob
import os
import shutil
import subprocess
import sys
import tempfile

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))


def find_bin():
    if os.environ.get("PG_BIN"):
        return os.environ["PG_BIN"]
    for d in sorted(glob.glob(r"C:\Program Files\PostgreSQL\*\bin"), reverse=True):
        if os.path.isfile(os.path.join(d, "initdb.exe")):
            return d
    w = shutil.which("initdb")
    return os.path.dirname(w) if w else None


BIN = find_bin()
if not BIN:
    print("SKIPPED: no PostgreSQL binaries (initdb) found")
    sys.exit(0)
PORT = "55432"
TMP = tempfile.mkdtemp(prefix="stpg_")
DATA = os.path.join(TMP, "data")


def run(*args, **kw):
    return subprocess.run([os.path.join(BIN, args[0])] + list(args[1:]), capture_output=True, text=True,
                          stdin=subprocess.DEVNULL, timeout=300, **kw)


r = run("initdb", "-D", DATA, "-U", "postgres", "-A", "trust", "-E", "UTF8", "--no-locale")
if r.returncode:
    print("SKIPPED: initdb failed: %s" % r.stderr[-300:])
    sys.exit(0)
# the server inherits pg_ctl's output handles: no pipes here (a captured pipe would never close)
r = subprocess.run([os.path.join(BIN, "pg_ctl"), "-D", DATA, "-o", "-p %s -c listen_addresses=localhost" % PORT,
                    "-l", os.path.join(TMP, "log.txt"), "-w", "start"],
                   stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=120)
r.stderr = r.stdout = "see %s" % os.path.join(TMP, "log.txt")
if r.returncode:
    print("SKIPPED: the private server did not start: %s" % (r.stderr or r.stdout)[-300:])
    sys.exit(0)


def psql(db, sql):
    r = run("psql", "-h", "localhost", "-p", PORT, "-U", "postgres", "-d", db, "-v", "ON_ERROR_STOP=1", "-q", "-c", sql)
    if r.returncode:
        raise RuntimeError(r.stderr)
    return r.stdout


try:
    psql("postgres", "CREATE DATABASE prod")
    has_postgis = False
    try:
        psql("prod", "CREATE EXTENSION postgis")
        has_postgis = True
    except RuntimeError:
        pass
    if has_postgis:
        geom_t = "geometry(MultiPolygon, 4326)"
        stubs = ""
    else:
        geom_t = "bytea"
        stubs = """
        CREATE VIEW public.geometry_columns AS
            SELECT 'a'::text f_table_schema, 'bldg'::text f_table_name, 'geom'::text f_geometry_column
            UNION ALL SELECT 'a', 'roads', 'geom';
        CREATE FUNCTION st_length(bytea) RETURNS float8 LANGUAGE sql AS 'SELECT 0::float8';
        CREATE FUNCTION st_intersects(bytea, bytea) RETURNS boolean LANGUAGE sql AS 'SELECT true';
        CREATE FUNCTION st_touches(bytea, bytea) RETURNS boolean LANGUAGE sql AS 'SELECT false';
        """
    psql("prod", """
        CREATE SCHEMA a;
        CREATE TABLE a.bldg (gid serial PRIMARY KEY, objectid int, name varchar, height numeric, created date,
                             geom %(g)s);
        CREATE TABLE a.roads (gid serial PRIMARY KEY, objectid int, name varchar, type varchar, road_no int,
                              geom %(g)s);
        %(stubs)s
    """ % {"g": geom_t, "stubs": stubs})

    src = open(os.path.join(HERE, "test_integration.py"), encoding="utf-8").read()
    src = src.replace("app = QgsApplication([], False)", "app = QgsApplication([], True)")
    exec(src.split("# ------------------------------------------------------------------ tests")[0])
    from qgis.core import QgsDataSourceUri, QgsSingleSymbolRenderer, QgsSymbol
    from qgis.PyQt.QtGui import QColor
    from src import changesource as CS, queryfields as QF

    res = []

    def check(n, c, i=""):
        res.append(bool(c))
        print("%-74s %s %s" % (n, "PASS" if c else "FAIL", i))

    P.register_provider()
    B.set_parallel_degree(1)
    B.config_connection_names = lambda: ["DEV"]
    B.oracle_connection_names = lambda: []
    PG_URI = "dbname='prod' host=localhost port=%s user='postgres'" % PORT
    CS.pg_connection_names = lambda: ["PGTEST"]
    CS.pg_service_names = lambda: []
    _uri = CS.pg_conn_uri
    CS.pg_conn_uri = lambda c: QgsDataSourceUri(PG_URI) if tuple(c) == ("pg", "PGTEST") else _uri(c)
    SENT = []
    _exec = CS.pg_exec

    def spy(conn, sql):                                   # the real pg_exec, recorded
        SENT.append(sql)
        return _exec(conn, sql)
    CS.pg_exec = spy
    TO = ("pg", "PGTEST")

    # ---- the plugin's own connection to the real server
    rows = CS.pg_exec(TO, "SELECT current_database(), version()")
    check("real server answers through QGIS's PostgreSQL connection (pg_exec)",
          rows and rows[0][0] == "prod", str(rows)[:90])
    check("PostGIS on the private server", True, "yes" if has_postgis else "no - stubs (moved layer cannot open)")
    cols, geom, pk = CS._pg_table_info(TO, "a", "bldg")
    check("catalog: columns, geometry column, primary key of a.bldg",
          set(cols) == {"gid", "objectid", "name", "height", "created", "geom"} and geom == "geom" and pk == "gid",
          "%s %s %s" % (sorted(cols), geom, pk))

    # ---- ST Geometry -> PostgreSQL
    l1 = QgsVectorLayer("stcfg='DEV' table=\"GIS\".\"BLDG\" (SHAPE) sql=\"HEIGHT\" > 10", "st buildings", "stgeometry")
    sym = QgsSymbol.defaultSymbol(l1.geometryType())
    sym.setColor(QColor("#123456"))
    l1.setRenderer(QgsSingleSymbolRenderer(sym))
    lq = QgsVectorLayer("stcfg='DEV' table=\"GIS\".\"BLDG\" (SHAPE) stquery='%s'" % QF.encode(
        "SELECT t.OBJECTID, t.NAME FROM GIS.BLDG t WHERE t.NAME <> 'GIS.x'"), "st query", "stgeometry")
    QgsProject.instance().addMapLayers([l1, lq])
    check("ST layers valid before", l1.isValid() and lq.isValid())
    old1, n1 = l1.source(), l1.featureCount()
    del SENT[:]
    r = CS.check([l1, lq], TO, {"GIS": "a"}, ("cfg", "DEV"))
    by = {x[0].id(): x for x in r}
    u1 = QgsDataSourceUri(by[l1.id()][1])
    check("Check ST -> PG (real catalog): a.bldg, geom, key gid, filter in PG case, OK",
          by[l1.id()][2] == CS.OK and (u1.host(), u1.port(), u1.database()) == ("localhost", PORT, "prod")
          and (u1.schema(), u1.table(), u1.geometryColumn(), u1.keyColumn(), u1.sql())
          == ("a", "bldg", "geom", "gid", '"height" > 10'), "%s | %s" % (by[l1.id()][2:], by[l1.id()][1]))
    check("Check really ran the table and the filter on PostgreSQL",
          any(s.startswith('SELECT 1 FROM "a"."bldg" WHERE ("height" > 10) LIMIT 0') for s in SENT)
          and any(s.startswith("SELECT * FROM (SELECT t.") and s.endswith("LIMIT 0") for s in SENT),
          [s[:70] for s in SENT if "LIMIT 0" in s])
    uq = QgsDataSourceUri(by[lq.id()][1])
    check("Check ST query layer -> PG SQL layer: translated SQL runs on PostgreSQL, OK",
          by[lq.id()][2] == CS.OK and uq.table().startswith("("), "%s | %s" % (by[lq.id()][2:], uq.table()[:120]))

    # a filter PostgreSQL refuses is caught by Check (real error text from the server)
    l_bad = QgsVectorLayer("stcfg='DEV' table=\"GIS\".\"BLDG\" (SHAPE) sql=\"HEIGHT\" > 10", "bad", "stgeometry")
    QgsProject.instance().addMapLayer(l_bad)
    psql("prod", "ALTER TABLE a.bldg RENAME COLUMN height TO height_m")
    rb = CS.check([l_bad], TO, {"GIS": "a"}, ("cfg", "DEV"))[0]
    check("Check: a column missing in PostgreSQL -> FAILED with the server's reason",
          rb[2] == CS.FAIL and "height" in rb[3], rb[2:])
    psql("prod", "ALTER TABLE a.bldg RENAME COLUMN height_m TO height")
    QgsProject.instance().removeMapLayer(l_bad.id())

    # ---- Apply
    undo, done = CS.apply([x for x in r if x[0] is l1])
    if has_postgis:
        check("Apply ST -> PG: same layer, postgres provider, valid, style + filter kept",
              done[0][2] == CS.OK and l1.providerType() == "postgres" and l1.isValid()
              and l1.renderer().symbol().color().name() == "#123456" and l1.subsetString() == '"height" > 10',
              "%s %s" % (l1.providerType(), done[0][2:]))
        check("moved layer source points at a.bldg on the server", QgsDataSourceUri(l1.source()).table() == "bldg")
        n = CS.revert(undo)
        check("Undo -> back on ST Geometry with the old source, valid",
              n == 1 and l1.providerType() == "stgeometry" and l1.source() == old1 and l1.isValid()
              and l1.featureCount() == n1)
    else:
        # without PostGIS QGIS's provider cannot open a geometry column: the plugin must put the layer back
        check("Apply ST -> PG without PostGIS: the layer is put back as it was (ST, valid, style), FAILED",
              done[0][2] == CS.FAIL and l1.providerType() == "stgeometry" and l1.source() == old1 and l1.isValid()
              and l1.renderer().symbol().color().name() == "#123456" and not undo, done[0][2:])
        # what QGIS's provider says about the new source: it reached the server, only PostGIS is missing
        probe = QgsVectorLayer(by[l1.id()][1], "probe", "postgres")
        err = probe.dataProvider().error().summary() if probe.dataProvider() else ""
        check("the new source reaches the server (QGIS's provider stops at PostGIS, not at the connection)",
              not probe.isValid() and "password" not in err.lower() and "could not connect" not in err.lower(),
              err[:120])

    # ---- PostgreSQL -> ST Geometry: a layer whose source is on this server
    lp = QgsVectorLayer(PG_URI + " key='gid' srid=4326 type=MultiPolygon table=\"a\".\"bldg\" (geom) sql=\"height\" > 10",
                        "pg buildings", "postgres")
    QgsProject.instance().addMapLayer(lp)
    rp = CS.check([lp], ("cfg", "DEV"), {"a": "GIS"}, TO)[0]
    up = QgsDataSourceUri(rp[1])
    check("Check PG -> ST: a.bldg -> GIS.BLDG (SHAPE), filter in Oracle case; WARNING: gid not in Oracle",
          rp[2] == CS.WARN and "gid" in rp[3] and (up.schema(), up.table(), up.geometryColumn(), up.sql()) == ("GIS", "BLDG", "SHAPE",
                                                                                            '"HEIGHT" > 10'),
          "%s | %s" % (rp[2:], rp[1][-90:]))
    old_p = lp.source()
    undo2, done2 = CS.apply([rp])
    del SQL_LOG[:]
    lp.dataProvider().reloadProviderData()
    lp.dataProvider().featureCount()
    cq = [q for q in SQL_LOG if q.upper().startswith("SELECT (SELECT COUNT(*)")]
    check("PG -> ST: Oracle counts the versioned view with the layer filter in both parts",
          len(cq) == 1 and cq[0].count('("HEIGHT" > 10)') == 2, cq[:1])
    check("Apply PG -> ST: same layer, ST Geometry provider, valid, reads the features",
          done2[0][2] in (CS.OK, CS.WARN) and lp.providerType() == "stgeometry" and lp.isValid()
          and sum(1 for _ in lp.getFeatures()) == sum(1 for x in ROWS if x["height"] > 10) and lp.id() == rp[0].id(),
          "%s %s %s count=%s iter=%s prov=%s expected=%s subset=%s" % (lp.providerType(), lp.isValid(), done2[0][2:], lp.featureCount(), sum(1 for _ in lp.getFeatures()), lp.dataProvider().featureCount(), sum(1 for x in ROWS if x["height"] > 10), lp.subsetString()))
    n = CS.revert(undo2)
    check("Undo -> back on PostgreSQL with the old source", n == 1 and lp.providerType() == "postgres"
          and lp.source() == old_p)

    print("\n%d/%d passed" % (sum(res), len(res)))
finally:
    run("pg_ctl", "-D", DATA, "-m", "fast", "-w", "stop")
    shutil.rmtree(TMP, ignore_errors=True)
