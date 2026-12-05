"""Stage 1: deterministic candidate generation for the KDCA rare disease helpline list.

For every row, generate name variants and look them up
  (a) directly in Mondo (label / exact / narrow / related / broad synonyms),
  (b) via bridge sources (Orphanet, OMIM, DOID, NCIT, ICD10, ICD11 labels+synonyms) -> Mondo xref,
  (c) via the KCD (ICD-10) code -> Mondo ICD-10 xrefs (only as a context signal).
Writes candidates.tsv (one row per row_id x mondo candidate, with evidence) and rows.tsv.
"""
import collections
import re
import sqlite3
import unicodedata
import warnings

import pandas as pd

warnings.filterwarnings("ignore")
from config import MONDO_DB, SOURCE_DB, WORK, source_xlsx

W = WORK + "/"

ROMAN = {"i": 1, "ii": 2, "iii": 3, "iv": 4, "v": 5, "vi": 6, "vii": 7, "viii": 8, "ix": 9, "x": 10, "xi": 11, "xii": 12}
UROMAN = dict(zip("ⅠⅡⅢⅣⅤⅥⅦⅧⅨⅩⅪⅫ", range(1, 13)))
BRIT = [("aemia", "emia"), ("haem", "hem"), ("oedema", "edema"), ("oesoph", "esoph"), ("uraem", "urem"),
        ("aemic", "emic"), ("oestr", "estr"), ("paed", "ped"), ("leukaem", "leukem"), ("anaem", "anem"),
        ("glycaem", "glycem"), ("lipaem", "lipem"), ("orrhoea", "orrhea"), ("tumour", "tumor"), ("foetal", "fetal"),
        ("ischaem", "ischem"), ("coeli", "celi"), ("oesinophil", "eosinophil"), ("caemia", "cemia")]
STOP = {"the", "of", "and", "with", "or", "a", "an", "in", "to", "due", "type", "syndrome", "disease", "disorder", "form"}


def ascii_fold(s):
    return "".join(c for c in unicodedata.normalize("NFKD", s) if not unicodedata.combining(c))


def norm(s):
    s = str(s).strip()
    for u, a in UROMAN.items():
        s = s.replace(u, f" {a} ")
    s = ascii_fold(s).lower()
    s = re.sub(r"[‐-―−]", "-", s)
    s = re.sub(r"[’`']s\b", "", s)
    for a, b in BRIT:
        s = s.replace(a, b)
    s = re.sub(r"\btype\s*(i{1,3}|iv|vi{0,3}|ix|xi{0,2})\b", lambda m: f"type {ROMAN[m.group(1)]}", s)
    s = re.sub(r"\b(\w+)\s+(gene\s+)?related\b", r"\1-related", s)
    s = re.sub(r"\b(\w+)\s+associated\b", r"\1-associated", s)
    s = re.sub(r"([a-z])(\d+)$", r"\1 \2", s)  # encephalopathy31 -> encephalopathy 31
    s = re.sub(r"[,;:()\[\]{}'\"/]", " ", s)
    s = re.sub(r"\s*-\s*", "-", s)
    s = re.sub(r"\s+", " ", s).strip(" .")
    s = re.sub(r",? unspecified$", "", s)
    return s


def bag(s):
    toks = norm(s).replace("-", " ").split()
    return " ".join(sorted(t for t in toks if t not in {"the", "of", "and", "with", "a", "an"}))


def variants(name):
    """Return list of (variant_string, variant_kind)."""
    name = str(name).strip()
    out = [(name, "full")]
    br = re.findall(r"\[([^\]]+)\]|\(([^)]+)\)", name)
    inner = [a or b for a, b in br]
    stripped = re.sub(r"\s*(\[[^\]]+\]|\([^)]+\))\s*", " ", name).strip()
    if stripped and stripped != name:
        out.append((stripped, "brackets_removed"))
    for x in inner:
        if len(x) > 3 and not re.fullmatch(r"[A-Z0-9/\-]{2,8}", x) and not re.search(r"\brelated\b|\bgene\b", x, re.I):
            out.append((x, "bracket_content"))
    # bracket acronym re-inserted: "X syndrome [SOFT syndrome]" handled by bracket_content
    # "(-Steinbrinck)" style optional chunk
    if re.search(r"\(-", name):
        out.append((re.sub(r"\(-[^)]*\)", "", name), "optional_chunk_removed"))
        out.append((re.sub(r"\((-[^)]*)\)", r"\1", name), "optional_chunk_kept"))
    return out


def load_rows():
    d = pd.read_excel(source_xlsx(), header=1)
    d = d.rename(columns={"KCD코드": "kcd", "산정특례코드": "vcode", "항목분류": "category", "질환명(한글)": "label_ko",
                          "질환명(영문)": "label_en"})
    d = d[d.label_en.notna()].reset_index(drop=True)
    d["row_id"] = [f"KRHL:{i + 1:04d}" for i in range(len(d))]
    return d[["row_id", "kcd", "vcode", "category", "label_ko", "label_en"]]


PRED_RANK = {"rdfs:label": 0, "oio:hasExactSynonym": 1, "oio:hasNarrowSynonym": 2, "oio:hasRelatedSynonym": 3,
             "oio:hasBroadSynonym": 4}
PRED_SHORT = {"rdfs:label": "label", "oio:hasExactSynonym": "exact_synonym", "oio:hasNarrowSynonym": "narrow_synonym",
              "oio:hasRelatedSynonym": "related_synonym", "oio:hasBroadSynonym": "broad_synonym"}


def build_index(con, prefix_filter):
    idx_n, idx_b = collections.defaultdict(set), collections.defaultdict(set)
    obs = {r[0] for r in con.execute("select subject from statements where predicate='owl:deprecated' and value='true'")}
    q = ("select subject,predicate,value from statements where predicate in "
         "('rdfs:label','oio:hasExactSynonym','oio:hasRelatedSynonym','oio:hasNarrowSynonym','oio:hasBroadSynonym') "
         f"and ({prefix_filter})")
    for sub, pred, val in con.execute(q):
        if sub in obs or not val:
            continue
        idx_n[norm(val)].add((sub, pred))
        idx_b[bag(val)].add((sub, pred))
    return idx_n, idx_b, obs


def main():
    rows = load_rows()
    rows.to_csv(W + "rows.tsv", sep="\t", index=False)

    mcon = sqlite3.connect(MONDO_DB)
    m_n, m_b, mobs = build_index(mcon, "subject like 'MONDO:%'")
    mlabel = dict(mcon.execute("select subject,value from statements where predicate='rdfs:label' and subject like 'MONDO:%'"))
    # xrefs: source id -> mondo ids, flagging equivalence (MONDO:equivalentTo axiom annotation)
    eq, xref = set(), collections.defaultdict(set)
    for s_, v in mcon.execute("select subject,coalesce(object,value) from statements where predicate='oio:hasDbXref' and subject like 'MONDO:%'"):
        if s_ not in mobs and v:
            xref[v].add(s_)
    for s_, v in mcon.execute("select subject,coalesce(object,value) from statements where predicate='skos:exactMatch' and subject like 'MONDO:%'"):
        if s_ not in mobs and v:
            xref[v].add(s_)
            eq.add((s_, v))

    scon = sqlite3.connect(SOURCE_DB)
    src_filter = " or ".join(f"subject like '{p}:%'" for p in
                             ["Orphanet", "OMIM", "OMIMPS", "DOID", "NCIT", "ICD10WHO", "ICD10CM", "icd11.foundation"])
    s_n, s_b, _ = build_index(scon, src_filter)
    slabel = dict(scon.execute("select subject,value from statements where predicate='rdfs:label'"))

    def norm_icd(c):
        return str(c).strip().rstrip(".")

    out = []
    for _, r in rows.iterrows():
        seen = {}
        for v, vk in variants(r.label_en):
            for level, key, mi, si in [("normalized", norm(v), m_n, s_n), ("word_bag", bag(v), m_b, s_b)]:
                for mid, pred in mi.get(key, ()):
                    k = (mid, "direct")
                    rec = dict(row_id=r.row_id, mondo_id=mid, mondo_label=mlabel.get(mid, ""), route="direct",
                               via_id="", via_label="", matched_field=PRED_SHORT[pred], level=level, variant=vk,
                               variant_string=v)
                    score = (level != "normalized", vk != "full", PRED_RANK[pred])
                    if k not in seen or score < seen[k][0]:
                        seen[k] = (score, rec)
                for sid, pred in si.get(key, ()):
                    for mid in xref.get(sid, ()):
                        k = (mid, "bridge:" + sid)
                        rec = dict(row_id=r.row_id, mondo_id=mid, mondo_label=mlabel.get(mid, ""),
                                   route="bridge_equiv" if (mid, sid) in eq else "bridge_xref", via_id=sid,
                                   via_label=slabel.get(sid, ""), matched_field=PRED_SHORT[pred], level=level,
                                   variant=vk, variant_string=v)
                        score = (level != "normalized", vk != "full", PRED_RANK[pred])
                        if k not in seen or score < seen[k][0]:
                            seen[k] = (score, rec)
        for _, rec in seen.values():
            out.append(rec)
        # ICD context
        if pd.notna(r.kcd):
            for c in {norm_icd(r.kcd)}:
                for pfx in ("ICD10WHO", "ICD10CM"):
                    for mid in xref.get(f"{pfx}:{c}", ()):
                        out.append(dict(row_id=r.row_id, mondo_id=mid, mondo_label=mlabel.get(mid, ""),
                                        route="icd10_code", via_id=f"{pfx}:{c}", via_label=slabel.get(f"{pfx}:{c}", ""),
                                        matched_field="xref", level="code", variant="", variant_string=r.kcd))
    c = pd.DataFrame(out).drop_duplicates()
    c.to_csv(W + "candidates.tsv", sep="\t", index=False)
    lex = c[c.route != "icd10_code"]
    print("rows", len(rows), "rows with any lexical candidate", lex.row_id.nunique())
    print(lex.groupby("row_id").mondo_id.nunique().value_counts().sort_index().head(10))


if __name__ == "__main__":
    main()
