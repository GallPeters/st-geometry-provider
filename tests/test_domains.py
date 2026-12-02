"""Esri coded-value domains + subtypes -> <FIELD>_DESC fields (A) and Value Maps (B), in real QGIS."""
import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
src = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "test_integration.py"), encoding="utf-8").read()
src = src.replace("app = QgsApplication([], False)", "app = QgsApplication([], True)")
exec(src.split("# ------------------------------------------------------------------ tests")[0])
from qgis.core import QgsFeatureRequest, QgsRectangle, QgsDataSourceUri
from qgis.PyQt.QtWidgets import QTreeWidgetItem

NS = ('xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" xmlns:xs="http://www.w3.org/2001/XMLSchema" '
      'xmlns:typens="http://www.esri.com/schemas/ArcGIS/10.8"')


def coded_domain(name, ftype, xs_type, codes):
    cv = "".join('<CodedValue xsi:type="typens:CodedValue"><Name>%s</Name><Code xsi:type="xs:%s">%s</Code></CodedValue>'
                 % (d, xs_type, c) for c, d in codes)
    return ('<?xml version="1.0" encoding="UTF-8"?><typens:GPCodedValueDomain2 %s xsi:type="typens:GPCodedValueDomain2">'
            '<DomainName>%s</DomainName><FieldType>%s</FieldType><MergePolicy>esriMPTDefaultValue</MergePolicy>'
            '<SplitPolicy>esriSPTDuplicate</SplitPolicy><Description></Description><Owner>GIS</Owner>'
            '<CodedValues xsi:type="typens:ArrayOfCodedValue">%s</CodedValues></typens:GPCodedValueDomain2>'
            % (NS, name, ftype, cv))


# the hard case: the SAME codes mean different things per subtype
DOMAINS = {
    "LU_Res": coded_domain("LU_Res", "esriFieldTypeSmallInteger", "short", [(i, "Res-%d" % i) for i in range(4)]),
    "LU_Com": coded_domain("LU_Com", "esriFieldTypeSmallInteger", "short", [(i, "Com-%d" % i) for i in range(4)]),
    "LU_Default": coded_domain("LU_Default", "esriFieldTypeSmallInteger", "short", [(i, "Gen-%d" % i) for i in range(4)]),
    "ZoneDom": coded_domain("ZoneDom", "esriFieldTypeString", "string", [(z, "Zone %s" % z) for z in "ABC"]),
}


def fi(name, dom=None):
    return ('<GPFieldInfoEx xsi:type="typens:GPFieldInfoEx"><Name>%s</Name>%s<IsNullable>true</IsNullable></GPFieldInfoEx>'
            % (name, "<DomainName>%s</DomainName>" % dom if dom else ""))


def st(code, name, infos):
    sfi = "".join('<SubtypeFieldInfo xsi:type="typens:SubtypeFieldInfo"><FieldName>%s</FieldName>'
                  '<DomainName>%s</DomainName></SubtypeFieldInfo>' % (f, d) for f, d in infos)
    return ('<Subtype xsi:type="typens:Subtype"><SubtypeName>%s</SubtypeName><SubtypeCode>%d</SubtypeCode>'
            '<FieldInfos xsi:type="typens:ArrayOfSubtypeFieldInfo">%s</FieldInfos></Subtype>' % (name, code, sfi))


FC_XML = ('<?xml version="1.0" encoding="UTF-8"?><typens:DEFeatureClassInfo %s xsi:type="typens:DEFeatureClassInfo">'
          '<CatalogPath>\\GIS.BLDG</CatalogPath><Name>GIS.BLDG</Name><HasOID>true</HasOID><OIDFieldName>OBJECTID</OIDFieldName>'
          '<GPFieldInfoExs xsi:type="typens:ArrayOfGPFieldInfoEx">%s</GPFieldInfoExs>'
          '<SubtypeFieldName>SUBTYPE</SubtypeFieldName><DefaultSubtypeCode>1</DefaultSubtypeCode>'
          '<Subtypes xsi:type="typens:ArrayOfSubtype">%s</Subtypes><ShapeType>esriGeometryPolygon</ShapeType>'
          '</typens:DEFeatureClassInfo>'
          % (NS, fi("OBJECTID") + fi("NAME") + fi("SUBTYPE") + fi("LANDUSE", "LU_Default") + fi("ZONE", "ZoneDom"),
             st(1, "Residential", [("LANDUSE", "LU_Res"), ("ZONE", "ZoneDom")])
             + st(2, "Commercial", [("LANDUSE", "LU_Com"), ("ZONE", "ZoneDom")])
             + st(3, "Industrial", [("ZONE", "ZoneDom")])))          # subtype 3: no LANDUSE domain -> default

for r in ROWS:
    r["subtype"] = r["oid"] % 3 + 1
    r["landuse"] = None if r["oid"] % 13 == 0 else r["oid"] % 4
    r["zone"] = "ABC"[r["oid"] % 3]

GDB_ITEMS_MISSING = False      # simulate "no SDE.GDB_ITEMS / no privilege"
FC_FOUND_BY = "physical"       # physical | name | like : how the feature class is stored in GDB_ITEMS
_orig_query = FakeConn.query


def query(self, sql, params=None, arraysize=1000):
    u = " ".join(sql.split()).upper()
    if "FROM ALL_TAB_COLUMNS" in u and "ST_GEOMETRY'" not in u:
        r = _orig_query(self, sql, params, arraysize)
        return FakeRows([], list(r) + [("SUBTYPE", "NUMBER", 5, 0), ("LANDUSE", "NUMBER", 5, 0), ("ZONE", "NVARCHAR2", None, None)])
    if "SDE.GDB_ITEMS" in u and "COUNT(*)" in u:
        if GDB_ITEMS_MISSING:
            raise RuntimeError("ORA-00942: table or view does not exist")
        return FakeRows(["C"], [(1,)])
    if "SDE.GDB_ITEMS" in u and "I.NAME = :N" in u:                     # re-read of one item another way
        SQL_LOG.append(sql)
        return FakeRows(["D"], [(FC_XML.encode("utf-8") if "AS BLOB" in u else FC_XML[:900],)])
    if "SDE.GDB_ITEMS" in u and "ROWNUM <= 50" in u:                    # broad search (anything mentioning BLDG)
        SQL_LOG.append(sql)
        rows = []
        if FC_FOUND_BY == "bare_other_owner":
            rows = [("A.BLDG", FC_XML, None, None, "Feature Class"), ("B.BLDG", FC_XML, None, None, "Feature Class")]
        elif FC_FOUND_BY == "path":                                       # only PATH names the table
            rows = [("Buildings (alias)", FC_XML, None, "\DS\GIS.BLDG", "Feature Class"),
                    ("GIS.BLDG_OLD", FC_XML, "GIS.BLDG_OLD", "\GIS.BLDG_OLD", "Feature Class"),
                    ("BLDG_KIND", next(iter(DOMAINS.values())), None, None, "Coded Value Domain")]
        return FakeRows([], rows)
    if "SDE.GDB_ITEMS" in u and ("PHYSICALNAME" in u or re.search(r"UPPER\(I\.NAME\) (=|LIKE) :(PN|T)\b", u)):
        SQL_LOG.append(sql)
        p = params or {}
        if "PHYSICALNAME" in u and FC_FOUND_BY.startswith("bare"):
            raise RuntimeError('ORA-00904: "I"."PHYSICALNAME": invalid identifier')   # older geodatabase
        v = p.get("pn") or p.get("t")
        how = "physical" if "PHYSICALNAME" in u else ("like" if "LIKE" in u else "name")
        stored = {"physical": ("physical", "GIS.BLDG"), "name": ("name", "GIS.BLDG"), "like": ("like", "%.GIS.BLDG"),
                  "bare": ("name", "BLDG")}.get(FC_FOUND_BY)
        hit = stored is not None and stored == (how, v)
        rows = [("DB1.GIS.BLDG" if how == "like" else v, FC_XML)] if hit else []
        if FC_FOUND_BY == "truncated" and how == "physical" and v == "GIS.BLDG":
            rows = [("GIS.BLDG", FC_XML[:900])]               # cut off by the driver / character set
        return FakeRows(["N", "D"], rows)
    if "SDE.GDB_ITEMS" in u and "UPPER(I.NAME) IN" in u:
        SQL_LOG.append(sql)
        wanted = set(v for v in (params or {}).values())
        return FakeRows(["N", "D"], [(n, DOMAINS[n]) for n in DOMAINS if n.upper() in wanted])
    return _orig_query(self, sql, params, arraysize)


FakeConn.query = query
_orig_val = FakeConn._val


def _val(self, c, r):
    for col, key in (('"SUBTYPE"', "subtype"), ('"LANDUSE"', "landuse"), ('"ZONE"', "zone")):
        if c.endswith(col):
            return r[key]
    return _orig_val(self, c, r)


FakeConn._val = _val
res = []


def check(n, c, i=""):
    res.append(c)
    print("%-64s %s %s" % (n, "PASS" if c else "FAIL", i))


P.register_provider()
B.set_parallel_degree(1)
B.set_overview(False)
uri = "stcfg='X' table=\"GIS\".\"BLDG\" (SHAPE) stcalcext='1' stdomains='1' stdesc='1'"
lyr = QgsVectorLayer(uri, "dom", "stgeometry")
names = [f.name() for f in lyr.fields()]
check("description fields added, raw fields kept", lyr.isValid() and names[-3:] == ["SUBTYPE_DESC", "LANDUSE_DESC", "ZONE_DESC"]
      and "LANDUSE" in names, str(names))
SUB = {1: "Residential", 2: "Commercial", 3: "Industrial"}
PFX = {1: "Res", 2: "Com", 3: "Gen"}


def exp_lu(r):
    return None if r["landuse"] is None else "%s-%d" % (PFX[r["subtype"]], r["landuse"])


feats = {f.id(): f for f in lyr.getFeatures()}
bad = [o for o, f in feats.items()
       if f["LANDUSE_DESC"] != exp_lu(ROWS[o - 1]) or f["SUBTYPE_DESC"] != SUB[ROWS[o - 1]["subtype"]]
       or f["ZONE_DESC"] != "Zone %s" % ROWS[o - 1]["zone"]]
check("same codes, different domain per subtype -> correct description", not bad, "%d wrong e.g. %s" % (len(bad), bad[:3]))
f1, f2, f3 = feats[3], feats[1], feats[2]            # subtypes 1, 2, 3 with LANDUSE 3, 1, 2
check("examples: code per subtype", (f1["LANDUSE_DESC"], f2["LANDUSE_DESC"], f3["LANDUSE_DESC"]) == ("Res-3", "Com-1", "Gen-2"),
      str((f1["LANDUSE_DESC"], f2["LANDUSE_DESC"], f3["LANDUSE_DESC"])))
check("NULL code -> NULL description", feats[13]["LANDUSE_DESC"] is None)
check("raw values unchanged", f1["LANDUSE"] == 3 and f1["SUBTYPE"] == 1 and f1["ZONE"] == "A")

# only a description field requested: its raw + subtype columns are fetched automatically
i_lu = lyr.fields().indexOf("LANDUSE_DESC")
fs = list(lyr.getFeatures(QgsFeatureRequest().setSubsetOfAttributes([i_lu]).setFlags(Qgis.FeatureRequestFlag.NoGeometry)))
check("subset request of a description field", all(f["LANDUSE_DESC"] == exp_lu(ROWS[f.id() - 1]) for f in fs) and len(fs) == N)
fs = list(lyr.getFeatures(QgsFeatureRequest().setFilterExpression("\"LANDUSE_DESC\" = 'Com-2'")))
check("filter on a description field", sorted(f.id() for f in fs) == sorted(r["oid"] for r in ROWS if exp_lu(r) == "Com-2"),
      "%d features" % len(fs))
check("unique values of a description field", lyr.uniqueValues(i_lu) >= {"Res-0", "Com-3", "Gen-1"})
B.set_parallel_degree(4)
r = QgsRectangle(ROWS[0]["minx"] - 0.02, ROWS[0]["miny"] - 0.02, ROWS[0]["minx"] + 0.02, ROWS[0]["miny"] + 0.02)
fs = list(lyr.getFeatures(QgsFeatureRequest().setFilterRect(r)))
check("descriptions with parallel strips", fs and all(f["LANDUSE_DESC"] == exp_lu(ROWS[f.id() - 1]) for f in fs), "%d" % len(fs))
B.set_parallel_degree(1)

# B: value maps through the dialog
import src.dialog as DL
DL.show_text = lambda *a: None
dlg = DL.AddLayerDialog(None)
item = QTreeWidgetItem(["GIS", "BLDG", "SHAPE", str(N)])
dlg.tree.addTopLevelItem(item)
lay = dlg._make_layer(item)
ws = {f.name(): lay.editorWidgetSetup(lay.fields().indexOf(f.name())) for f in lay.fields()}
check("value map on the subtype field", ws["SUBTYPE"].type() == "ValueMap"
      and {"Commercial": 2} in ws["SUBTYPE"].config()["map"], str(ws["SUBTYPE"].config())[:80])
check("value map on a field with one domain for all subtypes", ws["ZONE"].type() == "ValueMap"
      and {"Zone B": "B"} in ws["ZONE"].config()["map"])
check("domain differing per subtype: value map shows every meaning ('Gen-1 / Res-1 / Com-1')",
      ws["LANDUSE"].type() == "ValueMap" and {"Gen-1 / Res-1 / Com-1": 1} in ws["LANDUSE"].config()["map"],
      str(ws["LANDUSE"].config())[:120])
check("dialog default: descriptions instead of codes, no extra _DESC fields",
      not any(f.name().endswith("_DESC") for f in lay.fields()))
check("layer without the option has no description fields",
      not any(n.endswith("_DESC") for n in [f.name() for f in QgsVectorLayer(uri.replace(" stdomains='1'", ""), "x", "stgeometry").fields()]))
from src.valuemaps import apply_value_maps
from src import domains as DOMMOD
plain = QgsVectorLayer(uri.replace(" stdomains='1'", ""), "plain", "stgeometry")
check("layer without the option gets no value maps (same table loaded with it)",
      apply_value_maps(plain) == 0 and plain.editorWidgetSetup(plain.fields().indexOf("SUBTYPE")).type() != "ValueMap")
# one domain for some subtypes only, no default: codes of the other subtypes have no description -> no value map
only1 = DOMMOD.build([("SUBTYPE", "int"), ("LANDUSE", "int")], {}, "SUBTYPE", {"1": "A", "2": "B"},
                     {("1", "LANDUSE"): "LU_R"}, {"LU_R": {"0": "Res-0"}})
lu1 = [d for d in only1 if d.name == "LANDUSE_DESC"][0]
check("domain on some subtypes only -> _DESC exact, value map marked not exact",
      not lu1.exact and lu1.valuemap == [("Res-0", 0)] and lu1.fn(0, 1) == "Res-0" and lu1.fn(0, 2) is None)
# tolerant parser: alternative layout - <Field> elements, DomainName nested in <Domain>, coded values inline
from src import domains as DOMMOD
ALT = ('<?xml version="1.0"?><esri:DEFeatureClassInfo xmlns:esri="http://www.esri.com/schemas/ArcGIS/10.1" '
       'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"><Fields><FieldArray>'
       '<Field><Name>LANDUSE</Name><Type>esriFieldTypeSmallInteger</Type><Domain xsi:type="esri:CodedValueDomain">'
       '<DomainName>LU_X</DomainName><CodedValues><CodedValue><Name>Gen-0</Name><Code>0</Code></CodedValue>'
       '<CodedValue><Name>Gen-1</Name><Code>1</Code></CodedValue></CodedValues></Domain></Field>'
       '<Field><Name>SUBTYPE</Name></Field></FieldArray></Fields>'
       '<SubtypeFieldName>SUBTYPE</SubtypeFieldName><Subtypes>'
       '<Subtype><SubtypeName>Residential</SubtypeName><SubtypeCode>1</SubtypeCode><FieldInfos>'
       '<SubtypeFieldInfo><FieldName>LANDUSE</FieldName><Domain><DomainName>LU_R</DomainName><CodedValues>'
       '<CodedValue><Name>Res-0</Name><Code>0</Code></CodedValue><CodedValue><Name>Res-1</Name><Code>1</Code></CodedValue>'
       '</CodedValues></Domain></SubtypeFieldInfo></FieldInfos></Subtype>'
       '<Subtype><SubtypeName>Commercial</SubtypeName><SubtypeCode>2</SubtypeCode></Subtype>'
       '</Subtypes></esri:DEFeatureClassInfo>')
inline = {}
fd, sf, sts, sd = DOMMOD.parse_feature_class(ALT, inline)
descs = DOMMOD.build([("SUBTYPE", "int"), ("LANDUSE", "int")], fd, sf, sts, sd, inline)
lu = [d for d in descs if d.name == "LANDUSE_DESC"][0]
check("alternative XML layout (Field / nested Domain / inline codes) parsed",
      fd == {"LANDUSE": "LU_X"} and sf == "SUBTYPE" and sd == {("1", "LANDUSE"): "LU_R"} and set(inline) == {"LU_X", "LU_R"},
      str((fd, sf, sd, sorted(inline))))
check("alternative layout: per-subtype descriptions",
      (lu.fn(1, 1), lu.fn(1, 2), lu.fn(0, 1.0), lu.fn(None, 1)) == ("Res-1", "Gen-1", "Res-0", None),
      str((lu.fn(1, 1), lu.fn(1, 2), lu.fn(0, 1.0))))
# XML that the strict parser refuses: repaired, and the same result as the clean XML
ref = DOMMOD.parse_feature_class(FC_XML)
no_ns = FC_XML.replace(NS, "")                                   # prefixes used but never declared
root, note = DOMMOD.parse_xml(no_ns)
check("undeclared namespace prefixes -> repaired, same domains/subtypes",
      "prefixes ignored" in note and DOMMOD.parse_feature_class(no_ns) == ref, note)
dirty = FC_XML.replace("<HasOID>true", "<HasOID>t\x01rue & co") + "\x00\x00\x00"
root, note = DOMMOD.parse_xml(dirty)
check("control characters, unescaped & and NUL padding -> repaired, same result",
      note.startswith("repaired") and DOMMOD.parse_feature_class(dirty) == ref, note)
soup = FC_XML.replace(NS, "").replace("<HasOID>true</HasOID>", "<HasOID>true&nbsp;</HasOid><Junk>")
root, note = DOMMOD.parse_xml(soup)
check("not well-formed (bad entity, mismatched/unclosed tags, no prefixes) -> read tag by tag, same result",
      "tag by tag" in note and DOMMOD.parse_feature_class(soup) == ref, note)
dom_soup = next(iter(DOMAINS.values())).replace("</Name>", "&nbsp;</Name>", 1)
check("domain item read tag by tag gives its coded values",
      DOMMOD.parse_domain(dom_soup) is not None and len(DOMMOD.parse_domain(dom_soup)) >= 2)
# ---- ArcSDE XML storage: GDB_ITEMS.DEFINITION holds document IDs, documents in SDE.SDE_XML_DOC<n>
import zlib
ARC = {"on": False, "mapped": True, "zlib": True}
DOCS = {}
_prev_q = FakeConn.query


def _to_id(v):
    if isinstance(v, bytes):
        v = v.decode("utf-8")
    if isinstance(v, str) and v.lstrip().startswith("<"):
        for k, x in DOCS.items():
            if x == v:
                return k
        k = 10000 + len(DOCS)
        DOCS[k] = v
        return k
    return v


def q_arc(self, sql, params=None, arraysize=1000):
    if not ARC["on"]:
        return _prev_q(self, sql, params, arraysize)
    u = " ".join(sql.split()).upper()
    if "SDE.GDB_ITEMS" in u and "LIKE :C" in u and "ROWNUM" not in u:       # code line: items mentioning BLDG
        return FakeRows([], [("GIS.BLDG", "GIS.BLDG", "\\GIS.BLDG"), ("GIS.BLDG_OLD", None, None)])
    if "SDE.SDE_XML_COLUMNS" in u:
        if ARC["mapped"]:
            return FakeRows(["C"], [(5,)])
        raise RuntimeError("ORA-00942: table or view does not exist")
    if "FROM ALL_TABLES" in u and "SDE\\_XML\\_DOC" in u:
        return FakeRows(["T"], [("SDE_XML_DOC4",), ("SDE_XML_DOC5",)])     # DOC4: another column's documents
    if "FROM ALL_TAB_COLUMNS" in u and "OWNER = 'SDE'" in u:
        return FakeRows([], [("SDE_XML_ID", "NUMBER"), ("XML_DOC", "BLOB")])
    m = re.search(r'FROM SDE\."(SDE_XML_DOC\d+)"', sql)
    if m:
        SQL_LOG.append(sql)
        x = DOCS.get(params["i"]) if m.group(1) == "SDE_XML_DOC5" else "<Documentation><Text>other</Text></Documentation>"
        if x is None:
            return FakeRows([], [])
        b = x.encode("utf-8")
        return FakeRows([], [(zlib.compress(b) if ARC["zlib"] else b,)])
    if "SDE.GDB_ITEMS" in u and ("XMLSERIALIZE" in u or "GETCLOBVAL" in u or "DBMS_LOB" in u):
        raise RuntimeError("ORA-00932: inconsistent datatypes: expected - got NUMBER")
    r = _prev_q(self, sql, params, arraysize)
    if "SDE.GDB_ITEMS" in u and "I.DEFINITION" in u:
        return FakeRows(r.names, [tuple(_to_id(c) for c in row) for row in r])
    return r


FakeConn.query = q_arc
from src import xmldiag as XD
for mapped, packed in ((True, True), (False, False)):
    ARC.update(on=True, mapped=mapped, zlib=packed)
    DOMMOD._CACHE.clear()
    DOMMOD._EXPR_OK[0] = None
    al = QgsVectorLayer(uri, "arc", "stgeometry")
    fa = {f.id(): f for f in al.getFeatures()}
    tr = " ".join(DOMMOD.DIAG.get("GIS.BLDG", {}).get("trace", []))
    check("ArcSDE XML storage (%s, %s): document IDs resolved, descriptions exact"
          % ("registered" if mapped else "unregistered + decoy table", "zlib" if packed else "plain"),
          al.isValid() and len(fa) == N and "document IDs" in tr
          and all(f["LANDUSE_DESC"] == exp_lu(ROWS[o - 1]) and f["SUBTYPE_DESC"] == SUB[ROWS[o - 1]["subtype"]]
                  for o, f in fa.items()), tr[:300])
    conn = B.get_backend(QgsDataSourceUri(uri)).acquire()
    line = XD.code_line(conn, "oracledb-thin", "GIS", "BLDG",
                        [("OBJECTID", "int64"), ("NAME", "string"), ("HEIGHT", "double"), ("CREATED", "datetime"),
                         ("SUBTYPE", "int"), ("LANDUSE", "int"), ("ZONE", "string")], "1.6")
    want = "X=1m" if mapped else "X=2u"
    check("code line (%s): '6i' and the document read" % want,
          " 1e " in line and "6i" in line and (want + ("z" if packed else "p")) in line and "L=3 F=2 S=3 K=4/4" in line, line)
import struct
_big = ("<DEFeatureClassInfo>" + "<GPFieldInfoEx><Name>F%d</Name></GPFieldInfoEx>" * 4000 + "</DEFeatureClassInfo>")
_big = (_big % tuple(range(4000))).encode("utf-8")
_raw_def = zlib.compressobj(9, zlib.DEFLATED, -15)
_raw_def = _raw_def.compress(_big) + _raw_def.flush()
_cases = {
    "zlib": zlib.compress(_big),
    "zlib after a 4-byte length header": struct.pack("<I", len(_big)) + zlib.compress(_big),
    "zlib in 3 pieces with length headers": b"".join(struct.pack("<I", len(p)) + zlib.compress(p)
                                                     for p in (_big[:30000], _big[30000:60000], _big[60000:])),
    "raw deflate": _raw_def,
    "gzip after 8 bytes": b"\x00" * 8 + __import__("gzip").compress(_big),
}
for nm, blob in _cases.items():
    x, how = DOMMOD._unpack(blob)
    check("SDE_XML document unpacked exactly: %s" % nm, x == _big, how)
x, how = DOMMOD._unpack(bytes(c for c in range(7, 250) if c != 0x3C) * 3)
check("unknown document format is not 'decoded' into garbage; header reported", "unknown format" in how
      and "0708090a0b0c0d0e" in how, how)
ARC["on"] = False
DOMMOD._CACHE.clear()
DOMMOD._EXPR_OK[0] = None
# ---- query builder (Filter...): values listed as "code - description", a double click inserts the code
from src import querybuilder as QB
from qgis.gui import QgsGui
from qgis.PyQt.QtWidgets import QListView, QPushButton
QB.register()
qlay = QgsVectorLayer(uri.replace(" stdesc='1'", ""), "qb", "stgeometry")
dlg = QgsGui.subsetStringEditorProviderRegistry().createDialog(qlay)
views = {w.objectName(): w for w in dlg.findChildren(QListView)}
fv, vv = views["lstFields"], views["lstValues"]
btn_all = next(b for b in dlg.findChildren(QPushButton) if b.objectName() == "btnGetAllValues")


def qb_values(field):
    m = fv.model()
    row = next(r for r in range(m.rowCount()) if m.index(r, 0).data() == field)
    fv.setCurrentIndex(m.index(row, 0))
    fv.clicked.emit(m.index(row, 0))
    btn_all.click()
    vm = vv.model()
    return [vm.index(i, 0).data() for i in range(vm.rowCount())], vm


def qb_insert(vm, start):
    i = next(i for i in range(vm.rowCount()) if str(vm.index(i, 0).data()).startswith(start))
    before = dlg.sql()
    vv.doubleClicked.emit(vm.index(i, 0))
    return dlg.sql()[len(before):]


vals, vm = qb_values("SUBTYPE")
check("query builder: subtype values as 'code - description'", "2 - Commercial" in vals and "1 - Residential" in vals, str(vals))
check("query builder: double click inserts the code only", qb_insert(vm, "2 - ").strip() == "2", repr(dlg.sql()))
vals, vm = qb_values("ZONE")
check("query builder: text codes too ('A - Zone A' inserts 'A')", "A - Zone A" in vals and qb_insert(vm, "A - ").strip() == "'A'",
      "%s %r" % (vals, dlg.sql()))
vals, vm = qb_values("LANDUSE")
check("query builder: code with a meaning per subtype lists them all", "1 - Gen-1 / Res-1 / Com-1" in vals, str(vals))
vals, vm = qb_values("NAME")
check("query builder: fields without a domain unchanged", vals and not any(" - " in str(v) for v in vals[:5]), str(vals[:3]))
try:
    DOMMOD.parse_xml(FC_XML[:900])
    msg = ""
except ValueError as e:
    msg = str(e)
check("cut-off XML -> error with line/column, the text around it and 'cut off'",
      "line 1, column" in msg and "near ..." in msg and "cut off" in msg, msg[:160])

# ---- Scheme tab: feature classes / domains of the geodatabase, fields x subtypes grid, domain values
RANGE_XML = ('<typens:RangeDomain %s xsi:type="typens:RangeDomain"><DomainName>HeightRange</DomainName>'
             '<FieldType>esriFieldTypeDouble</FieldType><Description>Building height</Description>'
             '<MaxValue>300</MaxValue><MinValue>0</MinValue></typens:RangeDomain>' % NS)
SCH = {"itemtypes": True, "rel": True}
_q_before_scheme = FakeConn.query
# another schema's feature class and the domain only it uses: not in 'List tables' (schemas in connections.json)
ROAD_DOM = coded_domain("RoadDom", "esriFieldTypeSmallInteger", "short", [(1, "Highway")])
# which datasets use which domains (SDE.GDB_ITEMRELATIONSHIPS 'DomainInDataset'; both directions occur)
USES = [("LU_Res", "GIS.BLDG"), ("LU_Com", "GIS.BLDG"), ("LU_Default", "GIS.BLDG"), ("ZoneDom", "GIS.BLDG"),
        ("HeightRange", "GIS.BLDG"), ("RoadDom", "OTHER.ROADS")]


def q_scheme(self, sql, params=None, arraysize=1000):
    u = " ".join(sql.split()).upper()
    items = {"GIS.BLDG": FC_XML, "HeightRange": RANGE_XML, "OTHER.ROADS": FC_XML, "RoadDom": ROAD_DOM}
    items.update(DOMAINS)
    if "FROM ALL_TAB_COLUMNS" in u and "DATA_TYPE = 'ST_GEOMETRY'" in u:          # List tables
        return FakeRows([], [("GIS", "BLDG", "SHAPE", 3000), ("OTHER", "ROADS", "SHAPE", 10)])
    if "SDE.GDB_ITEMRELATIONSHIPS" in u:
        if not SCH["rel"]:
            raise RuntimeError("ORA-00942: table or view does not exist")
        return FakeRows([], [(d, None, t, t) if k % 2 else (t, t, d, None) for k, (d, t) in enumerate(USES)])
    if "SDE.GDB_ITEMTYPES" in u and " JOIN " in u:
        if not SCH["itemtypes"]:
            raise RuntimeError("ORA-00942: table or view does not exist")
        rows = ([("GIS.BLDG", "Feature Class"), ("OTHER.ROADS", "Feature Class"), ("HeightRange", "Range Domain"),
                 ("RoadDom", "Coded Value Domain")] + [(n, "Coded Value Domain") for n in DOMAINS] + [("Topo1", "Topology")])
        return FakeRows([], [(n, t, n.upper() if "." in n else None) for n, t in rows])
    if u.startswith("SELECT I.NAME, ") and "I.DEFINITION IS NOT NULL" in u:
        return FakeRows([], list(items.items()) + [("Topo1", "<TopologyInfo/>")])
    if u.startswith("SELECT I.NAME, ") and "WHERE I.NAME = :N" in u:
        n = (params or {}).get("n")
        return FakeRows([], [(n, items[n])] if n in items else [])
    return _q_before_scheme(self, sql, params, arraysize)


FakeConn.query = q_scheme
from src import schema as SCHM
from qgis.PyQt.QtCore import Qt


def sch_names():
    """{item: (folder, ArcGIS item type)}"""
    out = {}
    for i in range(sd.sch_items.topLevelItemCount()):
        g = sd.sch_items.topLevelItem(i)
        for k in range(g.childCount()):
            c = g.child(k)
            out[c.text(0)] = (g.text(0).split(" (")[0], c.data(0, Qt.ItemDataRole.UserRole))
    return out


from src import valuemaps as VM
VM.connect_project()
_load_cfg = B.load_config
B.load_config = lambda: {"X": {"name": "X", "schemas": ["gis"]}}
sd = DL.AddLayerDialog(None)
_ix = [i for i in range(sd.conn_combo.count()) if tuple(sd.conn_combo.itemData(i) or ()) == ("cfg", "X")]
if not _ix:
    sd.conn_combo.addItem("X   [connections.json]", ("cfg", "X"))
    _ix = [sd.conn_combo.count() - 1]
sd.conn_combo.setCurrentIndex(_ix[0])
sd.tabs.setCurrentIndex(sd.SCHEME_TAB)
names = sch_names()
check("Scheme: grouped as Feature Classes / Tables / Domains with ArcGIS item types (others left out)",
      names.get("GIS.BLDG") == ("Feature Classes", "Feature Class")
      and names.get("HeightRange") == ("Domains", "Range Domain")
      and names.get("LU_Res") == ("Domains", "Coded Value Domain") and "Topo1" not in names
      and sd.sch_items.topLevelItem(0).text(0) == "Feature Classes (1)" and sd.sch_items.headerItem().text(0) == "Geodatabase",
      str(names))
check("Scheme: only the tables 'List tables' shows (connections.json schemas) and the domains they use",
      "OTHER.ROADS" not in names and "RoadDom" not in names and len(names) == 6, str(sorted(names)))
B.load_config = lambda: {"X": {"name": "X"}}             # no "schemas": every schema
sd.load_scheme(force=True)
names = sch_names()
check("Scheme: connection without schemas -> every ST_GEOMETRY table and the domains they use",
      names.get("OTHER.ROADS") == ("Feature Classes", "Feature Class") and "RoadDom" in names and len(names) == 8,
      str(sorted(names)))
B.load_config = lambda: {"X": {"name": "X", "schemas": ["GIS"]}}
SCH["rel"] = False
sd.load_scheme(force=True)
names = sch_names()
check("Scheme: domain use not readable -> the listed tables and every domain",
      "OTHER.ROADS" not in names and "RoadDom" in names and "LU_Res" in names, str(sorted(names)))
SCH["rel"] = True
sd.load_scheme(force=True)


def open_item(name):
    for i in range(sd.sch_items.topLevelItemCount()):
        g = sd.sch_items.topLevelItem(i)
        for k in range(g.childCount()):
            if g.child(k).text(0) == name:
                sd.sch_items.setCurrentItem(g.child(k))
                return


def grid():
    g = sd.sch_grid
    heads = [g.horizontalHeaderItem(c).text() for c in range(g.columnCount())]
    rows = {g.verticalHeaderItem(r).text(): [g.item(r, c).text() if g.item(r, c) else "" for c in range(g.columnCount())]
            for r in range(g.rowCount())}
    return heads, rows


open_item("GIS.BLDG")
heads, rows = grid()
check("Scheme: fields = rows, subtypes = columns ('code - name', default subtype marked)",
      heads == ["1 - Residential (Default)", "2 - Commercial", "3 - Industrial"]
      and "Subtype Field: SUBTYPE" in sd.sch_title.text() and "Default Subtype: 1 - Residential" in sd.sch_title.text()
      and list(rows) == ["OBJECTID", "NAME", "SUBTYPE", "LANDUSE", "ZONE"], "%s %s" % (heads, list(rows)))
check("Scheme: cell = domain of the field in that subtype (default domain where the subtype has none)",
      rows["LANDUSE"] == ["LU_Res", "LU_Com", "LU_Default"] and rows["ZONE"] == ["ZoneDom"] * 3
      and rows["NAME"] == ["", "", ""] and rows["SUBTYPE"][0] == "(Subtype Field)", str(rows))
sd._sch_cell(3, 1)                                  # LANDUSE x Commercial
dg = sd.dom_grid
vals = [(dg.item(r, 0).text(), dg.item(r, 1).text()) for r in range(dg.rowCount())]
check("Scheme: clicking a domain lists its codes and descriptions",
      vals == [("0", "Com-0"), ("1", "Com-1"), ("2", "Com-2"), ("3", "Com-3")]
      and "Domain: LU_Com" in sd.dom_title.text() and "Domain Type: Coded Value Domain" in sd.dom_title.text()
      and "Field Type: Short Integer" in sd.dom_title.text() and "Split Policy: Duplicate" in sd.dom_title.text()
      and "Merge Policy: Default Value" in sd.dom_title.text()
      and [dg.horizontalHeaderItem(c).text() for c in range(2)] == ["Code", "Description"],
      "%s | %s" % (vals, sd.dom_title.text()))
open_item("HeightRange")
vals = [(dg.item(r, 0).text(), dg.item(r, 1).text()) for r in range(dg.rowCount())]
check("Scheme: range domain shows Minimum / Maximum Value", vals == [("Minimum Value", "0"), ("Maximum Value", "300")]
      and "Domain Type: Range Domain" in sd.dom_title.text() and "Description: Building height" in sd.dom_title.text()
      and "Field Type: Double" in sd.dom_title.text(), "%s %s" % (vals, sd.dom_title.text()))
open_item("LU_Res")
check("Scheme: a domain picked from the list shows its values", dg.rowCount() == 4 and dg.item(0, 1).text() == "Res-0")

_old_fc2 = FC_XML
FC_XML = FC_XML.replace("<SubtypeName>Industrial<", "<SubtypeName>Factories<")       # edited in ArcGIS
open_item("GIS.BLDG")
check("Scheme: cached while the project stays open", "3 - Industrial" in grid()[0])
sd.sch_search.setText("lu_")
vis = [sd.sch_items.topLevelItem(i) for i in range(sd.sch_items.topLevelItemCount())]
check("Scheme: search filters items, folders without matches hidden",
      [g.text(0).split(" (")[0] for g in vis if not g.isHidden()] == ["Domains"]
      and sum(1 for g in vis for k in range(g.childCount()) if not g.child(k).isHidden()) == 3)
sd.sch_search.setText("")
QgsProject.instance().clear()                       # a project is opened / closed
sd.tabs.setCurrentIndex(0)
sd.tabs.setCurrentIndex(sd.SCHEME_TAB)
open_item("GIS.BLDG")
check("Scheme: read again after a project is opened", "3 - Factories" in grid()[0], str(grid()[0]))
FC_XML = _old_fc2
SCH["itemtypes"] = False                            # no SDE.GDB_ITEMTYPES: kinds from the XML root element
sd.load_scheme(force=True)
names = sch_names()
check("Scheme without SDE.GDB_ITEMTYPES: item types told apart by the XML",
      names.get("GIS.BLDG") == ("Feature Classes", "Feature Class") and names.get("HeightRange") == ("Domains", "Range Domain")
      and names.get("ZoneDom") == ("Domains", "Coded Value Domain") and "Topo1" not in names, str(names))
check("Scheme without SDE.GDB_ITEMTYPES: still only the listed tables and their domains",
      "OTHER.ROADS" not in names and "RoadDom" not in names, str(sorted(names)))
SCH["itemtypes"] = True
FakeConn.query = _q_before_scheme
B.load_config = _load_cfg

# ---- live data: a saved project opened again shows the CURRENT domains/subtypes and data extent
import tempfile
from qgis.core import QgsProject, QgsApplication
from src import valuemaps as VM
VM.connect_project()
prj = QgsProject.instance()
prj.clear()
pl = QgsVectorLayer(uri.replace(" stdesc='1'", ""), "live", "stgeometry")
pl = QgsVectorLayer(pl.dataProvider().dataSourceUri(), "live", "stgeometry")   # as the Add dialog stores it
prj.addMapLayer(pl)
true_ext = pl.extent()
check("exact extent stored in the layer source", "stext=" in pl.source(), pl.source()[-80:])
path = os.path.join(tempfile.mkdtemp(), "live.qgz")
stale = QgsDataSourceUri(pl.source())
stale.removeParam("stext")
stale.setParam("stext", "%r,%r,%r,%r" % (true_ext.xMinimum(), true_ext.yMinimum(),
                                         true_ext.xMinimum() + 0.001, true_ext.yMinimum() + 0.001))
pl.setDataSource(stale.uri(False), pl.name(), "stgeometry")   # as if the data grew after the project was saved
prj.write(path)
prj.clear()
_old_fc = FC_XML
FC_XML = FC_XML.replace("<SubtypeName>Commercial<", "<SubtypeName>Retail<")      # edited in ArcGIS meanwhile
DOMMOD._XML_CACHE.clear()
SQL_LOG.clear()
prj.read(path)
rl = prj.mapLayersByName("live")[0]
m = rl.editorWidgetSetup(rl.fields().indexOf("SUBTYPE")).config().get("map", [])
check("project opened again: subtype renamed in SDE -> new description shown", {"Retail": 2} in m
      and {"Commercial": 2} not in m, str(m)[:120])
import time as _t
t0 = _t.time()
while _t.time() - t0 < 10 and rl.extent() != true_ext:
    QgsApplication.processEvents()
    _t.sleep(0.02)
check("project opened again: stale stored extent refreshed in the background", rl.extent() == true_ext,
      "%s vs %s" % (rl.extent().toString(4), true_ext.toString(4)))
FC_XML = _old_fc
prj.clear()
print("\n%d/%d passed" % (sum(res), len(res)))
app.exitQgis()
