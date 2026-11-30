# Extracting Non-PII Data (DPG indicator 6)

**HWB's non-PII data is extracted through `GET /api/v1/stats/overview`, which returns aggregated
figures as JSON.** It is the only extraction mechanism today. It has no file export, and it does not
suppress small counts (see [Limitations](#limitations)).

The [DPG Standard](https://github.com/DPGAlliance/DPG-Standard/blob/main/standard.md) asks
solutions that collect or generate non-PII data to allow extracting it in a non-proprietary format,
such as CSV or JSON files or an API.

## What is and is not non-PII here

| Data | Non-PII? | How to get it |
|---|---|---|
| Aggregated statistics: patients, minors, vaccine doses, encounters, allergies and nationalities, per organization and date window | Yes, as aggregates | This API |
| Patient records and RDA bundles (FHIR R4) | **No**: they identify patients | Not covered by this indicator; protected under indicator 9a |
| Users and organizations | Users: no (names, emails, documents) | Admin API, not an extraction mechanism |
| WHO ICD-10/ICD-11 catalogs in `app/data/` | Third-party content | See [THIRD_PARTY_NOTICES.md](https://github.com/guane-hwb/health-without-borders/blob/develop/THIRD_PARTY_NOTICES.md) |

## Access

- **Who:** `superadmin` (all organizations, or one with `organization_id`) and `org_admin` (always
  their own organization). `doctor` and `nurse` get 403.
- **Authentication:** a bearer token from `POST /api/v1/login/access-token` (OAuth2 password form).
- **Parameters:** `organization_id` (superadmin only), `date_from` and `date_to` (`YYYY-MM-DD`,
  inclusive).
- **Format:** JSON. The schema is published as OpenAPI at `/api/v1/openapi.json`, and the
  interactive documentation is at `/docs`.

```bash
TOKEN=$(curl -s -X POST "$HWB_API/api/v1/login/access-token" \
  -d "username=admin@example.org" -d "password=$HWB_PASSWORD" | jq -r .access_token)

curl -s "$HWB_API/api/v1/stats/overview?date_from=2026-11-01&date_to=2026-11-30" \
  -H "Authorization: Bearer $TOKEN" > overview.json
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
  "trend": {
    "period": "custom",
    "patients": {"current": 120, "previous": 95, "delta_pct": 26.3},
    "vaccine_doses": {"current": 64, "previous": 70, "delta_pct": -8.6},
    "encounters": {"current": 143, "previous": 0, "delta_pct": null}
  },
  "vaccines": [{"code": "08", "name": "Hepatitis B pediátrica", "count": 30}, {"code": "UNCODED", "name": "Fiebre amarilla", "count": 34}],
  "allergies": [
    {"allergen": "Penicilina", "category": "01", "count": 4},
    {"allergen": "Maní", "category": "02", "count": 3},
    {"allergen": "Ácaros del polvo", "category": "03", "count": 2}
  ],
  "allergies_others": 0,
  "nationalities": [{"code": "VEN", "count": 90}, {"code": "COL", "count": 25}, {"code": "UNK", "count": 5}],
  "nationalities_others": 0
}
```

- **Cohort and event counts.** `patients`, `minors` and `allergies` count patients registered in
  the window. `vaccine_doses` (status `completed` only) and `encounters` count events whose own date
  falls in the window.
- **Codes.** Vaccines are grouped by CVX code (`UNCODED` when missing). Allergy categories are the
  Res. 866/2021 codes `01`–`06`. Nationalities are as stored, usually ISO 3166-1 alpha-3, or `UNK`.
- **Truncated lists.** The top 15 allergens and top 10 nationalities are listed. The rest are added
  into `allergies_others` and `nationalities_others`.
- **Trend.** Without `date_from`, the trend compares month-to-date with the same days of the previous
  month. With `date_from`, it compares the window with the window of equal length before it.

The JSON converts to CSV with standard tools, for example:

```bash
jq -r '.vaccines[] | [.code, .name, .count] | @csv' overview.json > vaccines.csv
```

## Limitations

- **No small-cell suppression.** In an organization or window with very few patients, a breakdown
  (an allergen, a nationality) can point to one person. The endpoint is restricted to administrators
  of that organization for this reason. Do not publish its output without reviewing small counts.
- **Allergen names are free text.** They show the most frequent spelling the clinicians typed.
  Review them before sharing.
- **No file export and no import.** There is no CSV or NDJSON download, and no import of non-PII data.

## Planned work

- [ ] Small-cell suppression, so the aggregates can be shared beyond the organization's administrators.
- [ ] Optional CSV export.

Status and the remaining indicators: [DPG checklist](dpg-checklist.md).
