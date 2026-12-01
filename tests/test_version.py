"""Every acquired session is set to the CURRENT state of the DEFAULT version (versioned views show what ArcGIS
shows on DEFAULT, even in long-lived pooled sessions); geodatabases without versions or without the right are
never asked again."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from qgis.core import QgsApplication
app = QgsApplication([], False)
app.initQgis()
from src import backend as B

res = []


def check(n, c, i=""):
    res.append(c)
    print("%-64s %s %s" % (n, "PASS" if c else "FAIL", i))


class Conn(B._ConnBase):
    def __init__(self, versions=(("SDE", "DEFAULT"),), fail=None):
        self.versions, self.fail, self.calls = list(versions), fail, []

    def query(self, sql, params=None, arraysize=0):
        self.calls.append(("q", sql))

        class R(list):
            names = ["OWNER", "NAME"]

            def close(self):
                pass
        return R(self.versions)

    def execute(self, sql, params=None):
        self.calls.append(("x", sql, dict(params or {})))
        if self.fail:
            raise RuntimeError(self.fail)


class Be(object):
    version_name = None


be = Be()
c1 = Conn()
B.apply_default_version(be, c1)
c2 = Conn()
B.apply_default_version(be, c2)
check("first session: DEFAULT looked up once, then set",
      [k[0] for k in c1.calls] == ["q", "x"] and c1.calls[1][2] == {"v": "SDE.DEFAULT"}
      and "set_current_version" in c1.calls[1][1], str(c1.calls))
check("every later session: set again (fresh DEFAULT state), no lookup",
      [k[0] for k in c2.calls] == ["x"] and B.VERSION_INFO[id(be)] == "set SDE.DEFAULT", str(c2.calls))

be2 = Be()
c = Conn(versions=[])
B.apply_default_version(be2, c)
c = Conn(versions=[])
B.apply_default_version(be2, c)
check("no versions: nothing set, never asked again", c.calls == [] and B.VERSION_INFO[id(be2)] == "none")

be3 = Be()
B.apply_default_version(be3, Conn(fail="ORA-06550: PLS-00201: identifier 'SDE.VERSION_UTIL' must be declared"))
c = Conn()
B.apply_default_version(be3, c)
check("call not allowed: reported, never tried again, reading goes on",
      c.calls == [] and B.VERSION_INFO[id(be3)].startswith("failed: ORA-06550"), B.VERSION_INFO[id(be3)])
print("\n%d/%d passed" % (sum(res), len(res)))
app.exitQgis()
