"""'Run tests' (self-test): a healthy setup reports only OK/INFO, and each typical failure gets a clear message."""
import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
src = open(os.path.join(HERE, "test_integration.py"), encoding="utf-8").read()
src = src.replace("app = QgsApplication([], False)", "app = QgsApplication([], True)")
exec(src.split("# ------------------------------------------------------------------ tests")[0])


def section(fname):
    t = open(os.path.join(HERE, fname), encoding="utf-8").read()
    t = t[t.index("exec(src.split("):]
    t = t[t.index("\n") + 1:]
    return t[:t.index("res = []")]


exec(section("test_domains.py"))
exec(section("test_evw.py"))
for o, r in edited.items():
    r.update(subtype=2, landuse=1, zone="B")

from qgis.core import QgsDataSourceUri
from src import selftest as ST

res = []


def check(n, c, i=""):
    res.append(c)
    print("%-64s %s %s" % (n, "PASS" if c else "FAIL", i))


P.register_provider()
B.set_overview(True)
B.set_parallel_degree(4)
conn_uri = QgsDataSourceUri()
conn_uri.setParam("stcfg", "X")


def run():
    out = ST.run(conn_uri, "GIS", "BLDG", "SHAPE")
    return out, {c: (st, m) for st, c, m in out}


out, by = run()
print("\n".join("    " + l for l in ST.report(out).splitlines()))
check("healthy setup: no PROBLEM / WARNING", ST.report(out).startswith("ALL CHECKS PASSED"))
for name in ("Plugin", "Connection", "Table", "Geometry decoding", "Esri ST functions", "Reading",
             "Parallel sessions", "Versioned view", "Domains", "Rendering"):
    check("check present and OK: %s" % name, by.get(name, ("?",))[0] == "OK", by.get(name, ("missing", ""))[1][:70])
check("versioned view reported as hybrid and identical", "hybrid read active and identical" in by["Versioned view"][1])
check("domains: counts reported", "3 coded field(s) shown as descriptions (3 value map(s))" in by["Domains"][1], by["Domains"][1][:90])
code = by.get("Domains code", ("", ""))[1]
check("Domains code: one short line, no private names", code.startswith("V") and "L=3 F=2 S=3 K=4/4" in code
      and not any(w in code.upper() for w in ("BLDG", "GIS", "LANDUSE", "ZONE", "RESIDENTIAL")) and len(code) < 200, code)

# ---- typical failures, each with a clear message
GDB_ITEMS_MISSING = True
globals()["GDB_ITEMS_MISSING"] = True
out, by = run()
check("no SDE.GDB_ITEMS -> clear message with the fix", by["Domains"][0] == "PROBLEM"
      and "GDB_ITEMS" in by["Domains"][1] and "GRANT SELECT" in by["Domains"][1], by["Domains"][1][:110])
globals()["GDB_ITEMS_MISSING"] = False

globals()["FC_FOUND_BY"] = "like"                 # stored as <database>.OWNER.TABLE
out, by = run()
check("feature class stored as DATABASE.OWNER.TABLE is still found", by["Domains"][0] == "OK"
      and "<database>.OWNER.TABLE" in by["Domains"][1], by["Domains"][1][-60:])
globals()["FC_FOUND_BY"] = "nowhere"
out, by = run()
check("feature class missing in GDB_ITEMS -> clear message", by["Domains"][0] == "PROBLEM"
      and "not found in SDE.GDB_ITEMS" in by["Domains"][1])
globals()["FC_FOUND_BY"] = "bare"                 # stored as plain TABLE, and no PHYSICALNAME column
out, by = run()
check("feature class stored as bare TABLE (no PHYSICALNAME column) is still found", by["Domains"][0] == "OK"
      and "NAME = TABLE" in by["Domains"][1], by["Domains"][1][-80:])
globals()["FC_FOUND_BY"] = "bare_other_owner"     # only <x>.TABLE, and another owner has the same table name
out, by = run()
check("ambiguous bare table name (two owners) is not guessed", by["Domains"][0] == "PROBLEM"
      and "not found in SDE.GDB_ITEMS" in by["Domains"][1], by["Domains"][1][:110])
details = [m for st, c, m in out if c == "Domains (details)"]
check("not found -> details list every candidate and why it was rejected",
      any("A.BLDG" in m and "CANDIDATE" in m for m in details) and any("not guessing" in m for m in details)
      and any("search PHYSICALNAME = OWNER.TABLE" in m for m in details), "\n".join(details)[:300])
globals()["FC_FOUND_BY"] = "path"                 # only PATH names it; a look-alike BLDG_OLD and a domain item around
out, by = run()
details = [m for st, c, m in out if c == "Domains (details)"]
check("feature class named only in PATH is found; look-alikes rejected with a reason",
      by["Domains"][0] == "OK" and "broad search" in by["Domains"][1]
      and any("GIS.BLDG_OLD" in m and "not exactly BLDG" in m for m in details)
      and any("BLDG_KIND" in m and "not a feature class" in m for m in details)
      and any("parser sees: root <DEFeatureClassInfo>" in m for m in details), "\n".join(details)[:400])
globals()["FC_FOUND_BY"] = "truncated"            # first read is cut off; read again as UTF-8 BLOB
out, by = run()
details = [m for st, c, m in out if c == "Domains (details)"]
check("unparsable XML -> re-read another way, found, every attempt reported",
      by["Domains"][0] == "OK" and "(re-read)" in by["Domains"][1]
      and any("XML not parsable" in m and "cut off" in m for m in details)
      and any("re-read with XMLSERIALIZE(DOCUMENT i.definition AS BLOB" in m and "OK" in m for m in details),
      "\n".join(details)[:500])
globals()["FC_FOUND_BY"] = "physical"
from src import domains as DOMMOD
check("XML with a UTF-16 declaration in a str is parsed",
      DOMMOD._ln(DOMMOD._xml('<?xml version="1.0" encoding="UTF-16"?><a><b/></a>').tag) == "a")

# ---- features selected on the map ("buildings in the sea"): each one drawn again like the canvas and compared
from qgis.core import QgsProject, QgsVectorLayer as _VL, QgsMapSettings as _MS
from qgis.PyQt.QtCore import QSize as _QS
import qgis.utils
check("nothing selected -> how to use it", "select a few of them" in by["Selected features"][1], by["Selected features"][1][:60])
ul = _VL("stcfg='X' table=\"GIS\".\"BLDG\" (SHAPE) stcalcext='1' stevw='1'", "map layer", "stgeometry")
QgsProject.instance().addMapLayer(ul)


class _Canvas(object):
    def mapSettings(self):
        m = _MS()
        m.setDestinationCrs(ul.crs())
        m.setExtent(ul.extent())
        m.setOutputSize(_QS(400, 300))
        return m


class _Iface(object):
    def mapCanvas(self):
        return _Canvas()


qgis.utils.iface = _Iface()
e_id = sorted(edited)[0]
u_id = next(r["oid"] for r in ROWS if r["oid"] not in edited and r["oid"] not in ROWS_KIND)
ul.selectByIds([e_id, u_id])
out, by = run()
sea = by["Sea code"][1]
check("selected features in place -> OK + Sea code", by["Selected features"][0] == "OK" and sea.startswith("W=H ")
      and "F=b R=b" in sea and ("a1" in sea or "a2" in sea) and "BLDG" not in sea, sea)
_ff = P.StFeatureIterator.fetchFeature


def shifted(self, f):                     # a feature drawn ~100 km away from where Esri says
    ok = _ff(self, f)
    if ok and f.id() == u_id and f.hasGeometry():
        g = f.geometry()
        g.translate(100000.0, 0.0)
        f.setGeometry(g)
    return ok


P.StFeatureIterator.fetchFeature = shifted
out, by = run()
P.StFeatureIterator.fetchFeature = _ff
sea = by["Sea code"][1]
check("feature drawn far away -> PROBLEM, F/R = 0, distance k5", by["Selected features"][0] == "PROBLEM"
      and "F=0 R=0 k5" in sea, sea)
QgsProject.instance().removeMapLayer(ul.id())
qgis.utils.iface = None

B.VERSION_INFO[id(FAKE)] = "set SDE.DEFAULT"
out, by = run()
check("version set -> OK line", by["Version"][0] == "OK" and "current DEFAULT" in by["Version"][1])
B.VERSION_INFO[id(FAKE)] = "failed: ORA-06550: PLS-00201"
out, by = run()
check("version cannot be set -> WARNING, says a restart shows posted edits",
      by["Version"][0] == "WARNING" and "restart" in by["Version"][1], by["Version"][1])
B.VERSION_INFO.pop(id(FAKE), None)

P.STALE[0] = True
out, by = run()
check("older copy still active -> 'restart QGIS'", by["Plugin"][0] == "PROBLEM" and "restart QGIS" in by["Plugin"][1])
P.STALE[0] = False

_q = FakeConn.query


def no_delta(self, sql, params=None, arraysize=1000):
    if "TABLE_NAME IN" in " ".join(sql.split()).upper():
        return FakeRows(["TABLE_NAME"], [])
    return _q(self, sql, params, arraysize)


FakeConn.query = no_delta
P.EVW_INFO.clear()
out, by = run()
check("edit tables not visible -> versioned view WARNING (slower, still correct)",
      by["Versioned view"][0] == "WARNING" and "read directly" in by["Versioned view"][1], by["Versioned view"][1][:90])
FakeConn.query = _q

B.get_backend = lambda u: (_ for _ in ()).throw(RuntimeError("ORA-01017: invalid username/password; logon denied"))
out, by = run()
check("wrong password -> plain message", by["Connection"][0] == "PROBLEM" and "wrong user name or password" in by["Connection"][1],
      by["Connection"][1])
B.get_backend = lambda u: FAKE
print("\n%d/%d passed" % (sum(res), len(res)))
app.exitQgis()
