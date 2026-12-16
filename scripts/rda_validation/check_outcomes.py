"""
Summarise the HL7 validator's output and fail on new errors.

    python3 scripts/rda_validation/check_outcomes.py <validator-output.json> \
        [--baseline scripts/rda_validation/known_errors.txt] [--write-baseline]

The validator writes one OperationOutcome per file, or a Bundle of them. Every
issue is printed with its severity and location.

The errors already known (docs/architecture/fhir-rda.md § 5.1) are listed in
the baseline, one normalised line each: ids, UUIDs and list indexes are blanked
so a line does not depend on the run. They come in three groups: HWB's own,
those no bundle can avoid because the guide contradicts itself, and those that
only follow from another error (a reference to a resource that has one). Only
the first group measures what is left to do. An error in the baseline is reported as
known; an error that is not makes the exit code 1, so the bundles cannot get
worse while the known ones are fixed. A known error that no longer occurs is
reported, to be removed from the baseline. --write-baseline rewrites it with
the errors of this run.
"""
import argparse
import json
import re
import sys
from collections import Counter
from pathlib import Path

HEADER = (
    "# RDA profile errors known (guide 1.0.3, validator 7.0.6).\n"
    "# Written by check_outcomes.py --write-baseline; one normalised error per line.\n"
    "# Remove a line when its error is fixed; never add one to make CI pass\n"
    "# without saying why in the pull request.\n"
)

_UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
_INDEX = re.compile(r"\[\d+\]")
_NUMBERED_ID = re.compile(r"\b([A-Z][A-Za-z]+)-\d+\b")


OWN, GUIDE, DERIVED = "own", "guide", "derived"
GROUP_TITLES = {
    OWN: "HWB's own: what is left to do",
    GUIDE: "The guide contradicts itself: no bundle can avoid them",
    DERIVED: "They follow from another error in this list",
}

#: The guide 1.0.3 requires each of these and refuses it somewhere else.
_GUIDE_DEFECTS = re.compile(
    # Required in Patient.gender and in Encounter.diagnosis; their declared
    # contexts are Patient and Procedure.
    r"Extension(BiologicalGender|DiagnosisType) v[\d.]+ is not allowed to be used at this point"
    # An invariant with a function FHIRPath does not have.
    r"|The name toDate is not a known function name"
    # A closed slicing whose discriminator has no fixed value.
    r"|Could not match discriminator \(type\) for slice Encounter\.participant:AttenderPhysician"
)

#: A resource with an error matches no profile, so every reference to it and
#: its slice of the bundle fail too.
_CONSEQUENCES = re.compile(
    r"Unable to find a profile match for"
    r"|This element does not match any known slice defined in the profile"
    r"|Slice 'Bundle\.entry:(Composition|Patient|Practitioner)Resource': a matching slice is required"
)


def group(error: str) -> str:
    if _GUIDE_DEFECTS.search(error):
        return GUIDE
    return DERIVED if _CONSEQUENCES.search(error) else OWN


def grouped(errors: set[str]) -> dict[str, list[str]]:
    return {name: sorted(e for e in errors if group(e) == name) for name in GROUP_TITLES}


def counts(errors: set[str]) -> str:
    by_group = grouped(errors)
    return (
        f"{len(errors)} known: {len(by_group[OWN])} of HWB, {len(by_group[GUIDE])} of the guide, "
        f"{len(by_group[DERIVED])} that follow from another"
    )


def normalise(text: str) -> str:
    text = _UUID.sub("<uuid>", text)
    text = _INDEX.sub("[n]", text)
    return _NUMBERED_ID.sub(r"\1-n", text)


def _outcomes(document: dict) -> list:
    if document.get("resourceType") == "Bundle":
        return [entry["resource"] for entry in document.get("entry", [])]
    return [document]


def _source(outcome: dict) -> str:
    for extension in outcome.get("extension", []):
        if extension.get("url", "").endswith("operationoutcome-file"):
            return Path(extension.get("valueString", "?")).name
    return "?"


def _issues(document: dict):
    for outcome in _outcomes(document):
        source = _source(outcome)
        for issue in outcome.get("issue", []):
            where = ", ".join(issue.get("expression") or issue.get("location") or [])
            text = (issue.get("details") or {}).get("text") or issue.get("diagnostics", "")
            yield source, issue.get("severity", "?"), where, text


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("report")
    parser.add_argument("--baseline")
    parser.add_argument("--write-baseline", action="store_true")
    args = parser.parse_args()

    document = json.loads(Path(args.report).read_text(encoding="utf-8"))
    known: set[str] = set()
    if args.baseline and Path(args.baseline).exists() and not args.write_baseline:
        known = {
            line for line in Path(args.baseline).read_text(encoding="utf-8").splitlines()
            if line and not line.startswith("#")
        }

    totals: Counter = Counter()
    seen: set[str] = set()
    new: list[str] = []
    for source, severity, where, text in _issues(document):
        totals[severity] += 1
        label = severity.upper()
        if severity in ("error", "fatal"):
            key = normalise(f"{source} | {where} | {text}")
            seen.add(key)
            if key in known:
                label = "known " + severity
            else:
                new.append(key)
        print(f"  {label:13} {source} {where}: {text}")

    print("Totals:", dict(totals))
    if args.write_baseline:
        sections = [
            f"#\n# {GROUP_TITLES[name]} ({len(errors)}).\n" + "".join(f"{e}\n" for e in errors)
            for name, errors in grouped(seen).items()
        ]
        Path(args.baseline).write_text(HEADER + "".join(sections), encoding="utf-8")
        print(f"Baseline written ({counts(seen)}).")
        return 0
    gone = sorted(known - seen)
    if gone:
        print(f"{len(gone)} known errors no longer occur; remove them from the baseline:")
        for key in gone:
            print("  -", key)
    if new:
        print(f"{len(new)} NEW errors (not in the baseline):")
        for key in sorted(set(new)):
            print("  +", key)
        return 1
    print(f"No new errors ({counts(seen)}).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
