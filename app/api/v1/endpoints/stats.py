import logging
from datetime import date
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.db.models import Organization, User, UserRole
from app.db.session import get_db
from app.schemas.stats import StatsOverviewResponse
from app.services.stats_service import build_overview, overview_to_csv

logger = logging.getLogger(__name__)
router = APIRouter()

# Reporting windows are clamped to a sane range (see get_stats_overview).
_MIN_REPORT_DATE = date(1900, 1, 1)
_MAX_REPORT_DATE = date(2100, 12, 31)


_ORGANIZATION_ID_QUERY = Query(
    None,
    description=(
        "Restrict the figures to one organization. Superadmins may omit it "
        "to aggregate across all of them. Ignored for org admins, who are "
        "always scoped to their own organization."
    ),
)
_DATE_FROM_QUERY = Query(None, description="Inclusive lower bound of the reporting window")
_DATE_TO_QUERY = Query(None, description="Inclusive upper bound of the reporting window")


@router.get("/overview", response_model=StatsOverviewResponse)
def get_stats_overview(
    organization_id: Optional[str] = _ORGANIZATION_ID_QUERY,
    date_from: Optional[date] = _DATE_FROM_QUERY,
    date_to: Optional[date] = _DATE_TO_QUERY,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Consolidated, aggregate-only statistics for brigade reporting.

    **Scope by role:**
    - `superadmin`: all organizations by default; one organization when
      `organization_id` is supplied.
    - `org_admin`: always their own organization. Any `organization_id` in the
      query string is ignored rather than rejected, mirroring how user creation
      pins the tenant regardless of the caller's input.
    - `doctor` / `nurse`: access denied.

    **Window semantics.** Patient counts, minors, nationalities and allergies
    are counted for patients *registered* inside the window. Vaccine doses and
    encounters are counted by the date of the clinical event itself, so a dose
    applied during the window to a patient enrolled earlier is still reported.
    Only doses with status `completed` are counted.

    **Trend.** With no `date_from`, the response compares month-to-date against
    the same elapsed span of the previous month. With a `date_from`, it compares
    the requested window against the window of equal length immediately before
    it. `delta_pct` is `null` when the previous period is empty.

    **Privacy.** The response carries no patient identifiers. In a small
    organization or a short window, a small count can still point to a child,
    so counts from 1 to `small_cell_threshold` - 1 (5) are suppressed: they
    come back as `null`, and list entries below the threshold are summed into
    `*_others`. Zero and counts at or above the threshold are shown. A
    percentage or change computed from a suppressed count is `null` too.

    **Responses:**
    - `200`: Aggregated statistics.
    - `400`: `date_from` is later than `date_to`.
    - `403`: Caller is a `doctor` or `nurse`.
    - `404`: Requested organization does not exist.
    - `422`: A date falls outside 1900-01-01 … 2100-12-31.
    """
    return _overview(db, current_user, organization_id, date_from, date_to)


@router.get(
    "/overview.csv",
    response_class=Response,
    responses={200: {"content": {"text/csv": {}}, "description": "The overview as CSV."}},
)
def get_stats_overview_csv(
    organization_id: Optional[str] = _ORGANIZATION_ID_QUERY,
    date_from: Optional[date] = _DATE_FROM_QUERY,
    date_to: Optional[date] = _DATE_TO_QUERY,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    The same figures as `/overview`, with the same roles, filters, errors and
    suppression, as a CSV file to open in a spreadsheet.

    One value per row, with the columns `section, key, name, value`:

    - `meta`: organization, window, generation time, threshold, trend period.
    - `totals`, and `trend_patients` / `trend_vaccine_doses` / `trend_encounters`
      with `current`, `previous` and `delta_pct`.
    - `vaccines` (key = code, name = vaccine), `allergies` (key = category,
      name = allergen) and `nationalities` (key = code), each ending with an
      `others` row.

    A suppressed count is written `<5`; a percentage or change with no value is
    empty. UTF-8 with a byte order mark, comma-separated. Text that would start
    a spreadsheet formula (`=`, `+`, `-`, `@`) is prefixed with `'`.
    """
    overview = _overview(db, current_user, organization_id, date_from, date_to)
    window = f"{date_from or 'inicio'}_{date_to or overview.generated_at.date()}"
    return Response(
        content=overview_to_csv(overview),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="hwb-estadisticas_{window}.csv"'},
    )


def _overview(
    db: Session,
    current_user: User,
    organization_id: Optional[str],
    date_from: Optional[date],
    date_to: Optional[date],
) -> StatsOverviewResponse:
    """Role, date and organization checks shared by the JSON and the CSV."""
    if current_user.role not in {UserRole.superadmin, UserRole.org_admin}:
        logger.warning(
            "Unauthorized stats access attempt by actor_id=%s", current_user.id
        )
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Not enough privileges to view statistics.",
        )

    for bound in (date_from, date_to):
        if bound is not None and not (_MIN_REPORT_DATE <= bound <= _MAX_REPORT_DATE):
            # The trend window is derived by date arithmetic, which overflows
            # near date.min / date.max; no real report needs such bounds.
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=(
                    f"Dates must be between {_MIN_REPORT_DATE.isoformat()} "
                    f"and {_MAX_REPORT_DATE.isoformat()}."
                ),
            )

    if date_from is not None and date_to is not None and date_from > date_to:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="'date_from' cannot be later than 'date_to'.",
        )

    if current_user.role == UserRole.org_admin:
        # Pin the tenant to the caller's own organization, regardless of input.
        target_org_id: Optional[str] = current_user.organization_id
    else:
        target_org_id = organization_id

    organization_name: Optional[str] = None
    if target_org_id is not None:
        organization = (
            db.query(Organization).filter(Organization.id == target_org_id).first()
        )
        if organization is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Organization not found.",
            )
        organization_name = organization.name

    return build_overview(
        db,
        organization_id=target_org_id,
        organization_name=organization_name,
        date_from=date_from,
        date_to=date_to,
    )
