"""
Summarise the HL7 validator's output and fail on errors.

    python3 scripts/rda_validation/check_outcomes.py <validator-output.json>

The validator writes one OperationOutcome per file, or a Bundle of them. Every
issue is printed with its severity and location; errors and fatals make the
exit code 1. Warnings and information are shown but do not fail.
"""
import json
import sys
from collections import Counter


def _outcomes(document: dict) -> list:
    if document.get("resourceType") == "Bundle":
        return [entry["resource"] for entry in document.get("entry", [])]
    return [document]


def _source(outcome: dict) -> str:
    for extension in outcome.get("extension", []):
        if extension.get("url", "").endswith("operationoutcome-file"):
            return extension.get("valueString", "?")
    return "?"


def main(path: str) -> int:
    with open(path, encoding="utf-8") as handle:
        document = json.load(handle)
    totals: Counter = Counter()
    for outcome in _outcomes(document):
        print(f"== {_source(outcome)}")
        for issue in outcome.get("issue", []):
            severity = issue.get("severity", "?")
            totals[severity] += 1
            where = ", ".join(issue.get("expression") or issue.get("location") or [])
            text = (issue.get("details") or {}).get("text") or issue.get("diagnostics", "")
            print(f"  {severity.upper():11} {where}: {text}")
    print("Totals:", dict(totals))
    return 1 if totals["error"] or totals["fatal"] else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
