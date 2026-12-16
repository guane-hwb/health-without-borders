# Extracting Non-PII Data (DPG indicator 6)

**HWB's non-PII data is extracted through `GET /api/v1/stats/overview`, which returns aggregated
figures as JSON, and `GET /api/v1/stats/overview.csv`, the same figures as a CSV file.** Counts
small enough to point to a person are suppressed (see [Small counts](#small-counts)).

The [DPG Standard](https://github.com/DPGAlliance/DPG-Standard/blob/main/standard.md) asks
solutions that collect or generate non-PII data to allow extracting it in a non-proprietary format,
such as CSV or JSON files or an API.

## What is and is not non-PII here

| Data | Non-PII? | How to get it |
|---|---|---|
| Aggregated statistics: patients, minors, vaccine doses, encounters, allergies and nationalities, per organization and date window | Yes, as aggregates with small counts suppressed | This API, as JSON or CSV |
| Patient records and RDA bundles (FHIR R4) | **No**: they identify patients | Not covered by this indicator; protected under indicator 9a |
| Users and organizations | Users: no (names, emails, documents) | Admin API, not an extraction mechanism |
| WHO ICD-10/ICD-11 catalogs in `app/data/` | Third-party content | See [THIRD_PARTY_NOTICES.md](https://github.com/guane-hwb/health-without-borders/blob/develop/THIRD_PARTY_NOTICES.md) |

## Access

- **Who:** `superadmin` (all organizations, or one with `organization_id`) and `org_admin` (always
  their own organization). `doctor` and `nurse` get 403.
- **Authentication:** a bearer token from `POST /api/v1/login/access-token` (OAuth2 password form).
- **Parameters:** `organization_id` (superadmin only), `date_from` and `date_to` (`YYYY-MM-DD`,
  inclusive).
- **Format:** JSON (`/overview`) or CSV (`/overview.csv`), with the same parameters, roles and
  errors. The schema is published as OpenAPI at `/api/v1/openapi.json`, and the interactive
  documentation is at `/docs`.

```bash
TOKEN=$(curl -s -X POST "$HWB_API/api/v1/login/access-token" \
  -d "username=admin@example.org" -d "password=$HWB_PASSWORD" | jq -r .access_token)

curl -s "$HWB_API/api/v1/stats/overview?date_from=2026-11-01&date_to=2026-11-30" \
  -H "Authorization: Bearer $TOKEN" > overview.json

curl -s -OJ "$HWB_API/api/v1/stats/overview.csv?date_from=2026-11-01&date_to=2026-11-30" \
  -H "Authorization: Bearer $TOKEN"   # saves hwb-estadisticas_2026-11-01_2026-11-30.csv
```

## Response

Synthetic example:

```json
{
  "scope": {"organization_id": "8c0d6a52-0000-4000-8000-000000000001", "organization_name": "Brigada de ejemplo"},
  "generated_at": "2026-11-30T10:15:00",
  "window": {"date_from": "2026-11-01", "date_to": "2026-11-30"},
  "totals": {
    "patients": 120, "patients_with_birth_date": 118, "minors": 85, "minors_pct": 72.03,
    "vaccine_doses": 64, "allergies": 9, "encounters": 143
  },
  "small_cell_threshold": 5,
  "trend": {
    "period": "custom",
    "patients": {"current": 120, "previous": 95, "delta_pct": 26.3},
    "vaccine_doses": {"current": 64, "previous": 70, "delta_pct": -8.6},
    "encounters": {"current": 143, "previous": 0, "delta_pct": null}
  },
  "vaccines": [{"code": "UNCODED", "name": "Fiebre amarilla", "count": 34}, {"code": "08", "name": "Hepatitis B pediátrica", "count": 30}],
  "vaccines_others": 0,
  "allergies": [{"allergen": "Penicilina", "category": "01", "count": 6}],
  "allergies_others": null,
  "nationalities": [{"code": "VEN", "count": 90}, {"code": "COL", "count": 25}, {"code": "UNK", "count": 5}],
  "nationalities_others": 0
}
```

- **Cohort and event counts.** `patients`, `minors` and `allergies` count patients registered in
  the window. `vaccine_doses` (status `completed` only) and `encounters` count events whose own date
  falls in the window.
- **Codes.** Vaccines are grouped by CVX code (`UNCODED` when missing). Allergy categories are the
  Res. 866/2021 codes `01`–`06`. Nationalities are as stored, usually ISO 3166-1 alpha-3, or `UNK`.
- **Truncated lists.** The top 15 allergens and top 10 nationalities are listed, and only entries
  with a count of 5 or more. The rest are added into `vaccines_others`, `allergies_others` and
  `nationalities_others`. In the example, the 3 allergies left out of the list (9 - 6) are fewer
  than 5, so `allergies_others` is `null`.
- **Trend.** Without `date_from`, the trend compares month-to-date with the same days of the previous
  month. With `date_from`, it compares the window with the window of equal length before it.

## CSV

`/overview.csv` writes one value per row, with the columns `section, key, name, value`:

| section | key | name | value |
|---|---|---|---|
| `meta` | `organization_id`, `organization_name`, `date_from`, `date_to`, `generated_at`, `small_cell_threshold`, `trend_period` | | the value |
| `totals` | `patients`, `patients_with_birth_date`, `minors`, `minors_pct`, `vaccine_doses`, `allergies`, `encounters` | | the count |
| `trend_patients`, `trend_vaccine_doses`, `trend_encounters` | `current`, `previous`, `delta_pct` | | the count or change |
| `vaccines` | CVX code, or `others` | vaccine name | the count |
| `allergies` | category `01`–`06`, or `others` | allergen | the count |
| `nationalities` | code, or `others` | | the count |

A suppressed count is written `<5`; a percentage or change with no value is empty. The file is
UTF-8 with a byte order mark, so Excel shows the accents, and comma-separated. Vaccine names and
codes, allergens and organization names are free text: one that starts with `=`, `+`, `-` or `@`
is prefixed with `'`, so a spreadsheet does not run it as a formula.

## Small counts

In a small organization or a short window, "1 patient from Ecuador" or "1 allergy to penicillin"
can point to a child. So a count from 1 to 4 is not shown (product decision 2026-12-11):

- In `totals` and `trend`, it is `null` in the JSON and `<5` in the CSV.
- In the lists, entries below 5 are left out and summed into `*_others`, which is itself `null`
  when it is from 1 to 4.
- `minors_pct` and `delta_pct` are `null` when they are computed from a hidden count, since they
  would give it back.
- Zero is shown, since it points to no one, and so is every count of 5 or more.

5 is a common convention in published health statistics, not a legal requirement; it is the
`SMALL_CELL_THRESHOLD` constant in `app/services/stats_service.py`, and the response states it in
`small_cell_threshold`. The legal review may advise another value.

## Limitations

- **Residual risks of small counts.** Suppression hides a small count in one response, not across
  responses. Two overlapping windows (1–30 and 1–29 November) can be subtracted to recover a hidden
  difference, and a complement can be derived (adults = `patients_with_birth_date` - `minors`). The
  endpoint stays restricted to administrators; review outputs before publishing them widely.
- **Allergen names are free text.** They show the most frequent spelling the clinicians typed.
  Review them before sharing.
- **No import** of non-PII data, and no NDJSON.

Status and the remaining indicators: [DPG checklist](dpg-checklist.md).
