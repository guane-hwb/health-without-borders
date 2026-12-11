"""
Aggregated statistics service.

Computes the consolidated figures served by ``GET /api/v1/stats/overview``.

Design notes
------------
**Where the numbers live.** Patient counts, ages and nationalities sit in
relational columns and could be aggregated in SQL. Vaccines, allergies and
encounters live inside ``Patient.full_record_json``, which is a portable
``JSON`` column rather than Postgres ``JSONB`` — the test suite runs on SQLite,
so ``jsonb_array_elements`` is not available. Everything is therefore folded in
a single streaming pass over the scoped rows, projecting only the four columns
this module actually reads.

That is O(patients) per request. It is the right trade for brigade-sized
populations. Once a single organization grows past tens of thousands of
patients, the JSON-derived metrics should move to dedicated ``vaccinations``
and ``allergies`` tables populated at sync time.

**Two temporal anchors.** Filtering *rows* by ``created_at`` would drop every
dose applied during a brigade to a patient enrolled months earlier. So the row
scan is never date-filtered; instead each metric is tested against the window
using its own anchor:

===================  ===========================================
Metric               Anchor
===================  ===========================================
patients, minors,    ``Patient.created_at``  (cohort)
nationalities,
allergies
vaccine_doses        ``vaccinationRecord[].date``  (event)
encounters           ``medicalHistory[].startDateTime``  (event)
===================  ===========================================

Allergies carry no date of their own in the RDA schema, so they are necessarily
a cohort metric.

**Two organizational anchors.** Patients are global: the organization that
registered a child is often not the one that vaccinates or sees them. Cohort
metrics (patients, minors, nationalities, allergies) belong to the
organization that *registered* the patient. Acts (vaccine doses, encounters)
belong to the organization that *recorded* them — ``recordedByOrganizationId``,
stamped by the server on /sync since September 2026. Acts recorded before that
carry no attribution and fall back to the patient's organization, which is how
every act was counted before. Scoping to one organization therefore scans every
patient row (the acts may sit on anyone's record) and filters per item.

**Vaccine codes** are free text from the app; ``03``, ``3`` and `` 03 `` are
grouped as one code (numeric codes are zero-padded to two digits, others
upper-cased) until a catalog is agreed.

**Small cells.** A count from 1 to ``SMALL_CELL_THRESHOLD`` - 1 is not shown:
it is ``null`` in the totals and trend, and the list entries below the
threshold are folded into ``*_others``. In a small organization or a short
window, "1 patient from Ecuador" or "1 allergy to penicillin" can point to a
child. Zero is shown, since it points to no one; so is every count at or above
the threshold. A percentage or change computed from a suppressed count is
``null`` as well, since it would give the count back. Two residual risks are
documented, not handled: comparing overlapping windows (1-30 against 1-29),
and deriving a complement (adults = patients with a birth date - minors).

**Time zone.** ``created_at`` is stored as an aware UTC timestamp under
Postgres and as a naive UTC timestamp under SQLite. Clinical timestamps written
by the app are local wall-clock. Both are normalised to a *local calendar date*
before any comparison, which removes every offset question from the counting
logic and puts month boundaries where a Colombian user expects them.
"""

import csv
import io
import logging
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping
from datetime import date, datetime, timedelta, timezone, tzinfo
from typing import Any, Optional, Tuple

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.timezone import reporting_timezone
from app.db.models import Patient
from app.schemas.stats import (
    AllergyStat,
    NationalityStat,
    StatsOverviewResponse,
    StatsScope,
    StatsTotals,
    StatsTrend,
    StatsWindow,
    TrendMetric,
    VaccineStat,
)

logger = logging.getLogger(__name__)

# Bucket labels for records that carry no code.
UNCODED_VACCINE = "UNCODED"
UNKNOWN_NATIONALITY = "UNK"

# Only doses actually administered count. The app also records 'refused' and
# 'not_given', which would otherwise inflate "vaccines administered".
COMPLETED_VACCINE_STATUS = "completed"

# Fallback when an allergy entry has no category (AllergyCategory.OTRA).
DEFAULT_ALLERGY_CATEGORY = "06"

# Allergens are free text and can have a long tail; nationalities cannot, but a
# cap keeps the payload bounded either way. Truncated counts are summed into
# the corresponding `*_others` field rather than silently dropped.
MAX_ALLERGENS = 15
MAX_NATIONALITIES = 10

MINOR_AGE_YEARS = 18

# Counts from 1 to SMALL_CELL_THRESHOLD - 1 are suppressed (product decision
# 2026-12-11). 5 is a common convention in published health statistics, not a
# legal requirement.
SMALL_CELL_THRESHOLD = 5

# Rows are streamed rather than materialised: the JSON payloads are large.
YIELD_PER = 200

# An inclusive [start, end] calendar-date range. ``None`` means unbounded.
DateRange = Tuple[Optional[date], Optional[date]]


# ============================================================================
# Time helpers
# ============================================================================


# Shared with the FHIR builder, which reads naive clinical times in the same zone.
_resolve_tz = reporting_timezone


def _server_date(value: Optional[datetime], tz: tzinfo) -> Optional[date]:
    """Local calendar date of a server-generated timestamp (assumed UTC)."""
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(tz).date()


def _plain_date(value: Any) -> Optional[date]:
    """Parse a value that represents a calendar date with no time component."""
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        try:
            return date.fromisoformat(value[:10])
        except ValueError:
            return None
    return None


def _clinical_date(value: Any, tz: tzinfo) -> Optional[date]:
    """
    Local calendar date of a timestamp written by the clinical app.

    An offset-aware value is converted to the reporting zone. A naive value is
    taken at face value: it is the clinician's wall clock, not UTC.
    """
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        raw = value.strip()
        if raw.endswith(("Z", "z")):
            raw = f"{raw[:-1]}+00:00"
        try:
            parsed = datetime.fromisoformat(raw)
        except ValueError:
            return _plain_date(value)
    else:
        return _plain_date(value)

    if parsed.tzinfo is None:
        return parsed.date()
    return parsed.astimezone(tz).date()


def _within(value: Optional[date], window: DateRange) -> bool:
    """
    Whether ``value`` falls inside the inclusive ``window``.

    A fully open window matches everything, including records whose date could
    not be parsed — an unbounded query should report the whole history rather
    than quietly discard malformed rows. Once either bound is set, an unknown
    date cannot be placed and is excluded.
    """
    start, end = window
    if start is None and end is None:
        return True
    if value is None:
        return False
    if start is not None and value < start:
        return False
    if end is not None and value > end:
        return False
    return True


def _age_years(born: date, today: date) -> int:
    """Completed years between ``born`` and ``today``."""
    had_birthday = (today.month, today.day) >= (born.month, born.day)
    return today.year - born.year - (0 if had_birthday else 1)


def _month_trend_windows(today: date) -> Tuple[DateRange, DateRange]:
    """
    Month-to-date against the same elapsed span of the previous month.

    Comparing the first nine days of July against the whole of June would make
    every metric look like a collapse, so the previous span is truncated to the
    same number of elapsed days (clamped to the last day of that month, which
    matters for a 31st against February).
    """
    current_start = today.replace(day=1)
    elapsed_days = (today - current_start).days

    previous_end_of_month = current_start - timedelta(days=1)
    previous_start = previous_end_of_month.replace(day=1)
    previous_end = min(
        previous_start + timedelta(days=elapsed_days),
        previous_end_of_month,
    )
    return (current_start, today), (previous_start, previous_end)


def _custom_trend_windows(
    date_from: date, date_to: Optional[date], today: date
) -> Tuple[DateRange, DateRange]:
    """The requested window against the preceding window of equal length."""
    current_end = date_to or today
    span_days = (current_end - date_from).days

    previous_end = date_from - timedelta(days=1)
    previous_start = previous_end - timedelta(days=span_days)
    return (date_from, current_end), (previous_start, previous_end)


def _is_small(count: int) -> bool:
    """A count that could point to a person: from 1 to the threshold - 1."""
    return 0 < count < SMALL_CELL_THRESHOLD


def _shown(count: int) -> Optional[int]:
    """The count, or ``None`` when it is suppressed."""
    return None if _is_small(count) else count


def _trend_metric(current: int, previous: int) -> TrendMetric:
    """
    Build a trend metric. ``delta_pct`` is null when it is undefined (nothing
    before) or when either count is suppressed, since it would give it back.
    """
    delta = (
        round((current - previous) / previous * 100, 1)
        if previous > 0 and not (_is_small(current) or _is_small(previous))
        else None
    )
    return TrendMetric(current=_shown(current), previous=_shown(previous), delta_pct=delta)


def _iter_entries(value: Any) -> Iterable[Mapping[str, Any]]:
    """Yield the dict entries of a JSON list, tolerating a malformed payload."""
    if not isinstance(value, list):
        return ()
    return (item for item in value if isinstance(item, Mapping))


def _text(value: Any) -> str:
    """Normalise a JSON scalar to a stripped string."""
    return str(value).strip() if value is not None else ""


# ============================================================================
# Aggregation
# ============================================================================


class _Accumulator:
    """Mutable tallies folded over the scoped patient rows."""

    def __init__(self) -> None:
        self.patients = 0
        self.patients_with_birth_date = 0
        self.minors = 0
        self.allergies = 0
        self.vaccine_doses = 0
        self.encounters = 0

        # [current period, previous period]
        self.trend_patients = [0, 0]
        self.trend_vaccine_doses = [0, 0]
        self.trend_encounters = [0, 0]

        self.vaccine_counts: Counter = Counter()
        self.vaccine_names: dict[str, Counter] = defaultdict(Counter)

        # Keyed by (category, casefolded allergen) so that "Maní" and "maní"
        # collapse into one bucket.
        self.allergy_counts: Counter = Counter()
        self.allergy_labels: dict[tuple, Counter] = defaultdict(Counter)

        self.nationality_counts: Counter = Counter()


def _vaccine_code_key(code: str) -> str:
    """'03', '3' and ' 03 ' are one vaccine; non-numeric codes are upper-cased."""
    code = code.strip()
    return str(int(code)).zfill(2) if code.isdigit() else code.upper()


def _performed_by(entry: Mapping[str, Any], patient_org: Optional[str]) -> Optional[str]:
    """The organization an act is attributed to (see module notes)."""
    return _text(entry.get("recordedByOrganizationId")) or patient_org


# The parts of full_record_json that _fold_patient reads.
STATS_RECORD_KEYS = ("allergies", "vaccinationRecord", "medicalHistory")


def _fold_patient(
    acc: _Accumulator,
    *,
    scope_org: Optional[str] = None,
    patient_org: Optional[str] = None,
    created_local: Optional[date],
    birth_date: Optional[date],
    nationality_code: Optional[str],
    record: Any,
    today: date,
    tz: tzinfo,
    window: DateRange,
    current: DateRange,
    previous: DateRange,
) -> None:
    """
    Fold one patient row into ``acc``.

    ``scope_org`` restricts the figures to one organization: cohort metrics
    when it registered the patient, acts when it performed them. ``None``
    counts everything.
    """
    counts_cohort = scope_org is None or patient_org == scope_org
    in_window = counts_cohort and _within(created_local, window)

    if in_window:
        acc.patients += 1
        if birth_date is not None:
            acc.patients_with_birth_date += 1
            if _age_years(birth_date, today) < MINOR_AGE_YEARS:
                acc.minors += 1
        acc.nationality_counts[_text(nationality_code) or UNKNOWN_NATIONALITY] += 1

    if counts_cohort and _within(created_local, current):
        acc.trend_patients[0] += 1
    if counts_cohort and _within(created_local, previous):
        acc.trend_patients[1] += 1

    payload: Mapping[str, Any] = record if isinstance(record, Mapping) else {}

    # --- Allergies: cohort metric, no date of their own ---
    if in_window:
        for entry in _iter_entries(payload.get("allergies")):
            allergen = _text(entry.get("allergen"))
            if not allergen:
                continue
            category = _text(entry.get("category")) or DEFAULT_ALLERGY_CATEGORY
            key = (category, allergen.casefold())
            acc.allergy_counts[key] += 1
            acc.allergy_labels[key][allergen] += 1
            acc.allergies += 1

    # --- Vaccine doses: event metric, deduplicated per patient ---
    seen_doses: set[str] = set()
    for entry in _iter_entries(payload.get("vaccinationRecord")):
        if _text(entry.get("status")).lower() != COMPLETED_VACCINE_STATUS:
            continue
        if scope_org is not None and _performed_by(entry, patient_org) != scope_org:
            continue

        dose_id = _text(entry.get("vaccinationId"))
        if dose_id:
            if dose_id in seen_doses:
                continue
            seen_doses.add(dose_id)

        applied_on = _plain_date(entry.get("date"))
        if _within(applied_on, window):
            code = _vaccine_code_key(_text(entry.get("vaccineCode"))) or UNCODED_VACCINE
            name = _text(entry.get("vaccineName"))
            acc.vaccine_doses += 1
            acc.vaccine_counts[code] += 1
            if name:
                acc.vaccine_names[code][name] += 1
        if _within(applied_on, current):
            acc.trend_vaccine_doses[0] += 1
        if _within(applied_on, previous):
            acc.trend_vaccine_doses[1] += 1

    # --- Encounters: event metric, deduplicated per patient ---
    seen_encounters: set[str] = set()
    for entry in _iter_entries(payload.get("medicalHistory")):
        if scope_org is not None and _performed_by(entry, patient_org) != scope_org:
            continue
        encounter_id = _text(entry.get("encounterIdentifier"))
        if encounter_id:
            if encounter_id in seen_encounters:
                continue
            seen_encounters.add(encounter_id)

        started_on = _clinical_date(entry.get("startDateTime"), tz)
        if _within(started_on, window):
            acc.encounters += 1
        if _within(started_on, current):
            acc.trend_encounters[0] += 1
        if _within(started_on, previous):
            acc.trend_encounters[1] += 1


def _split_small(ordered: list, limit: Optional[int] = None) -> tuple[list, Optional[int]]:
    """
    Keep the ``(key, count)`` pairs at or above the threshold, up to ``limit``.
    The rest, small or past the limit, are summed into "others", which is
    itself suppressed when small. ``ordered`` is sorted by count, descending.
    """
    kept = [item for item in ordered if not _is_small(item[1])]
    if limit is not None:
        kept = kept[:limit]
    others = sum(count for _, count in ordered) - sum(count for _, count in kept)
    return kept, _shown(others)


def _build_vaccines(acc: _Accumulator) -> tuple[list[VaccineStat], Optional[int]]:
    ordered = sorted(acc.vaccine_counts.items(), key=lambda kv: (-kv[1], kv[0]))
    kept, others = _split_small(ordered)
    stats = []
    for code, count in kept:
        names = acc.vaccine_names.get(code)
        display = names.most_common(1)[0][0] if names else code
        stats.append(VaccineStat(code=code, name=display, count=count))
    return stats, others


def _build_allergies(acc: _Accumulator) -> tuple[list[AllergyStat], Optional[int]]:
    ordered = sorted(
        acc.allergy_counts.items(),
        key=lambda kv: (-kv[1], kv[0][1], kv[0][0]),
    )
    kept, others = _split_small(ordered, MAX_ALLERGENS)
    stats = [
        AllergyStat(
            allergen=acc.allergy_labels[key].most_common(1)[0][0],
            category=key[0],
            count=count,
        )
        for key, count in kept
    ]
    return stats, others


def _build_nationalities(acc: _Accumulator) -> tuple[list[NationalityStat], Optional[int]]:
    ordered = sorted(acc.nationality_counts.items(), key=lambda kv: (-kv[1], kv[0]))
    kept, others = _split_small(ordered, MAX_NATIONALITIES)
    stats = [NationalityStat(code=code, count=count) for code, count in kept]
    return stats, others


# ============================================================================
# Public entry point
# ============================================================================


def build_overview(
    db: Session,
    *,
    organization_id: Optional[str] = None,
    organization_name: Optional[str] = None,
    date_from: Optional[date] = None,
    date_to: Optional[date] = None,
    now: Optional[datetime] = None,
) -> StatsOverviewResponse:
    """
    Compute the consolidated statistics for a scope and date window.

    ``organization_id`` of ``None`` aggregates across every organization; the
    caller is responsible for having authorised that. ``now`` is injectable so
    that month-boundary behaviour can be tested deterministically instead of
    by patching ``datetime``.

    Trend semantics depend on the window:
      - no ``date_from``: month-to-date against the previous month (``"month"``)
      - ``date_from`` given: the window against the preceding window of equal
        length (``"custom"``)

    A lone ``date_to`` leaves the window open-ended on the left, so no equal
    length comparison exists and the monthly trend is reported instead.
    """
    tz = _resolve_tz()
    reference = now or datetime.now(timezone.utc)
    if reference.tzinfo is None:
        reference = reference.replace(tzinfo=timezone.utc)
    now_local = reference.astimezone(tz)
    today = now_local.date()

    window: DateRange = (date_from, date_to)
    if date_from is not None:
        trend_period = "custom"
        current, previous = _custom_trend_windows(date_from, date_to, today)
    else:
        trend_period = "month"
        current, previous = _month_trend_windows(today)

    # Not filtered by organization: acts performed by the scoped organization
    # can sit on a patient another organization registered.
    # Only the three lists the figures use are read out of full_record_json:
    # the whole record carries the consent signatures (up to 2 MB per
    # guardian) and every identity field, and each request used to load all
    # of it for every patient (backend audit 2026-11-04,
    # be-nov26-estadisticas-recorren-todos-los-registros).
    statement = select(
        Patient.organization_id,
        Patient.created_at,
        Patient.birth_date,
        Patient.nationality_code,
        *(Patient.full_record_json[key] for key in STATS_RECORD_KEYS),
    )

    acc = _Accumulator()
    rows = db.execute(statement.execution_options(yield_per=YIELD_PER))
    for patient_org, created_at, birth_date, nationality_code, *parts in rows:
        record = dict(zip(STATS_RECORD_KEYS, parts))
        _fold_patient(
            acc,
            scope_org=organization_id,
            patient_org=patient_org,
            created_local=_server_date(created_at, tz),
            birth_date=_plain_date(birth_date),
            nationality_code=nationality_code,
            record=record,
            today=today,
            tz=tz,
            window=window,
            current=current,
            previous=previous,
        )

    minors_pct: Optional[float]
    if _is_small(acc.minors) or _is_small(acc.patients_with_birth_date):
        minors_pct = None
    elif acc.patients_with_birth_date:
        minors_pct = round(acc.minors / acc.patients_with_birth_date * 100, 2)
    else:
        minors_pct = 0.0

    vaccines, vaccines_others = _build_vaccines(acc)
    allergies, allergies_others = _build_allergies(acc)
    nationalities, nationalities_others = _build_nationalities(acc)

    return StatsOverviewResponse(
        scope=StatsScope(
            organization_id=organization_id,
            organization_name=organization_name,
        ),
        generated_at=now_local,
        window=StatsWindow(date_from=date_from, date_to=date_to),
        totals=StatsTotals(
            patients=_shown(acc.patients),
            patients_with_birth_date=_shown(acc.patients_with_birth_date),
            minors=_shown(acc.minors),
            minors_pct=minors_pct,
            vaccine_doses=_shown(acc.vaccine_doses),
            allergies=_shown(acc.allergies),
            encounters=_shown(acc.encounters),
        ),
        trend=StatsTrend(
            period=trend_period,
            patients=_trend_metric(*acc.trend_patients),
            vaccine_doses=_trend_metric(*acc.trend_vaccine_doses),
            encounters=_trend_metric(*acc.trend_encounters),
        ),
        small_cell_threshold=SMALL_CELL_THRESHOLD,
        vaccines=vaccines,
        vaccines_others=vaccines_others,
        allergies=allergies,
        allergies_others=allergies_others,
        nationalities=nationalities,
        nationalities_others=nationalities_others,
    )


# ============================================================================
# CSV export
# ============================================================================

CSV_HEADER = ("section", "key", "name", "value")

# A spreadsheet runs a cell that starts with one of these as a formula. Vaccine
# names and codes, allergens and organization names are free text typed in the
# app, so they are prefixed with an apostrophe (OWASP, "CSV Injection").
_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def _text_cell(value: Optional[str]) -> str:
    text = value or ""
    return "'" + text if text.startswith(_FORMULA_PREFIXES) else text


def _count_cell(value: Optional[int], threshold: int) -> str:
    return f"<{threshold}" if value is None else str(value)


def _number_cell(value: Optional[float]) -> str:
    return "" if value is None else str(value)


def overview_to_csv(overview: StatsOverviewResponse) -> str:
    """
    The overview as CSV, one value per row: ``section, key, name, value``.

    A suppressed count is written ``<5`` (the threshold), a percentage or change
    with no value is left empty. The text starts with a UTF-8 byte order mark so
    that Excel reads the accents right.
    """
    k = overview.small_cell_threshold
    rows: list[tuple[str, str, str, str]] = [
        ("meta", "organization_id", "", _text_cell(overview.scope.organization_id)),
        ("meta", "organization_name", "", _text_cell(overview.scope.organization_name)),
        ("meta", "date_from", "", str(overview.window.date_from or "")),
        ("meta", "date_to", "", str(overview.window.date_to or "")),
        ("meta", "generated_at", "", overview.generated_at.isoformat()),
        ("meta", "small_cell_threshold", "", str(k)),
        ("meta", "trend_period", "", overview.trend.period),
    ]

    totals = overview.totals
    for key in ("patients", "patients_with_birth_date", "minors"):
        rows.append(("totals", key, "", _count_cell(getattr(totals, key), k)))
    rows.append(("totals", "minors_pct", "", _number_cell(totals.minors_pct)))
    for key in ("vaccine_doses", "allergies", "encounters"):
        rows.append(("totals", key, "", _count_cell(getattr(totals, key), k)))

    for key in ("patients", "vaccine_doses", "encounters"):
        metric: TrendMetric = getattr(overview.trend, key)
        rows.append((f"trend_{key}", "current", "", _count_cell(metric.current, k)))
        rows.append((f"trend_{key}", "previous", "", _count_cell(metric.previous, k)))
        rows.append((f"trend_{key}", "delta_pct", "", _number_cell(metric.delta_pct)))

    for vaccine in overview.vaccines:
        rows.append(("vaccines", _text_cell(vaccine.code), _text_cell(vaccine.name),
                     str(vaccine.count)))
    rows.append(("vaccines", "others", "", _count_cell(overview.vaccines_others, k)))

    for allergy in overview.allergies:
        rows.append(("allergies", allergy.category, _text_cell(allergy.allergen),
                     str(allergy.count)))
    rows.append(("allergies", "others", "", _count_cell(overview.allergies_others, k)))

    for nationality in overview.nationalities:
        rows.append(("nationalities", _text_cell(nationality.code), "", str(nationality.count)))
    rows.append(("nationalities", "others", "", _count_cell(overview.nationalities_others, k)))

    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\r\n")
    writer.writerow(CSV_HEADER)
    writer.writerows(rows)
    return "\ufeff" + buffer.getvalue()
