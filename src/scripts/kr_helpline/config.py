"""Shared paths for the KDCA rare disease helpline -> Mondo grounding pipeline."""
import glob
import os

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
ONTOLOGY_TMP = os.path.join(REPO, "src", "ontology", "tmp")

# Working data (gitignored): mondo.owl/mondo.db, candidates, triage output, review packets
WORK = os.environ.get("KR_HELPLINE_WORKDIR", os.path.join(ONTOLOGY_TMP, "kr-helpline"))
# Agent verdicts (versioned): one TSV per review batch + the synonym audit
REVIEW = os.path.join(HERE, "review")
# Source-ontology snapshot used for xref bridging (built by the regular mondo-ingest pipeline)
SOURCE_DB = os.path.join(ONTOLOGY_TMP, "mondo-ingest.db")
MONDO_DB = os.path.join(WORK, "mondo.db")
OUTPUT = os.path.join(REPO, "src", "mappings", "kr-helpline-mondo.sssom.tsv")


def source_xlsx():
    """The helpline export, e.g. [헬프라인]희귀질환목록_2026_10_23_05_21_59.xlsx (not versioned)."""
    if os.environ.get("KR_HELPLINE_XLSX"):
        return os.environ["KR_HELPLINE_XLSX"]
    hits = sorted(glob.glob(os.path.join(WORK, "*희귀질환목록*.xlsx")) + glob.glob(os.path.join(ONTOLOGY_TMP, "*희귀질환목록*.xlsx")))
    if not hits:
        raise FileNotFoundError(f"No helpline xlsx found in {WORK} or {ONTOLOGY_TMP}; set KR_HELPLINE_XLSX")
    return hits[-1]
