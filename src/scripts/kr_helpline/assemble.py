"""Stage 4: assemble the final SSSOM file from auto-accepted lexical matches, the synonym audit and agent review batches.

Validates every object_id against the fresh Mondo (exists, not obsolete) and overwrites object_label with Mondo's label.
"""
import glob
import os
import sqlite3

import pandas as pd

from config import MONDO_DB, OUTPUT, REVIEW, WORK

W = WORK + "/"
MONDO_VERSION = "http://purl.obolibrary.org/obo/mondo/releases/2026-10-06/mondo.owl"
AGENT_TOOL = "kr-helpline-grounder/1 (lexical+xref candidates; claude-opus-5-5 agent adjudication)"
LEX_TOOL = "kr-helpline-grounder/1 (deterministic lexical)"

con = sqlite3.connect(MONDO_DB)
label = dict(con.execute("select subject,value from statements where predicate='rdfs:label' and subject like 'MONDO:%'"))
obs = {r[0] for r in con.execute("select subject from statements where predicate='owl:deprecated' and value='true'")}

rows = pd.read_csv(W + "rows.tsv", sep="\t")
cand = pd.read_csv(W + "candidates.tsv", sep="\t", keep_default_na=False)
auto = pd.read_csv(W + "auto_accepted.tsv", sep="\t", keep_default_na=False)
syn_audit = pd.read_csv(os.path.join(REVIEW, "result_synaudit.tsv"), sep="\t", keep_default_na=False, quoting=3, dtype=str)
syn_audit = syn_audit.set_index("row_id")

def P(x):
    x = str(x).strip()
    return x if ":" in x or not x else "skos:" + x


FIELD = {"label": "rdfs:label", "exact_synonym": "oio:hasExactSynonym", "narrow_synonym": "oio:hasNarrowSynonym",
         "related_synonym": "oio:hasRelatedSynonym", "broad_synonym": "oio:hasBroadSynonym"}
out = []
issues = []


def base(r):
    return dict(subject_label=r.label_en, subject_type="rdfs literal", subject_label_ko=r.label_ko,
                kcd_code="" if pd.isna(r.kcd) else r.kcd, special_exemption_code=r.vcode, source_row=int(r.row_id.split(":")[1]))


rowidx = rows.set_index("row_id")

# 1. auto-accepted lexical
for _, a in auto.iterrows():
    r = rowidx.loc[a.row_id]; r.row_id = a.row_id
    d = base(r)
    d.update(predicate_id="skos:exactMatch", object_id=a.mondo_id, object_label=label.get(a.mondo_id, ""),
             object_match_field=FIELD[a.matched_field], mapping_justification="semapv:LexicalMatching",
             subject_preprocessing="normalization", match_string=a.variant_string,
             confidence=1.0 if a.matched_field == "label" else 0.95, mapping_tool=LEX_TOOL,
             match_method="lexical_label" if a.matched_field == "label" else "lexical_synonym",
             reliability="high", gap_class="none", comment="")
    if a.matched_field == "exact_synonym" and a.row_id in syn_audit.index:
        s = syn_audit.loc[a.row_id]
        if s.verdict == "corrected":
            d.update(predicate_id=P(s.predicate_id), object_id=s.object_id, object_label=label.get(s.object_id, ""),
                     object_match_field="", mapping_justification="semapv:CompositeMatching", mapping_tool=AGENT_TOOL,
                     confidence=float(s.confidence or 0.7), match_method="expert_judgement",
                     comment=f"Auto synonym match to {a.mondo_id} '{a.mondo_label}' corrected on review: {s.rationale}",
                     gap_class="none" if P(s.predicate_id) == "skos:exactMatch" else "no_exact_term")
        else:
            d["mapping_justification"] = "semapv:LexicalMatching"
            d["comment"] = "exact-synonym match confirmed on review"
            d["confidence"] = min(0.97, max(0.9, float(s.confidence or 0.95)))
        if s.get("mondo_synonym_issue", ""):
            d["comment"] += f" | Mondo QC: {s.mondo_synonym_issue}"
    out.append(d)

# 2. agent-reviewed
res = []
for f in sorted(glob.glob(os.path.join(REVIEW, "result_[0-9]*.tsv"))):
    t = pd.read_csv(f, sep="\t", keep_default_na=False, quoting=3, dtype=str)
    t["batch"] = os.path.basename(f)
    res.append(t)
res = pd.concat(res).drop_duplicates("row_id", keep="last").set_index("row_id")

for rid in rows.row_id:
    if rid in set(auto.row_id):
        continue
    r = rowidx.loc[rid]; r.row_id = rid
    d = base(r)
    if rid not in res.index:
        issues.append(f"{rid} missing from review results")
        d.update(predicate_id="skos:exactMatch", object_id="sssom:NoTermFound", object_label="", confidence=0.0,
                 mapping_justification="semapv:UnspecifiedMatching", mapping_tool=AGENT_TOOL, reliability="unreviewed",
                 comment="not reviewed")
        out.append(d)
        continue
    x = res.loc[rid]
    oid = x.object_id.strip()
    pred = P(x.predicate_id)
    if pred in ("sssom:NoTermFound", "NoTermFound") or oid in ("", "sssom:NoTermFound"):
        pred, oid = "skos:exactMatch", "sssom:NoTermFound"
    elif oid not in label:
        issues.append(f"{rid} unknown id {oid}")
    elif oid in obs:
        issues.append(f"{rid} obsolete id {oid}")
    # did the deterministic stage see this target? record lexical evidence if so
    lc = cand[(cand.row_id == rid) & (cand.mondo_id == oid) & (cand.route != "icd10_code")]
    lex = lc.sort_values(["level", "variant"]).iloc[0] if len(lc) else None
    conf = float(x.confidence or 0)
    d.update(predicate_id=pred, object_id=oid, object_label=label.get(oid, ""),
             object_match_field=FIELD.get(lex.matched_field, "") if lex is not None and lex.route == "direct" else "",
             mapping_justification="semapv:CompositeMatching",
             subject_preprocessing="" if lex is None else f"{lex.level}|{lex.variant}",
             match_string="" if lex is None else lex.variant_string,
             confidence=conf, mapping_tool=AGENT_TOOL, match_method=x.match_method,
             reliability="high" if conf >= 0.9 else "medium" if conf >= 0.75 else "low",
             gap_class=x.gap_class, gap_confidence=x.gap_confidence, gap_evidence=x.gap_evidence,
             extra_mappings=x.extra_mappings, evidence=x.evidence, comment=x.rationale)
    if oid == "sssom:NoTermFound":
        d["reliability"] = "n/a"
    out.append(d)
    # extra mappings as additional rows
    for em in [e.strip() for e in str(x.extra_mappings).split("|") if e.strip()]:
        parts = em.split(" ", 2)
        if len(parts) >= 2 and parts[1] in label and parts[1] not in obs and parts[1] != oid:
            e = base(r)
            e.update(predicate_id=P(parts[0]), object_id=parts[1], object_label=label[parts[1]],
                     mapping_justification="semapv:CompositeMatching", mapping_tool=AGENT_TOOL,
                     confidence=round(min(conf, 0.8), 2), match_method=x.match_method, reliability="secondary",
                     gap_class=x.gap_class, comment=f"secondary mapping (primary: {oid})")
            out.append(e)
        elif len(parts) >= 2 and parts[1] not in label:
            issues.append(f"{rid} extra mapping unknown id {parts[1]}")

df = pd.DataFrame(out)
cols = ["subject_label", "subject_type", "predicate_id", "object_id", "object_label", "object_match_field",
        "mapping_justification", "subject_preprocessing", "match_string", "confidence", "mapping_tool", "comment",
        "source_row", "subject_label_ko", "kcd_code", "special_exemption_code", "match_method", "reliability",
        "evidence", "gap_class", "gap_confidence", "gap_evidence"]
for c in cols:
    if c not in df:
        df[c] = ""
df = df[cols].fillna("")
df["confidence"] = df.confidence.map(lambda v: f"{float(v):.2f}" if str(v) != "" else "")
df = df.sort_values(["source_row", "reliability"], key=lambda s: s.map(lambda v: (v == "secondary")) if s.name == "reliability" else s)

ext = ["source_row", "subject_label_ko", "kcd_code", "special_exemption_code", "match_method", "reliability",
       "evidence", "gap_class", "gap_confidence", "gap_evidence"]
header = f"""# curie_map:
#   MONDO: http://purl.obolibrary.org/obo/MONDO_
#   semapv: https://w3id.org/semapv/vocab/
#   skos: http://www.w3.org/2004/02/skos/core#
#   oio: http://www.geneontology.org/formats/oboInOwl#
#   rdfs: http://www.w3.org/2000/01/rdf-schema#
#   sssom: https://w3id.org/sssom/
# mapping_set_id: https://github.com/monarch-initiative/mondo-ingest/raw/main/src/mappings/kr-helpline-mondo.sssom.tsv
# mapping_set_title: KDCA rare disease helpline list (2026-10-23 export) grounded to Mondo
# mapping_set_description: Literal-subject mappings of the 1389 English disease names in the Korean KDCA rare disease helpline list ([헬프라인]희귀질환목록_2026_10_23) to Mondo. Rows have no subject_id (the source list has no disease identifiers); source_row is the 1-based data row in the source spreadsheet (excluding the 2 header rows). Stage 1 deterministic lexical matching (normalisation, bracket/variant expansion, bridge through Orphanet/OMIM/DOID/NCIT/ICD xrefs); stage 2 LLM-agent adjudication of everything not unambiguously matched, with tool access to Mondo, source ontologies and the web. Not human-reviewed. The pipeline lives in src/scripts/kr_helpline/.
# object_source: {MONDO_VERSION}
# object_source_version: 2026-10-06
# license: https://creativecommons.org/licenses/by/4.0/
# mapping_date: 2026-10-23
# extension_definitions:
""" + "".join(f"#   - slot_name: {e}\n#     property: https://github.com/monarch-initiative/mondo-ingest/tree/main/src/scripts/kr_helpline#{e}\n#     type_hint: xsd:string\n" for e in ext)
path = OUTPUT
with open(path, "w") as f:
    f.write(header)
    df.to_csv(f, sep="\t", index=False)
print("wrote", path, len(df), "rows;", df.source_row.nunique(), "subjects")
print("issues:", len(issues)); print("\n".join(issues[:50]))
prim = df[df.reliability != "secondary"]
print(prim.predicate_id.value_counts())
print(prim.reliability.value_counts())
print(prim.gap_class.value_counts())
