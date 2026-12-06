# -*- coding: utf-8 -*-
"""
Change source > Domain codes <-> descriptions.

Some databases keep the domain DESCRIPTION in a field instead of its code (BUILDINGS_TYPE = 'Agriculture
building' instead of 100). When layers move between such a database and one that keeps codes, every value of a
ticked field written in the project changes with them: layer filters, query layer SQL, rule filters, data-defined
properties, labels, virtual fields, conditional styles, categorized styles.

The meaning of a code can depend on the subtype (MATERIALS 10 = Wood for agriculture buildings, Stone for
resident buildings). A comparison is then written per subtype - exact, NULLs included:

    "MATERIALS" = 10   ->   (("BUILDINGS_TYPE" = 'Agriculture building' AND "MATERIALS" = 'Wood')
                             OR ("BUILDINGS_TYPE" = 'Resident building' AND "MATERIALS" = 'Stone')
                             OR (("BUILDINGS_TYPE" IS NULL OR "BUILDINGS_TYPE" NOT IN (...)) AND "MATERIALS" = ...))

The last part is for rows of other subtypes / no subtype: ArcGIS uses the field's default domain there.
A code without a description (no domain in that subtype, or not in it) stays the code.
Only =, <>, !=, IN and NOT IN with plain values are changed; other uses of a ticked field (>, LIKE, BETWEEN,
CASE "F" WHEN ..., compared with another field) are reported and left as they are.
"""

import re
from collections import OrderedDict

C2D, D2C = "c2d", "d2c"          # codes -> descriptions / descriptions -> codes

_TOK = re.compile(r"""
    (?P<ws>\s+)
  | (?P<com>--[^\n]*|/\*.*?\*/)
  | (?P<str>'(?:[^']|'')*')
  | (?P<qid>"(?:[^"]|"")*")
  | (?P<num>(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)
  | (?P<var>[@$][A-Za-z_]\w*)
  | (?P<word>[^\W\d]\w*(?:[$\#]\w*)*)
  | (?P<op><>|!=|<=|>=|\|\||::|[=<>+\-*/%^~(),.\[\];:])
  | (?P<other>.)
""", re.S | re.X | re.U)

_KW = set("""AND OR NOT IN IS NULL LIKE ILIKE BETWEEN CASE WHEN THEN ELSE END TRUE FALSE SELECT FROM WHERE GROUP BY
ORDER HAVING AS ON JOIN LEFT RIGHT INNER OUTER FULL CROSS DISTINCT EXISTS ALL ANY SOME UNION MINUS EXCEPT INTERSECT
LIMIT OFFSET FETCH ROWS ONLY FIRST NEXT ASC DESC WITH OVER PARTITION""".split())
_ARITH = {"+", "-", "*", "/", "%", "^", "||", "::", ".", "[", "~"}
_CMP = ("=", "<>", "!=")
_ORDER = ("<", ">", "<=", ">=", "LIKE", "ILIKE", "BETWEEN")


def _num(t):
    try:
        return float(t)
    except (TypeError, ValueError):
        return None


def _key(v):
    f = _num(v)
    return ("n", f) if f is not None else ("s", "" if v is None else str(v))


def _q(s):
    return "'%s'" % str(s).replace("'", "''")


def _unq(t):
    return t[1:-1].replace('""', '"') if t.startswith('"') else t


class Tok(object):
    __slots__ = ("kind", "text", "start", "end")

    def __init__(self, kind, text, start, end):
        self.kind, self.text, self.start, self.end = kind, text, start, end

    @property
    def up(self):
        return self.text.upper()


def tokens(text):
    out = []
    for m in _TOK.finditer(text or ""):
        k = m.lastgroup
        if k in ("ws", "com"):
            continue
        out.append(Tok(k, m.group(), m.start(), m.end()))
    return out


class Model(object):
    """Coded-value domains and subtypes of one feature class (as the Scheme tab reads them)."""

    def __init__(self, raw):
        field_dom, sub_field, subtypes, sub_dom, domains = raw
        self.sub = (sub_field or "").upper() or None
        self.subtypes = [(str(c), n) for c, n in subtypes.items()]
        self.sub_numeric = bool(self.subtypes) and all(_num(c) is not None for c, _ in self.subtypes)
        self.default, self.per_sub = {}, {}
        for f, dn in field_dom.items():
            if dn in domains and domains[dn]:
                self.default[f.upper()] = domains[dn]
        for (sc, f), dn in sub_dom.items():
            if dn in domains and domains[dn]:
                self.per_sub.setdefault(f.upper(), {})[str(sc)] = domains[dn]
        self.fields = set(self.default) | set(self.per_sub)
        if self.sub and self.subtypes:
            self.fields.add(self.sub)
        self.numeric = {}
        for f in self.fields:
            if f == self.sub:
                continue
            doms = [self.default.get(f)] + list(self.per_sub.get(f, {}).values())
            codes = [c for d in doms if d for c in d]
            self.numeric[f] = bool(codes) and all(_num(c) is not None for c in codes)

    def dom(self, f, sc):
        ps = self.per_sub.get(f, {})
        if sc is not None and sc in ps:
            return ps[sc]
        return self.default.get(f)

    def varies(self, f):
        """The meaning of the field's codes depends on the subtype."""
        return f != self.sub and bool(self.subtypes) and f in self.per_sub


class Converter(object):
    """Rewrites the comparisons of the ticked fields of one layer."""

    def __init__(self, model, fields, direction, layer_fields=None):
        self.m = model
        self.fields = set(f.upper() for f in fields) & model.fields
        self.dir = direction
        lf = None if layer_fields is None else set(x.upper() for x in layer_fields)
        self.layer_fields = lf
        sub_ticked = model.sub in self.fields
        # how the subtype field is stored on the NEW database
        self.sub_names = (direction == C2D) == sub_ticked

    # ---- values
    def _values(self, f, sc, lit):
        """Values on the new database of one literal (kind, value, raw) in subtype sc (None: other)."""
        m, kind, val = self.m, lit[0], lit[1]
        if self.dir == C2D:
            if f == m.sub:
                for c, n in m.subtypes:
                    if _key(c) == _key(val):
                        return (("d", n),)
                return (("r", lit),)
            d = m.dom(f, sc)
            if d:
                for c, desc in d.items():
                    if _key(c) == _key(val):
                        return (("d", desc),)
            return (("r", lit),)
        is_num = kind == "n" or _num(val) is not None
        if f == m.sub:
            codes = [c for c, n in m.subtypes if n == val]
            return tuple(("c", c) for c in codes) if codes else ((("r", lit),) if is_num else ())
        d = m.dom(f, sc)
        if not d:
            return (("r", lit),)
        codes = [c for c, desc in d.items() if desc == val]
        if codes:
            return tuple(("c", c) for c in codes)
        return (("r", lit),) if is_num else ()

    def _vals(self, f, sc, lits):
        out = []
        for lit in lits:
            for v in self._values(f, sc, lit):
                if v not in out:
                    out.append(v)
        return tuple(out)

    def _render(self, f, v, sql):
        k, x = v
        if k == "d":
            return _q(x)
        if k == "c":
            numeric = self.m.sub_numeric if f == self.m.sub else self.m.numeric.get(f, False)
            return x if numeric and _num(x) is not None else _q(x)
        if sql and self.dir == C2D:
            return _q(x[1])               # the column keeps text (descriptions): '10', not 10
        return x[2]

    def _sub_value(self, sc):
        if self.sub_names:
            return _q(dict(self.m.subtypes)[sc])
        return sc if self.m.sub_numeric else _q(sc)

    def _term(self, f, ref, op, vals, sql):
        if not vals:
            return None if op == "=" else "%s IS NOT NULL" % ref
        r = [self._render(f, v, sql) for v in vals]
        if len(r) == 1:
            return "%s %s %s" % (ref, op, r[0])
        return "%s %s (%s)" % (ref, "IN" if op == "=" else "NOT IN", ", ".join(r))

    def expand(self, f, ref, sref, op, lits, sql, null_safe):
        """-> (new text, warning or None)."""
        m = self.m
        other = self._vals(f, None, lits)
        if f == m.sub or not m.subtypes or not m.varies(f):
            t = self._term(f, ref, op, other, sql)
            return (t, None) if t else (None, "%s: no %s has this value" % (f, "code" if self.dir == D2C else "value"))
        groups = OrderedDict()
        for sc, _ in m.subtypes:
            groups.setdefault(self._vals(f, sc, lits), []).append(sc)
        if set(groups) == {other}:
            t = self._term(f, ref, op, other, sql)
            return (t, None) if t else (None, "%s: no code has this value" % f)
        if not sql and self.layer_fields is not None and m.sub not in self.layer_fields:
            return None, "%s: its meaning depends on the subtype, but the layer has no %s column" % (f, m.sub)
        terms, rest = [], []
        for vals, ss in groups.items():
            if vals == other:
                continue
            rest += ss
            t = self._term(f, ref, op, vals, sql)
            if t is None:
                continue
            sv = [self._sub_value(s) for s in ss]
            cond = ("%s = %s" % (sref, sv[0])) if len(sv) == 1 else "%s IN (%s)" % (sref, ", ".join(sv))
            if null_safe:
                cond = "%s IS NOT NULL AND %s" % (sref, cond)
            terms.append("%s AND %s" % (cond, t))
        t = self._term(f, ref, op, other, sql)
        if t is not None:
            terms.append("(%s IS NULL OR %s NOT IN (%s)) AND %s"
                         % (sref, sref, ", ".join(self._sub_value(s) for s in rest), t))
        if not terms:
            return None, "%s: no code has this value" % f
        if len(terms) == 1:
            return "(%s)" % terms[0], None
        return "(%s)" % " OR ".join("(%s)" % x for x in terms), None

    # ---- text
    def text(self, text, sql=False):
        """-> (new text, number of comparisons changed, [warnings])."""
        if not text or not self.fields:
            return text, 0, []
        T = tokens(text)
        n = len(T)
        if not any(t.kind in ("qid", "word") and _unq(t.text).upper() in self.fields for t in T):
            return text, 0, []
        null_safe = False
        for k, t in enumerate(T):
            if t.up == "NOT" and not (k > 0 and T[k - 1].up == "IS") and not (
                    k + 1 < n and T[k + 1].up in ("IN", "LIKE", "ILIKE", "BETWEEN", "NULL", "EXISTS")):
                null_safe = True

        def prev_ok(i):
            return i == 0 or T[i - 1].text not in _ARITH

        def next_ok(j):
            return j >= n or (T[j].text not in _ARITH and T[j].text != "(")

        def ref_at(i):
            if i >= n or T[i].kind not in ("qid", "word"):
                return None
            if T[i].kind == "word" and T[i].up in _KW:
                return None
            if i > 0 and T[i - 1].text == ".":
                return None
            e = i
            while e + 2 < n and T[e + 1].text == "." and T[e + 2].kind in ("qid", "word"):
                e += 2
            if e + 1 < n and T[e + 1].text == "(":
                return None
            name_tok = T[e]
            return i, e + 1, text[T[i].start:name_tok.start], _unq(name_tok.text), name_tok.kind == "qid"

        def lit_at(i):
            if i >= n:
                return None
            t = T[i]
            if t.kind == "str":
                return ("s", t.text[1:-1].replace("''", "'"), t.text), i + 1
            if t.kind == "num":
                return ("n", t.text, t.text), i + 1
            if t.text == "-" and i + 1 < n and T[i + 1].kind == "num" and (
                    i == 0 or T[i - 1].text in ("(", ",") + _CMP or T[i - 1].up in _KW):
                return ("n", "-" + T[i + 1].text, text[t.start:T[i + 1].end]), i + 2
            return None

        def sref_of(prefix, name, quoted):
            s = self.m.sub or ""
            s = s.lower() if name == name.lower() else s
            return prefix + ('"%s"' % s if quoted else s)

        reps, warns, count = [], [], 0

        def add(a, b, new):
            if new == text[a:b]:                   # already the new value (e.g. checked twice)
                return 0
            reps.append((a, b, new))
            return 1

        i = 0
        while i < n:
            r = ref_at(i)
            if r is not None and r[3].upper() in self.fields:
                F, j = r[3].upper(), r[1]
                ref = text[T[i].start:T[j - 1].end]
                sref = sref_of(r[2], r[3], r[4])
                nxt = T[j].up if j < n else ""
                if not prev_ok(i):
                    i = j
                    continue
                if i > 0 and T[i - 1].up == "CASE" and nxt == "WHEN":
                    warns.append("%s: CASE %s WHEN <value> not changed (write CASE WHEN %s = <value>)" % (F, ref, ref))
                    i = j
                    continue
                if nxt in _CMP:
                    li = lit_at(j + 1)
                    if li is not None and next_ok(li[1]):
                        new, w = self.expand(F, ref, sref, "=" if nxt == "=" else "<>", [li[0]], sql, null_safe)
                        if new is None:
                            warns.append(w)
                        else:
                            count += add(T[i].start, T[li[1] - 1].end, new)
                        i = li[1]
                        continue
                    warns.append("%s %s %s...: not a plain value, not changed" % (ref, T[j].text,
                                                                                  T[j + 1].text if j + 1 < n else ""))
                    i = j + 1
                    continue
                neg = nxt == "NOT" and j + 1 < n and T[j + 1].up == "IN"
                if nxt == "IN" or neg:
                    k = j + (2 if neg else 1)
                    lits, ok = [], k < n and T[k].text == "("
                    k += 1
                    while ok:
                        li = lit_at(k)
                        if li is None:
                            ok = False
                            break
                        lits.append(li[0])
                        k = li[1]
                        if k < n and T[k].text == ",":
                            k += 1
                            continue
                        ok = k < n and T[k].text == ")"
                        break
                    if ok and lits:
                        new, w = self.expand(F, ref, sref, "<>" if neg else "=", lits, sql, null_safe)
                        if new is None:
                            warns.append(w)
                        else:
                            count += add(T[i].start, T[k].end, new)
                        i = k + 1
                        continue
                    warns.append("%s IN (...): not plain values, not changed" % ref)
                    i = j + 1
                    continue
                op2 = T[j + 1].up if nxt == "NOT" and j + 1 < n else nxt
                if op2 in _ORDER:
                    warns.append("%s %s ...: not changed (%s)" % (
                        ref, op2, "descriptions are not in code order" if self.dir == C2D else "codes are not in description order"))
                i = j
                continue
            li = lit_at(i)
            if li is not None and prev_ok(i) and li[1] < n and T[li[1]].text in _CMP:
                r = ref_at(li[1] + 1)
                if r is not None and r[3].upper() in self.fields and next_ok(r[1]):
                    F = r[3].upper()
                    ref = text[T[r[0]].start:T[r[1] - 1].end]
                    new, w = self.expand(F, ref, sref_of(r[2], r[3], r[4]),
                                         "=" if T[li[1]].text == "=" else "<>", [li[0]], sql, null_safe)
                    if new is None:
                        warns.append(w)
                    else:
                        count += add(T[i].start, T[r[1] - 1].end, new)
                    i = r[1]
                    continue
            i += 1
        if not reps:
            return text, 0, warns
        out, pos = [], 0
        for a, b, new in reps:
            out.append(text[pos:a])
            out.append(new)
            pos = b
        out.append(text[pos:])
        return "".join(out), count, warns

    # ---- categorized styles
    def category(self, f, value):
        """-> (new value or None when unchanged, ambiguous)."""
        if value == "" or value is None:
            return None, False
        lit = ("n", value, value) if _num(value) is not None else ("s", value, _q(value))
        m = self.m
        if f == m.sub or not m.varies(f):
            groups = {self._vals(f, None, [lit])}
        else:
            groups = {self._vals(f, sc, [lit]) for sc, _ in m.subtypes} | {self._vals(f, None, [lit])}
        if len(groups) != 1:
            return None, True
        vals = next(iter(groups))
        if len(vals) != 1:
            return None, bool(vals)
        k, x = vals[0]
        if k in ("d", "c"):
            return x, False
        return None, False


# ------------------------------------------------------------------ layer styles (QGIS XML)
def _walk(el):
    yield el
    c = el.firstChildElement()
    while not c.isNull():
        for x in _walk(c):
            yield x
        c = c.nextSiblingElement()


_EXPR_ATTRS = ("filter", "expression", "exp", "rule")


def rewrite_doc(doc, conv):
    """Rewrite a layer style document in place. -> (changes, [warnings], needs rule-based renderer)."""
    n, warns, need_rules = 0, [], False
    root = doc.documentElement()

    def fix_attr(el, a):
        nonlocal n
        v = el.attribute(a)
        new, k, w = conv.text(v)
        warns.extend(w)
        if k:
            el.setAttribute(a, new)
            n += k

    for el in list(_walk(root)):
        tag = el.tagName()
        if tag == "Option":
            if el.attribute("name") == "expression" and el.hasAttribute("value"):
                fix_attr(el, "value")
            continue
        for a in _EXPR_ATTRS:
            if el.hasAttribute(a) and not (tag == "rule" and a == "filter" and el.attribute(a) == "ELSE"):
                fix_attr(el, a)
        if tag == "text-style" and el.attribute("isExpression") == "1":
            fix_attr(el, "fieldName")
        elif tag == "previewExpression":
            new, k, w = conv.text(el.text())
            warns.extend(w)
            if k:
                while el.hasChildNodes():
                    el.removeChild(el.firstChild())
                el.appendChild(doc.createTextNode(new))
                n += k
        elif tag == "renderer-v2" and el.attribute("type") in ("categorizedSymbol", "graduatedSymbol"):
            attr = el.attribute("attr")
            f = _unq(attr.strip()).upper()
            if f not in conv.fields:
                fix_attr(el, "attr")
                continue
            if el.attribute("type") == "graduatedSymbol":
                warns.append("%s: graduated style on a coded field not changed" % f)
                continue
            for cat in _walk(el):
                if cat.tagName() != "category":
                    continue
                new, amb = conv.category(f, cat.attribute("value"))
                if amb:
                    need_rules = True
                elif new is not None:
                    cat.setAttribute("value", new)
                    if cat.hasAttribute("type"):
                        cat.setAttribute("type", "string" if conv.dir == C2D or _num(new) is None else
                                         ("integer" if float(new).is_integer() else "double"))
                    n += 1
        elif tag == "field" and conv.dir == C2D and el.attribute("name").upper() in conv.fields:
            w = el.firstChildElement("editWidget")
            if not w.isNull() and w.attribute("type") == "ValueMap":
                w.setAttribute("type", "TextEdit")
                cfg = w.firstChildElement("config")
                if not cfg.isNull():
                    while cfg.hasChildNodes():
                        cfg.removeChild(cfg.firstChild())
                n += 1
    return n, warns, need_rules


def _categories():
    from qgis.core import QgsMapLayer
    from . import compat as C
    return C.resolve((QgsMapLayer, "StyleCategory.AllStyleCategories"), (QgsMapLayer, "AllStyleCategories"))


def export_style(layer):
    from qgis.core import QgsReadWriteContext
    from qgis.PyQt.QtXml import QDomDocument
    doc = QDomDocument("qgis")
    layer.exportNamedStyle(doc, QgsReadWriteContext(), _categories())
    return doc


def import_style(layer, doc):
    r = layer.importNamedStyle(doc, _categories())
    return r[0] if isinstance(r, tuple) else bool(r)


def style_text(layer):
    try:
        return export_style(layer).toString()
    except Exception:
        return None


def restore_style_text(layer, xml):
    from qgis.PyQt.QtXml import QDomDocument
    doc = QDomDocument("qgis")
    doc.setContent(xml)
    return import_style(layer, doc)


def preview(layer, conv):
    """What the style rewrite would do, without changing the layer. -> (changes, warnings, needs rules)."""
    return rewrite_doc(export_style(layer), conv)


def apply_style(layer, conv):
    """Rewrite the layer's style (renderer, labels, data-defined properties, virtual fields, forms...).
    A categorized style on a field whose codes mean different things per subtype becomes rule-based."""
    doc = export_style(layer)
    n, warns, need = rewrite_doc(doc, conv)
    if need:
        from qgis.core import QgsRuleBasedRenderer
        rr = QgsRuleBasedRenderer.convertFromRenderer(layer.renderer())
        if rr is not None:
            layer.setRenderer(rr)
            doc = export_style(layer)
            n, warns, need = rewrite_doc(doc, conv)
    if n:
        import_style(layer, doc)
    return n, warns


def dedupe(warns, limit=4):
    out = []
    for w in warns:
        if w and w not in out:
            out.append(w)
    return out[:limit] + (["+%d more" % (len(out) - limit)] if len(out) > limit else [])
