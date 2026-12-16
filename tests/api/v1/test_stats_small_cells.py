"""
Small-cell suppression in /stats/overview and its CSV export (product
decision 2026-12-11).

A count from 1 to SMALL_CELL_THRESHOLD - 1 (5) could point to a child in a
small organization or a short window, so it is not shown: null in the totals
and the trend, folded into ``*_others`` in the lists. Zero and counts at or
above the threshold are shown. All data is synthetic.
"""

import csv
import io
from datetime import date

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.db.models import UserRole
from app.services.stats_service import (
    MAX_NATIONALITIES,
    SMALL_CELL_THRESHOLD,
    build_overview,
)
from tests.api.v1.test_stats import (
    _allergy,
    _authenticate,
    _dose,
    _now,
    _org,
    _patient,
    _user,
    _utc,
)

NOW = _now(2026, 7, 9)
MINOR = date(2020, 1, 1)
ADULT = date(1990, 1, 1)


def _patients(db, org, count, *, day=2, month=7, birth_date=None,
              nationality=None, record=None):
    for _ in range(count):
        _patient(db, org, created_at=_utc(2026, month, day), birth_date=birth_date,
                 nationality=nationality, record=record)


def test_the_threshold_is_five():
    assert SMALL_CELL_THRESHOLD == 5


# ============================================================================
# Totals
# ============================================================================


def test_small_totals_are_null_and_zero_is_shown(db_session: Session):
    org = _org(db_session, "Org A")
    _patients(db_session, org, 2, birth_date=MINOR,
              record={"vaccinationRecord": [_dose("2026-07-03")]})

    totals = build_overview(db_session, organization_id=org.id, now=NOW).totals

    assert totals.patients is None
    assert totals.patients_with_birth_date is None
    assert totals.minors is None
    assert totals.minors_pct is None  # 2 of 2 would give the count back
    assert totals.vaccine_doses is None
    assert totals.encounters == 0
    assert totals.allergies == 0


def test_counts_at_the_threshold_are_shown(db_session: Session):
    org = _org(db_session, "Org A")
    _patients(db_session, org, 5, birth_date=MINOR)

    totals = build_overview(db_session, organization_id=org.id, now=NOW).totals

    assert (totals.patients, totals.minors, totals.minors_pct) == (5, 5, 100.0)


def test_the_minors_percentage_is_hidden_with_few_minors(db_session: Session):
    org = _org(db_session, "Org A")
    _patients(db_session, org, 2, birth_date=MINOR)
    _patients(db_session, org, 8, birth_date=ADULT)

    totals = build_overview(db_session, organization_id=org.id, now=NOW).totals

    assert (totals.patients, totals.patients_with_birth_date) == (10, 10)
    assert totals.minors is None
    assert totals.minors_pct is None


# ============================================================================
# Lists
# ============================================================================


def test_small_nationalities_go_to_others_and_a_small_others_is_null(db_session: Session):
    org = _org(db_session, "Org A")
    _patients(db_session, org, 6, nationality="VEN")
    _patients(db_session, org, 5, nationality="COL")
    _patients(db_session, org, 1, nationality="ECU")
    _patients(db_session, org, 2, nationality="PER")

    result = build_overview(db_session, organization_id=org.id, now=NOW)

    assert [(n.code, n.count) for n in result.nationalities] == [("VEN", 6), ("COL", 5)]
    assert result.nationalities_others is None  # 3, from two hidden countries


def test_others_is_shown_once_it_reaches_the_threshold(db_session: Session):
    org = _org(db_session, "Org A")
    _patients(db_session, org, 6, nationality="VEN")
    _patients(db_session, org, 3, nationality="ECU")
    _patients(db_session, org, 3, nationality="PER")

    result = build_overview(db_session, organization_id=org.id, now=NOW)

    assert [n.code for n in result.nationalities] == ["VEN"]
    assert result.nationalities_others == 6


def test_the_list_limit_still_folds_into_others(db_session: Session):
    org = _org(db_session, "Org A")
    for index in range(MAX_NATIONALITIES + 1):
        _patients(db_session, org, 5, nationality=f"C{index:02d}")

    result = build_overview(db_session, organization_id=org.id, now=NOW)

    assert len(result.nationalities) == MAX_NATIONALITIES
    assert result.nationalities_others == 5


def test_a_small_allergy_is_not_listed(db_session: Session):
    org = _org(db_session, "Org A")
    _patients(db_session, org, 5, record={"allergies": [_allergy("Polen", "03")]})
    _patients(db_session, org, 1, record={"allergies": [_allergy("Penicilina", "01")]})

    result = build_overview(db_session, organization_id=org.id, now=NOW)

    assert [(a.allergen, a.count) for a in result.allergies] == [("Polen", 5)]
    assert result.allergies_others is None
    assert result.totals.allergies == 6


def test_a_small_vaccine_is_not_listed(db_session: Session):
    org = _org(db_session, "Org A")
    doses = [_dose("2026-07-03", code="03", name="Triple viral") for _ in range(5)]
    doses += [_dose("2026-07-03", code="141", name="Influenza") for _ in range(2)]
    _patients(db_session, org, 1, record={"vaccinationRecord": doses})

    result = build_overview(db_session, organization_id=org.id, now=NOW)

    assert [(v.code, v.count) for v in result.vaccines] == [("03", 5)]
    assert result.vaccines_others is None
    assert result.totals.vaccine_doses == 7


def test_no_small_entries_leaves_others_at_zero(db_session: Session):
    org = _org(db_session, "Org A")
    _patients(db_session, org, 5, nationality="VEN")

    result = build_overview(db_session, organization_id=org.id, now=NOW)

    assert (result.nationalities_others, result.vaccines_others, result.allergies_others) == (0, 0, 0)


# ============================================================================
# Trend
# ============================================================================


def test_a_small_trend_count_hides_the_change(db_session: Session):
    org = _org(db_session, "Org A")
    _patients(db_session, org, 2, day=2, month=7)
    _patients(db_session, org, 6, day=3, month=6)

    trend = build_overview(db_session, organization_id=org.id, now=NOW).trend

    assert (trend.patients.current, trend.patients.previous) == (None, 6)
    assert trend.patients.delta_pct is None


def test_a_trend_above_the_threshold_keeps_the_change(db_session: Session):
    org = _org(db_session, "Org A")
    _patients(db_session, org, 6, day=2, month=7)
    _patients(db_session, org, 5, day=3, month=6)

    trend = build_overview(db_session, organization_id=org.id, now=NOW).trend

    assert (trend.patients.current, trend.patients.previous) == (6, 5)
    assert trend.patients.delta_pct == 20.0


# ============================================================================
# API: JSON and CSV
# ============================================================================


def _admin(db_session: Session):
    org = _org(db_session, "Brigada Norte")
    _authenticate(_user(db_session, org, UserRole.org_admin, "admin@norte.org"))
    return org


def test_the_json_says_the_threshold_and_sends_null(client: TestClient, db_session: Session):
    org = _admin(db_session)
    _patients(db_session, org, 2, nationality="ECU")

    body = client.get("/api/v1/stats/overview").json()

    assert body["small_cell_threshold"] == 5
    assert body["totals"]["patients"] is None
    assert body["nationalities"] == []
    assert body["nationalities_others"] is None


def _csv_rows(response) -> list[list[str]]:
    text = response.content.decode("utf-8")
    assert text.startswith("﻿")
    return list(csv.reader(io.StringIO(text[1:])))


def test_the_csv_has_the_same_figures_with_small_counts_as_less_than_five(
    client: TestClient, db_session: Session
):
    org = _admin(db_session)
    _patients(db_session, org, 6, birth_date=MINOR, nationality="VEN")
    _patients(db_session, org, 1, birth_date=ADULT, nationality="ECU")

    response = client.get(
        "/api/v1/stats/overview.csv",
        params={"date_from": "2026-07-01", "date_to": "2026-07-31"},
    )

    assert response.status_code == 200
    assert response.headers["content-type"] == "text/csv; charset=utf-8"
    assert response.headers["content-disposition"] == (
        'attachment; filename="hwb-estadisticas_2026-07-01_2026-07-31.csv"'
    )
    rows = _csv_rows(response)
    assert rows[0] == ["section", "key", "name", "value"]
    cells = {(section, key): value for section, key, _, value in rows[1:]}
    assert cells[("meta", "organization_name")] == "Brigada Norte"
    assert cells[("meta", "date_from")] == "2026-07-01"
    assert cells[("meta", "small_cell_threshold")] == "5"
    assert cells[("meta", "trend_period")] == "custom"
    assert cells[("totals", "patients")] == "7"
    assert cells[("totals", "minors")] == "6"
    assert cells[("totals", "minors_pct")] == "85.71"
    assert cells[("totals", "encounters")] == "0"
    assert cells[("trend_patients", "current")] == "7"
    assert cells[("trend_patients", "delta_pct")] == ""  # nothing before
    assert cells[("nationalities", "VEN")] == "6"
    assert ("nationalities", "ECU") not in cells
    assert cells[("nationalities", "others")] == "<5"


def test_the_csv_neutralises_spreadsheet_formulas(client: TestClient, db_session: Session):
    org = _admin(db_session)
    doses = [_dose("2026-07-03", code="=1+1", name='=HYPERLINK("http://x")')
             for _ in range(5)]
    _patients(db_session, org, 5, record={
        "vaccinationRecord": doses, "allergies": [_allergy("@SUM(A1)", "06")],
    })

    rows = _csv_rows(client.get("/api/v1/stats/overview.csv"))

    vaccine = next(row for row in rows if row[0] == "vaccines" and row[1] != "others")
    assert vaccine[1:3] == ["'=1+1", "'=HYPERLINK(\"http://x\")"]
    allergy = next(row for row in rows if row[0] == "allergies" and row[1] != "others")
    assert allergy[2] == "'@SUM(A1)"


def test_the_csv_without_dates_names_the_file_up_to_today(
    client: TestClient, db_session: Session
):
    _admin(db_session)

    response = client.get("/api/v1/stats/overview.csv")

    today = response.headers["content-disposition"].split("inicio_")[1][:10]
    assert date.fromisoformat(today)
    cells = {(row[0], row[1]): row[3] for row in _csv_rows(response)[1:]}
    assert cells[("meta", "date_from")] == ""
    assert cells[("totals", "patients")] == "0"


def test_the_superadmin_csv_covers_every_organization(client: TestClient, db_session: Session):
    org = _org(db_session, "Org A")
    _authenticate(_user(db_session, org, UserRole.superadmin, "sa@hwb.org"))

    cells = {(row[0], row[1]): row[3]
             for row in _csv_rows(client.get("/api/v1/stats/overview.csv"))[1:]}

    assert cells[("meta", "organization_id")] == ""
    assert cells[("meta", "organization_name")] == ""


def test_the_csv_keeps_the_json_rules(client: TestClient, db_session: Session):
    org = _org(db_session, "Clinic A")
    _authenticate(_user(db_session, org, UserRole.doctor, "doctor@a.org"))

    assert client.get("/api/v1/stats/overview.csv").status_code == 403
