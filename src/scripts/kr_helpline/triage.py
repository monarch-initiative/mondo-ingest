"""Stage 2: triage. Auto-accept unambiguous high-quality lexical matches; everything else goes to review batches."""
import json
import os

import pandas as pd

from config import WORK

W = WORK + "/"
rows = pd.read_csv(W + "rows.tsv", sep="\t")
c = pd.read_csv(W + "candidates.tsv", sep="\t", keep_default_na=False)
lex = c[c.route != "icd10_code"]
icd = c[c.route == "icd10_code"]

auto, review = [], []
for _, r in rows.iterrows():
    cl = lex[lex.row_id == r.row_id]
    strong = cl[(cl.route == "direct") & (cl.level == "normalized") & (cl.variant == "full")
                & cl.matched_field.isin(["label", "exact_synonym"])]
    if strong.mondo_id.nunique() == 1:
        auto.append(strong.sort_values("matched_field", key=lambda s: s != "label").iloc[0].to_dict())
        continue
    review.append(r.row_id)

pd.DataFrame(auto).to_csv(W + "auto_accepted.tsv", sep="\t", index=False)
print("auto", len(auto), "review", len(review))

# review packets: row + all candidates (lexical + icd context)
os.makedirs(W + "batches", exist_ok=True)
packets = []
for rid in review:
    r = rows[rows.row_id == rid].iloc[0]
    cands = []
    for _, x in c[c.row_id == rid].iterrows():
        cands.append(f"{x.mondo_id} '{x.mondo_label}' via {x.route}"
                     + (f" {x.via_id} '{x.via_label}'" if x.via_id else "")
                     + (f" field={x.matched_field} level={x.level} variant={x.variant}" if x.route != "icd10_code" else ""))
    packets.append(dict(row_id=rid, label_en=r.label_en, label_ko=r.label_ko,
                        kcd=None if pd.isna(r.kcd) else r.kcd, vcode=r.vcode, category=r.category,
                        candidates=cands[:15]))
BATCH = 45
for i in range(0, len(packets), BATCH):
    with open(W + f"batches/batch_{i // BATCH + 1:02d}.json", "w") as f:
        json.dump(packets[i:i + BATCH], f, ensure_ascii=False, indent=1)
print("batches", (len(packets) + BATCH - 1) // BATCH)
