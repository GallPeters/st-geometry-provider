# -*- coding: utf-8 -*-
"""
Why does a layer have no domain descriptions / value maps?

Run in QGIS: select the ST Geometry layer in the Layers panel, then
Plugins > Python Console > Show Editor > open this file > Run.
Prints only counts, yes/no and error codes (no data values). Copy the [D..] lines.
"""
import sys
from qgis.core import QgsDataSourceUri, QgsProviderRegistry
from qgis.utils import iface, plugins


def p(tag, *a):
    print("[%s] %s" % (tag, " | ".join(str(x) for x in a)))


# 1) which plugin code is active?
mods = {n: m for n, m in sys.modules.items() if n.endswith("src.provider") and hasattr(m, "PROVIDER_KEY")}
p("D1", "installed plugin packages", sorted(k for k in plugins if "geometry" in k.lower()))
for n, m in mods.items():
    p("D2", "provider module", n, "domains support:", hasattr(m, "DOM"), "| file:", getattr(m, "__file__", "?")[-60:])
p("D3", "provider registered:", QgsProviderRegistry.instance().providerMetadata("stgeometry") is not None,
  "| provider modules loaded:", len(mods), "(more than 1 = an old copy is installed / QGIS not restarted)")

# 2) the selected layer
lyr = iface.activeLayer()
if lyr is None or lyr.providerType() != "stgeometry":
    p("D4", "select an ST Geometry layer in the Layers panel first")
else:
    u = QgsDataSourceUri(lyr.source())
    owner, table = u.schema().strip('"').upper(), u.table().strip('"').upper()
    p("D4", "layer source has the descriptions option (stdomains='1'):", u.hasParam("stdomains") and u.param("stdomains") == "1",
      "| _DESC fields:", sum(1 for f in lyr.fields() if f.name().upper().endswith("_DESC")))
    pkg = sorted(mods)[0].rsplit(".src.provider", 1)[0] if mods else "st_geometry_provider"
    B = __import__(pkg + ".src.backend", fromlist=["x"])
    DOM = __import__(pkg + ".src.domains", fromlist=["x"])
    conn = B.get_backend(u).acquire()
    try:
        def q(sql, prm=None):
            try:
                return conn.fetchall(sql, prm or {})
            except Exception as e:
                return "ERR %s" % str(e)[:120]
        pn = owner + "." + table
        p("D5", "GDB_ITEMS readable:", q("SELECT COUNT(*) FROM sde.gdb_items WHERE ROWNUM = 1"))
        p("D6", "match PHYSICALNAME = OWNER.TABLE:", q("SELECT COUNT(*) FROM sde.gdb_items WHERE UPPER(physicalname) = :pn", {"pn": pn}),
          "| NAME = OWNER.TABLE:", q("SELECT COUNT(*) FROM sde.gdb_items WHERE UPPER(name) = :pn", {"pn": pn}),
          "| NAME ends with .OWNER.TABLE:", q("SELECT COUNT(*) FROM sde.gdb_items WHERE UPPER(name) LIKE :pn", {"pn": "%." + pn}),
          "| NAME = TABLE:", q("SELECT COUNT(*) FROM sde.gdb_items WHERE UPPER(name) = :t", {"t": table}))
        x = q("SELECT XMLSERIALIZE(CONTENT i.definition AS CLOB) FROM sde.gdb_items i WHERE UPPER(i.physicalname) = :pn", {"pn": pn})
        if isinstance(x, str):
            p("D7", "XMLSERIALIZE", x)
            x = q("SELECT i.definition FROM sde.gdb_items i WHERE UPPER(i.physicalname) = :pn", {"pn": pn})
        if isinstance(x, list) and x and x[0][0]:
            xml = x[0][0]
            xml = xml.read() if hasattr(xml, "read") else xml
            p("D7", "definition type:", type(x[0][0]).__name__, "| length:", len(xml) if hasattr(xml, "__len__") else "?")
            try:
                root = DOM._xml(xml)
                tags = {}
                for e in root.iter():
                    t = DOM._ln(e.tag)
                    tags[t] = tags.get(t, 0) + 1
                p("D8", "root:", DOM._ln(root.tag), "| GPFieldInfoEx:", tags.get("GPFieldInfoEx", 0),
                  "| DomainName:", tags.get("DomainName", 0), "| SubtypeFieldName:", tags.get("SubtypeFieldName", 0),
                  "| Subtype:", tags.get("Subtype", 0), "| SubtypeFieldInfo:", tags.get("SubtypeFieldInfo", 0))
                fd, sf, st, sd = DOM.parse_feature_class(xml)
                p("D9", "parsed: fields with domain:", len(fd), "| subtype field found:", bool(sf), "| subtypes:", len(st),
                  "| subtype domains:", len(sd), "| distinct domains:", len(set(fd.values()) | set(sd.values())))
            except Exception as e:
                p("D8", "XML parse ERR", str(e)[:150])
        else:
            p("D7", "feature class definition not found by PHYSICALNAME", x if isinstance(x, str) else "")
        try:
            DOM._CACHE.clear()
            res = DOM.load(conn, owner, table, [(f.name(), "string" if f.typeName().upper() in ("NVARCHAR2", "VARCHAR2", "CHAR", "NCHAR", "CLOB") else "int")
                                                for f in lyr.fields() if not f.name().upper().endswith("_DESC")])
            p("D10", "plugin domain loader -> description fields:", len(res), "| value maps:", sum(1 for d in res if d.valuemap))
        except Exception as e:
            p("D10", "plugin domain loader ERR", str(e)[:150])
    finally:
        conn.close()
print("done - copy the [D..] lines")
