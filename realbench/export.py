"""Export the deterministic public fixture corpus for inspection or import."""

from dataclasses import asdict
import json
from pathlib import Path
import sys

from .corpus import CASES, DOCS, ERP, ROWS, TABLES, VERSION, WIKI

def case_record(case):
    record = asdict(case)
    if not case.input_documents:
        del record["input_documents"]
    return record

def export(destination):
    root = Path(destination)
    root.mkdir(exist_ok=True, parents=True)
    bundles = {
        "warehouse": {"schema": TABLES, "rows": ROWS},
        "business-central": ERP,
        "documents": DOCS,
        "wiki-pages": WIKI,
        "cases-and-reference-answers": [case_record(case) for case in CASES],
    }
    for name, artifact in bundles.items():
        (root / f"{name}.json").write_text(json.dumps(
            {"dataset": VERSION, "data": artifact}, indent=2, default=str, ensure_ascii=False
        ) + "\n")

if __name__ == "__main__":
    export(sys.argv[1] if len(sys.argv) > 1 else "data")
