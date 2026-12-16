"""The CI check of the RDA profiles: how it groups the errors and when it fails."""
import json
import sys

import pytest

from scripts.rda_validation import check_outcomes
from scripts.rda_validation.check_outcomes import DERIVED, GUIDE, OWN, group

OWN_ERROR = "Practitioner.qualification: minimum required = 1, but only found 0"
GUIDE_ERROR = (
    "The extension https://fhir.minsalud.gov.co/rda/StructureDefinition/ExtensionBiologicalGender"
    "|1.0.3 is not allowed to be used at this point"
).replace("|", " v")
DERIVED_ERROR = "Unable to find a profile match for urn:uuid:x among choices: PatientRDA"


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (OWN_ERROR, OWN),
        (GUIDE_ERROR, GUIDE),
        ("Error @1, 14: The name toDate is not a known function name", GUIDE),
        (DERIVED_ERROR, DERIVED),
        ("Slice 'Bundle.entry:PatientResource': a matching slice is required, but not found", DERIVED),
        # Nothing else explains a missing document: it is HWB's own.
        ("Slice 'Bundle.entry:DocumentReferenceResources': a matching slice is required", OWN),
    ],
)
def test_each_error_goes_to_its_group(error, expected):
    assert group(error) == expected


def _report(tmp_path, *texts):
    path = tmp_path / "report.json"
    path.write_text(json.dumps({
        "resourceType": "OperationOutcome",
        "issue": [{"severity": "error", "expression": ["Bundle"], "details": {"text": t}} for t in texts],
    }), encoding="utf-8")
    return str(path)


def _run(monkeypatch, *args):
    monkeypatch.setattr(sys, "argv", ["check_outcomes.py", *args])
    return check_outcomes.main()


def test_a_written_baseline_lists_the_groups_and_accepts_the_same_errors(tmp_path, monkeypatch, capsys):
    report = _report(tmp_path, OWN_ERROR, GUIDE_ERROR, DERIVED_ERROR)
    baseline = tmp_path / "known.txt"

    assert _run(monkeypatch, report, "--baseline", str(baseline), "--write-baseline") == 0
    assert "what is left to do (1)" in baseline.read_text(encoding="utf-8")

    assert _run(monkeypatch, report, "--baseline", str(baseline)) == 0
    assert "3 known: 1 of HWB, 1 of the guide, 1 that follow from another" in capsys.readouterr().out


def test_an_error_out_of_the_baseline_fails(tmp_path, monkeypatch):
    baseline = tmp_path / "known.txt"
    assert _run(monkeypatch, _report(tmp_path, OWN_ERROR), "--baseline", str(baseline), "--write-baseline") == 0
    worse = _report(tmp_path, OWN_ERROR, "Practitioner.active: minimum required = 1, but only found 0")
    assert _run(monkeypatch, worse, "--baseline", str(baseline)) == 1
