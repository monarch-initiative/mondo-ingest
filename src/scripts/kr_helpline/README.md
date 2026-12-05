# KDCA rare disease helpline list → Mondo

Grounds the 1,389 English disease names of the Korean KDCA rare disease helpline export
(`[헬프라인]희귀질환목록_<date>.xlsx`) to Mondo. The list carries no disease identifiers (the
KCD code is a shared ICD-10 code, the V-code is an insurance exemption bucket), so the output is a
literal-subject SSSOM file: `subject_label` + `subject_type: rdfs literal`, no `subject_id`.

Output: [`src/mappings/kr-helpline-mondo.sssom.tsv`](../../mappings/kr-helpline-mondo.sssom.tsv)

## Pipeline

| Step | Script | What it does |
|---|---|---|
| 0 | — | Put the xlsx into `src/ontology/tmp/kr-helpline/`, download `mondo.owl` there and build `mondo.db` with the `%.db` rule of `mondo-ingest.Makefile` (in ODK: `make -f mondo-ingest.Makefile tmp/kr-helpline/mondo.db`). The xref bridge also needs `src/ontology/tmp/mondo-ingest.db` from the regular pipeline. |
| 1 | `candidates.py` | Deterministic candidates: normalisation (British/US, possessives, Unicode Roman numerals, `X related` → `X-related`), bracket expansion, matching on label and all synonym scopes, word-bag matching, bridge via Orphanet/OMIM/DOID/NCIT/ICD-10/ICD-11 labels → Mondo xrefs, KCD code → Mondo ICD-10 xrefs as context. |
| 2 | `triage.py` | Auto-accepts rows whose full name hits exactly one Mondo term on its label or an exact synonym; writes review packets (45 rows each) for everything else. |
| 3 | agents | One agent per packet follows [`REVIEW_INSTRUCTIONS.md`](REVIEW_INSTRUCTIONS.md) using `mq.py` and the web, and writes `review/result_NN.tsv`. A separate audit of the exact-synonym auto-accepts writes `review/result_synaudit.tsv`. |
| 4 | `assemble.py` | Merges auto-accepts, audit and verdicts; rejects unknown/obsolete Mondo IDs; refreshes object labels from Mondo; writes the SSSOM file. |

Steps 1, 2 and 4 are deterministic and rerunnable; step 3 is not, which is why its verdicts are versioned in `review/`.

`mq.py` is the Mondo query tool the agents use (`search`, `src`, `gene`, `icd`, `xref`, `term`).

## Extension columns

| Column | Meaning |
|---|---|
| `source_row` | 1-based data row in the source spreadsheet |
| `subject_label_ko` | Korean disease name |
| `kcd_code` | Korean ICD-10 code (blank for 463 rows) |
| `special_exemption_code` | V-code (`V900` generic rare disease, `V901` chromosomal anomaly, …) |
| `match_method` | `lexical_label`, `lexical_synonym`, `lexical_variant`, `xref_bridge`, `gene_lookup`, `expert_judgement`, `web_research` |
| `reliability` | `high` (≥ 0.9), `medium` (≥ 0.75), `low`, or `secondary` for additional mappings of the same name |
| `evidence` | Tool hits backing the mapping |
| `gap_class` | Why there is no exact match: `icd_subdivision`, `gene_umbrella`, `chromosome_region`, `true_gap`, `unclear`, `no_exact_term`; `none` for exact matches |
| `gap_confidence`, `gap_evidence` | For `true_gap`: confidence that the entity is real and absent from Mondo, and the external evidence |

`semapv:LexicalMatching` marks deterministic matches; `semapv:CompositeMatching` marks rows decided by an LLM agent. None of the mappings has been reviewed by a human.
