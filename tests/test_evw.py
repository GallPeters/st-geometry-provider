"""Versioned view (<TABLE>_EVW): hybrid read is exact, and wrongly-encoded edited rows never land in the sea."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
src = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "test_integration.py"), encoding="utf-8").read()
exec(src.split("# ------------------------------------------------------------------ tests")[0])
from qgis.core import QgsFeatureRequest, QgsRectangle, QgsGeometry

# ---- versioned data: base table ROWS + edits in the delta tables
# updated features: moved a little, and their POINTS blob is written with a DIFFERENT grid
# (as an edit table written by another client could be) - decoding it with the base table's
# parameters would put the building far away ("in the sea"); Esri's envelope and WKB are correct.
UPD = [r["oid"] for r in ROWS if r["oid"] % 97 == 0 and r["oid"] not in ROWS_KIND][:25]
DEL = [r["oid"] for r in ROWS if r["oid"] % 89 == 0 and r["oid"] % 97 and r["oid"] not in ROWS_KIND][:20]
ins_ids = list(range(N + 1, N + 21))


def make(oid, x, y, s, wrong_grid=False):
    ring = [(x, y), (x + s, y), (x + s, y + s), (x, y + s), (x, y)]
    g = QgsGeometry.fromWkt("POLYGON Z ((%s))" % ",".join("%r %r 5" % p for p in ring))
    if wrong_grid:                       # encode with another false origin -> base decoder puts it ~5 deg away
        pts = [(px + 5.0, py - 5.0) for px, py in ring]
    else:
        pts = ring
    return dict(oid=oid, name="edited %d" % oid, height=99.0, created=None, minx=x, miny=y, maxx=x + s, maxy=y + s,
                entity=8, numpts=5, area=abs(g.area()), points=blob(pts, [5.0] * 5),
                wkb=bytes(QgsGeometry.fromWkt(g.asWkt(17)).asWkb()))


edited = {}
for oid in UPD:
    r = ROWS[oid - 1]
    edited[oid] = make(oid, r["minx"] + 0.0001, r["miny"] + 0.0001, 0.00008, wrong_grid=True)
for i, oid in enumerate(ins_ids):
    r = ROWS[i * 7]
    edited[oid] = make(oid, r["minx"] + 0.0003, r["miny"] + 0.0003, 0.00008)
CHANGED_IDS = set(UPD) | set(DEL) | set(ins_ids)
EVW = [edited.get(r["oid"], r) for r in ROWS if r["oid"] not in DEL] + [edited[o] for o in ins_ids]
globals()["EVW_ROWS"] = EVW
CHANGED.update(CHANGED_IDS)

res = []


def check(n, c, i=""):
    res.append(c)
    print("%-66s %s %s" % (n, "PASS" if c else "FAIL", i))


P.register_provider()
B.set_overview(False)
B.set_curves_mode("off")
B.set_decoder_pref("auto")
B.set_index_max_rows(0)
LOG.clear()
lyr = QgsVectorLayer("stcfg='X' table=\"GIS\".\"BLDG\" (SHAPE) stcalcext='1' stevw='1'", "evw", "stgeometry")
QgsApplication.processEvents()
check("EVW layer valid, hybrid read enabled", lyr.isValid() and any("hybrid" in l for l in LOG))
by_id = {r["oid"]: r for r in EVW}
_e = lyr.extent()
_want = (min(r["minx"] for r in EVW), min(r["miny"] for r in EVW), max(r["maxx"] for r in EVW), max(r["maxy"] for r in EVW))
check("exact extent of the version (unedited base rows + edited rows)",
      max(abs(a - b) for a, b in zip((_e.xMinimum(), _e.yMinimum(), _e.xMaximum(), _e.yMaximum()), _want)) < 1e-9,
      "%s vs %s" % (_e.toString(6), _want))
for par in (1, 4):
    B.set_parallel_degree(par)
    SQL_LOG.clear()
    feats = {f.id(): f for f in lyr.getFeatures()}
    check("parallel %d: exactly the EVW features (edits, inserts, deletes)" % par,
          sorted(feats) == sorted(by_id), "%d vs %d" % (len(feats), len(by_id)))
    check("parallel %d: unedited rows read from the base table, edited through _EVW" % par,
          any('"BLDG" t' in q and "NOT IN (SELECT" in q for q in SQL_LOG)
          and any('"BLDG_EVW" t' in q and '"OBJECTID" IN (SELECT' in q for q in SQL_LOG))
    wrong = []
    for oid, f in feats.items():
        b = f.geometry().boundingBox()
        r = by_id[oid]
        if abs(b.xMinimum() - r["minx"]) > 1e-9 or abs(b.yMaximum() - r["maxy"]) > 1e-9:
            wrong.append(oid)
    check("parallel %d: no building in the sea (every feature where Esri says)" % par, not wrong,
          "%d misplaced, e.g. %s" % (len(wrong), wrong[:3]))
    check("parallel %d: edited attributes from the version" % par,
          all(feats[o]["NAME"] == "edited %d" % o for o in UPD + ins_ids))
    # zoomed-in view around an edited feature
    e = by_id[UPD[0]]
    r = QgsRectangle(e["minx"] - 0.005, e["miny"] - 0.005, e["minx"] + 0.005, e["miny"] + 0.005)
    ids = sorted(f.id() for f in lyr.getFeatures(QgsFeatureRequest().setFilterRect(r)))
    exp = sorted(x["oid"] for x in EVW if x["minx"] <= r.xMaximum() and x["maxx"] >= r.xMinimum()
                 and x["miny"] <= r.yMaximum() and x["maxy"] >= r.yMinimum())
    check("parallel %d: zoomed-in view == expected EVW features" % par, ids == exp, "%d vs %d" % (len(ids), len(exp)))
check("feature count (hybrid)", lyr.dataProvider().featureCount() == len(EVW), str(lyr.dataProvider().featureCount()))

# edited rows: Esri converts them in the same query (no local decoding, no per-row round trips)
B.set_parallel_degree(1)
SQL_LOG.clear()
feats = list(lyr.getFeatures())
evw_q = [q for q in SQL_LOG if '"BLDG_EVW" t' in q]
base_q = [q for q in SQL_LOG if '"BLDG" t' in q and "NOT IN (SELECT" in q]
check("edited part: unconditional sde.st_asbinary, POINTS blob not fetched",
      len(evw_q) == 1 and "THEN NULL ELSE sde.st_asbinary" not in evw_q[0]
      and "sde.st_asbinary(" in evw_q[0] and ".points" not in evw_q[0])
check("unedited part: two separate NOT IN anti-joins (A and D tables)",
      len(base_q) == 1 and base_q[0].count("NOT IN (SELECT") == 2 and "UNION ALL" not in base_q[0])
check("no per-row server fallback for edited rows",
      not any("= :k" in q for q in SQL_LOG), "%d fallback queries" % sum("= :k" in q for q in SQL_LOG))
# fast overview + hybrid: edited rows still placed by Esri
B.set_overview(True)
from qgis.core import QgsSimplifyMethod
req = QgsFeatureRequest()
sm = QgsSimplifyMethod()
sm.setMethodType(QgsSimplifyMethod.OptimizeForRendering)
sm.setTolerance(1e-7)
sm.setThreshold(1.0)
req.setSimplifyMethod(sm)
ov = {f.id(): f for f in lyr.getFeatures(req)}
check("overview + hybrid: edited buildings where Esri says",
      all(o in ov and abs(ov[o].geometry().boundingBox().xMinimum() - by_id[o]["minx"]) < 1e-9 for o in UPD))
B.set_overview(False)

# envelope safety net on the plain table layer too: a corrupt blob never ends up misplaced
base = QgsVectorLayer("stcfg='X' table=\"GIS\".\"BLDG\" (SHAPE) stcalcext='1'", "base", "stgeometry")
good = ROWS[100]
saved = good["points"]
good["points"] = blob([(good["minx"] + 3, good["miny"]), (good["minx"] + 3.0001, good["miny"]),
                       (good["minx"] + 3.0001, good["miny"] + 0.0001), (good["minx"] + 3, good["miny"])], [5.0] * 4)
good["numpts"] = 4
g = next(base.getFeatures(QgsFeatureRequest(good["oid"]))).geometry()
good["points"], good["numpts"] = saved, 5
check("corrupt blob in base table -> Esri conversion, correct place",
      abs(g.boundingBox().xMinimum() - good["minx"]) < 1e-9, g.boundingBox().toString(5))
# ---- edited shapes written with ANOTHER SRID (e.g. by an SQL/ETL process): Esri returns them in the other
# coordinate system -> far away ("in the sea") unless converted to the layer's SRID
srid_ids = list(range(N + 100, N + 106))
for i, oid in enumerate(srid_ids):
    r0 = ROWS[i * 11 + 3]
    x, y, sz = r0["minx"] + 0.0002, r0["miny"] + 0.0002, 0.00008
    far = make(oid, x + 40.0, y - 20.0, sz)          # as stored: other SRID, other coordinates
    far.update(srid=999, wkb_t=make(oid, x, y, sz)["wkb"], true_box=(x, y, x + sz, y + sz))
    EVW.append(far)
# an edited shape whose Esri WKB disagrees with Esri's own envelope (never trust it)
bad_id = N + 200
r0 = ROWS[50]
badrow = make(bad_id, r0["minx"] + 0.0003, r0["miny"] + 0.0001, 0.00008)
badrow["wkb"] = make(bad_id, r0["minx"] - 30.0, r0["miny"], 0.00008)["wkb"]
EVW.append(badrow)
CHANGED.update(srid_ids + [bad_id])
B.set_overview(False)
uri = "stcfg='X' table=\"GIS\".\"BLDG\" (SHAPE) stcalcext='1' stevw='1'"
for par in (1, 4):
    B.set_parallel_degree(par)
    LOG.clear()
    P.BAD_SHAPES.clear()
    l2 = QgsVectorLayer(uri, "evw2", "stgeometry")
    fs = {f.id(): f for f in l2.getFeatures()}
    ok_srid = all(o in fs and fs[o].hasGeometry()
                  and abs(fs[o].geometry().boundingBox().xMinimum() - EVW[-7 + srid_ids.index(o)]["true_box"][0]) < 1e-9
                  for o in srid_ids)
    check("parallel %d: edited shapes with another SRID converted to the layer's (not in the sea)" % par,
          ok_srid and any("another SRID" in l for l in LOG), "%s" % [l for l in LOG if "SRID" in l][:1])
    check("parallel %d: shape not matching Esri's envelope is not drawn, and reported" % par,
          bad_id in fs and not fs[bad_id].hasGeometry() and P.BAD_SHAPES.get("GIS.BLDG", 0) >= 1
          and any("not drawn" in l for l in LOG))
    check("parallel %d: every other feature still exact" % par,
          len(fs) == len(EVW) and all(fs[o].hasGeometry() for o in fs if o != bad_id))
TRANSFORM_FAILS[0] = True
LOG.clear()
B.set_parallel_degree(1)
l3 = QgsVectorLayer(uri, "evw3", "stgeometry")
fs = {f.id(): f for f in l3.getFeatures()}
check("st_transform not available: other-SRID shapes are not drawn (never misplaced), others fine",
      all(o in fs and not fs[o].hasGeometry() for o in srid_ids)
      and all(fs[o].hasGeometry() for o in fs if o not in srid_ids and o != bad_id)
      and any("NOT drawn" in l or "not drawn" in l for l in LOG), str([l for l in LOG if "SRID" in l][:1])[:200])
TRANSFORM_FAILS[0] = False


def placed(fs, skip=()):
    """every feature drawn where Esri says (other-SRID rows: at their converted place)"""
    want = {r["oid"]: r.get("true_box", (r["minx"],)) for r in EVW}
    return [o for o, f in fs.items() if o not in skip and f.hasGeometry()
            and abs(f.geometry().boundingBox().xMinimum() - want[o][0]) > 1e-9]


# ---- the same protection without the local decoder (big tables where it could not be verified)
B.set_decoder_pref("server")
for par in (1, 4):
    B.set_parallel_degree(par)
    LOG.clear()
    P.BAD_SHAPES.clear()
    l4 = QgsVectorLayer(uri, "evw4", "stgeometry")
    fs = {f.id(): f for f in l4.getFeatures()}
    check("no local decoder, parallel %d: other-SRID edits converted, none in the sea" % par,
          all(o in fs and fs[o].hasGeometry() for o in srid_ids) and not placed(fs) and len(fs) == len(EVW),
          "%d misplaced" % len(placed(fs)))
    check("no local decoder, parallel %d: shape not matching Esri's envelope not drawn" % par,
          not fs[bad_id].hasGeometry() and P.BAD_SHAPES.get("GIS.BLDG", 0) >= 1
          and all(fs[o].hasGeometry() for o in fs if o != bad_id))
B.set_overview(True)
B.set_parallel_degree(1)
ov = {f.id(): f for f in l4.getFeatures(req)}
check("no local decoder + overview: edited buildings where Esri says", not placed(ov, (bad_id,)) and
      all(o in ov for o in srid_ids))
B.set_overview(False)
B.set_decoder_pref("auto")

# ---- versioned view read directly (delta tables not visible to this user): other-SRID shapes never misplaced
_q_vis = FakeConn.query


def _no_delta(self, sql, params=None, arraysize=1000):
    u = " ".join(sql.split()).upper()
    if "FROM ALL_TABLES" in u and "TABLE_NAME IN" in u:
        return FakeRows(["TABLE_NAME"], [])
    return _q_vis(self, sql, params, arraysize)


FakeConn.query = _no_delta
for dec in ("auto", "server"):
    for par in (1, 4):
        B.set_decoder_pref(dec)
        B.set_parallel_degree(par)
        LOG.clear()
        l5 = QgsVectorLayer(uri, "evw5", "stgeometry")
        SQL_LOG.clear()
        fs = {f.id(): f for f in l5.getFeatures()}
        direct = any("read directly" in l for l in LOG) and not any("NOT IN (SELECT" in q for q in SQL_LOG)
        check("EVW read directly (%s, parallel %d): other-SRID shapes not drawn, all others in place"
              % ("local decoder" if dec == "auto" else "no local decoder", par),
              direct and len(fs) == len(EVW) and all(not fs[o].hasGeometry() for o in srid_ids)
              and not placed(fs) and all(fs[o].hasGeometry() for o in fs if o not in srid_ids and o != bad_id),
              "direct %s, %d misplaced" % (direct, len(placed(fs))))
B.set_overview(True)
ov = {f.id(): f for f in l5.getFeatures(req)}
check("EVW read directly + overview: nothing in the sea", not placed(ov) and all(
    not ov[o].hasGeometry() for o in srid_ids if o in ov))
B.set_overview(False)
FakeConn.query = _q_vis
B.set_decoder_pref("auto")
B.set_parallel_degree(1)
# Run tests: placement of EDITED features + the short EVW code
import src.selftest as ST
from qgis.core import QgsDataSourceUri
out = ST.run(QgsDataSourceUri("stcfg='X'"), "GIS", "BLDG", "SHAPE")
by = {c: (st, m) for st, c, m in out}
code = by.get("EVW code", ("", ""))[1]
check("Run tests: edited features checked, other-SRID converted, unusable shape reported",
      by.get("Versioned view placement", ("",))[0] == "WARNING"
      and "O=6:T" in code and "P=0" in code and "X=0" in code and "G=1" in code and "B=1" in code
      and "R=999x6" in code, "%s | %s" % (by.get("Versioned view placement"), code))
print("\n%d/%d passed" % (sum(res), len(res)))
app.exitQgis()
