#!/usr/bin/env python3
"""Mondo query tool (fresh release in this folder's mondo.db).

Usage:
  mq.py search "<free text>" [-n 15]   token/IDF search over labels + all synonym scopes
  mq.py src "<free text>" [-n 15]      same search over Orphanet/OMIM/DOID/NCIT/ICD10WHO/ICD11 terms (older snapshot), showing Mondo xref target
  mq.py gene SYMBOL                    Mondo terms with material basis in the gene, plus terms mentioning it
  mq.py icd CODE                       Mondo terms xref'ing an ICD-10 code (ICD10WHO/ICD10CM)
  mq.py xref CURIE                     Mondo terms xref'ing/exactMatching any CURIE (Orphanet:, OMIM:, DOID:, ...)
  mq.py term MONDO:nnnnnnn [...]       label, definition, synonyms, parents, children, key xrefs, obsolescence
"""
import collections
import math
import os
import pickle
import re
import sqlite3
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from candidates import norm  # noqa: E402
from config import MONDO_DB, SOURCE_DB, WORK  # noqa: E402

DB = MONDO_DB
CACHE = os.path.join(WORK, ".mq_index.pkl")
con = sqlite3.connect(DB)
SYN = {"rdfs:label": "LABEL", "oio:hasExactSynonym": "EXACT", "oio:hasNarrowSynonym": "NARROW",
       "oio:hasRelatedSynonym": "RELATED", "oio:hasBroadSynonym": "BROAD"}


def obsolete():
    return {r[0] for r in con.execute("select subject from statements where predicate='owl:deprecated' and value='true'")}


def label(i):
    r = con.execute("select value from statements where subject=? and predicate='rdfs:label'", (i,)).fetchone()
    return r[0] if r else ""


def toks(s):
    return [t for t in re.split(r"[\s\-]+", norm(s)) if t]


SRCDB = SOURCE_DB
SRCF = " or ".join(f"subject like '{p}:%'" for p in ["Orphanet", "OMIM", "OMIMPS", "DOID", "NCIT", "ICD10WHO", "icd11.foundation"])


def index(src=False):
    cache = CACHE + (".src" if src else "")
    if os.path.exists(cache) and os.path.getmtime(cache) > os.path.getmtime(DB):
        return pickle.load(open(cache, "rb"))
    c = sqlite3.connect(SRCDB) if src else con
    obs = {r[0] for r in c.execute("select subject from statements where predicate='owl:deprecated' and value='true'")}
    entries = []
    for s, p, v in c.execute("select subject,predicate,value from statements where (" + (SRCF if src else "subject like 'MONDO:%'") + ") and predicate in "
                               "('rdfs:label','oio:hasExactSynonym','oio:hasNarrowSynonym','oio:hasRelatedSynonym','oio:hasBroadSynonym')"):
        if v and s not in obs:
            entries.append((s, SYN[p], v, set(toks(v))))
    df = collections.Counter(t for e in entries for t in e[3])
    inv = collections.defaultdict(list)
    for k, e in enumerate(entries):
        for t in e[3]:
            inv[t].append(k)
    data = (entries, df, inv)
    pickle.dump(data, open(cache, "wb"))
    return data


def search(q, n=15, src=False):
    entries, df, inv = index(src)
    N = len(entries)
    qt = set(toks(q))
    idf = {t: math.log(N / (1 + df.get(t, 0))) for t in qt}
    qw = sum(idf.values()) or 1
    scores = collections.defaultdict(float)
    for t in qt:
        for k in inv.get(t, ()):
            scores[k] += idf[t]
    best = {}
    for k, s in scores.items():
        e = entries[k]
        ew = sum(math.log(N / (1 + df[t])) for t in e[3]) or 1
        f = 2 * s / (qw + ew)  # dice-like weighted overlap
        if e[0] not in best or f > best[e[0]][0]:
            best[e[0]] = (f, e[1], e[2])
    for i, (f, kind, v) in sorted(best.items(), key=lambda x: -x[1][0])[:n]:
        if src:
            ms = [m for (m,) in con.execute("select subject from statements where subject like 'MONDO:%' and coalesce(object,value)=? "
                                             "and predicate in ('oio:hasDbXref','skos:exactMatch')", (i,))]
            print(f"{f:.2f}\t{i}\t[{kind}: {v}]\t-> " + ("; ".join(f"{m} {label(m)}" for m in sorted(set(ms))) or "NO MONDO XREF"))
        else:
            print(f"{f:.2f}\t{i}\t{label(i)}\t[{kind}: {v}]")


def gene(sym):
    hg = [r[0] for r in con.execute("select subject from statements where subject like 'HGNC:%' and predicate='rdfs:label' and upper(value)=upper(?)", (sym,))]
    seen = set()
    for h in hg:
        print(f"# {h} {sym}")
        direct = set()
        for (s,) in con.execute("select s.subject from statements s join statements r on s.object=r.subject "
                                "where r.predicate='owl:someValuesFrom' and r.object=? and s.subject like 'MONDO:%' "
                                "and s.predicate in ('rdfs:subClassOf','owl:equivalentClass')", (h,)):
            direct.add(s)
        for s in sorted(direct):
            seen.add(s)
            print(f"material_basis\t{s}\t{label(s)}")
    obs = obsolete()
    for s, p, v in con.execute("select subject,predicate,value from statements where subject like 'MONDO:%' and predicate in "
                               "('rdfs:label','oio:hasExactSynonym','oio:hasRelatedSynonym','oio:hasNarrowSynonym','oio:hasBroadSynonym') and value like ?",
                               (f"%{sym}%",)):
        if s not in seen and s not in obs and re.search(rf"(?<![A-Za-z0-9]){re.escape(sym)}(?![A-Za-z0-9])", v, re.I):
            seen.add(s)
            print(f"mentions\t{s}\t{label(s)}\t[{SYN[p]}: {v}]")


def xref(curie):
    obs = obsolete()
    for s, p in con.execute("select subject,predicate from statements where subject like 'MONDO:%' and coalesce(object,value)=? "
                            "and predicate in ('oio:hasDbXref','skos:exactMatch','skos:closeMatch','skos:broadMatch','skos:narrowMatch')", (curie,)):
        print(f"{p}\t{s}\t{label(s)}{'  [OBSOLETE]' if s in obs else ''}")


def icd(code):
    code = code.strip().rstrip(".")
    for pfx in ("ICD10WHO", "ICD10CM"):
        print(f"# {pfx}:{code}")
        xref(f"{pfx}:{code}")


def term(i):
    print(f"== {i}  {label(i)}")
    rows = list(con.execute("select predicate,coalesce(object,value) from statements where subject=?", (i,)))
    for p, v in rows:
        if p == "owl:deprecated":
            print("  OBSOLETE")
        if p in ("IAO:0100001",):
            print(f"  replaced_by: {v} {label(v)}")
        if p == "oio:consider":
            print(f"  consider: {v} {label(v)}")
        if p == "IAO:0000115":
            print(f"  def: {v}")
    for p, v in rows:
        if p in SYN and p != "rdfs:label":
            print(f"  {SYN[p]}: {v}")
    for p, v in rows:
        if p == "rdfs:subClassOf" and v and v.startswith("MONDO:"):
            print(f"  parent: {v} {label(v)}")
    ch = [r[0] for r in con.execute("select subject from statements where predicate='rdfs:subClassOf' and object=?", (i,))]
    print(f"  children ({len(ch)}): " + "; ".join(f"{c} {label(c)}" for c in ch[:25]))
    xr = sorted({v for p, v in rows if p in ("skos:exactMatch", "oio:hasDbXref") and v and
                 v.split(":")[0] in ("OMIM", "Orphanet", "DOID", "ICD10WHO", "ICD10CM", "NCIT", "GARD", "icd11.foundation")})
    print(f"  xrefs: {' '.join(xr)}")
    for (h,) in con.execute("select r.object from statements s join statements r on s.object=r.subject where s.subject=? "
                            "and r.predicate='owl:someValuesFrom' and r.object like 'HGNC:%'", (i,)):
        print(f"  gene: {h} {label(h)}")


if __name__ == "__main__":
    cmd, args = sys.argv[1], sys.argv[2:]
    if cmd in ("search", "src"):
        n = 15
        if "-n" in args:
            n = int(args[args.index("-n") + 1]); args = args[:args.index("-n")]
        search(" ".join(args), n, src=(cmd == "src"))
    elif cmd == "gene":
        gene(args[0])
    elif cmd == "icd":
        icd(args[0])
    elif cmd == "xref":
        xref(args[0])
    elif cmd == "term":
        for a in args:
            term(a)
    else:
        print(__doc__)
