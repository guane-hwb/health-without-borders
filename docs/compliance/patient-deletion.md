# Deleting a Patient (manual procedure)

**HWB has no API to delete a patient. A patient is deleted by hand, by an operator with access to
the database and the FHIR store, following the steps on this page.** They remove the patient from
PostgreSQL and from the FHIR store, and keep a record of the deletion that holds no data about the
patient.

- **Written:** 2026-12-17, checked against backend `develop` at `3996218`. The SQL was run on
  PostgreSQL 15 with the migrations up to `0016`, and the FHIR steps against the pilot's Cloud
  Healthcare API FHIR store, with synthetic data only.
- **When it is allowed:** the health organization that registered the patient decides whether a
  record is deleted, under the duty to keep clinical records that applies to it. This page says how
  it is done.

## When

- **Who decides:** the health organization that registered the patient. guane does not provide
  health care.
- **Typical cases:** the guardian revokes consent and asks for deletion, or the data subject or an
  authority asks for it.
- **Who carries it out:** the same control as a redaction in the
  [Content and Harassment Policy](content-and-harassment-policy.md#how-content-is-corrected-or-removed):
  1. The organization's administrator asks for it in writing, at support@guane.com.co.
  2. A second person at guane approves it.
  3. An operator makes the deletion.
  4. guane keeps the record of the deletion (step 6).

## What is deleted and what is left

| Place | What happens |
|---|---|
| PostgreSQL | The patient, their access log, their emergency access log, their retired devices and the corrections to their identity are deleted, in one transaction |
| FHIR store | Every RDA bundle that holds the patient is deleted, with its history |
| Patient device and guardian devices | Collected and destroyed. Without the server's record they are no longer blocked offline, so an app without connection could still read them |
| Health workers' phones | Nothing to do: they keep only records not yet synced, and delete them once the backend accepts them |
| Database backups | The patient stays in Cloud SQL's backups until they rotate. On the pilot (checked 2026-12-17): 14 daily backups, and 7 days of logs for point-in-time recovery ([GCP deployment](../infrastructure/gcp-deploy.md)) |
| Healthcare API Data Access logs | Kept 400 days. They name the bundles read, by id, not their content |
| Application logs | Nothing to do: they hold no health data |
| NFC telemetry | Nothing to do: rows name the chip by an HMAC of its UID, and expire after 365 or 730 days ([Database](../infrastructure/database.md)) |

Before you start:

- **Collect the devices first, and sync the phones.** A `/sync` from a copy the deletion did not
  reach, a patient device or a phone with records not yet synced, registers the patient again.
- **Keep the order of the steps.** The FHIR step needs the patient's document, which step 4 deletes.

## 1. Collect the devices and sync the phones

Ask the organization to sync every phone that registered or treated the patient, and to collect the
patient device and the guardian devices, current and retired (step 2 lists them).

## 2. Look the patient up

Connect `psql` to the database. On the pilot, open a Cloud SQL Auth Proxy tunnel as in
[GCP deployment § 8](../infrastructure/gcp-deploy.md#8-data-initialization-schema-seeding). Find the
patient's `id` (from the app, the organization or `/search`), then run, read-only:

```sql
-- psql -v pid=<patients.id> -f look-up.sql
SELECT id, organization_id, document_type, document_number, device_uid, created_at
FROM patients WHERE id = :'pid';

SELECT 'patient device' AS device, device_uid FROM patients WHERE id = :'pid'
UNION ALL
SELECT 'guardian device', full_record_json -> 'guardianInfo' ->> 'device_uid' FROM patients WHERE id = :'pid'
UNION ALL
SELECT 'second guardian device', full_record_json -> 'guardian2Info' ->> 'device_uid' FROM patients WHERE id = :'pid'
UNION ALL
SELECT device_role || ' device (retired)', device_uid FROM retired_device_uids WHERE patient_id = :'pid';

-- Documents the patient had before a correction: their RDA bundles carry them.
SELECT DISTINCT previous -> 'identification' ->> 'documentType' AS document_type,
                previous -> 'identification' ->> 'documentNumber' AS document_number
FROM patient_identity_corrections WHERE patient_id = :'pid';
```

Write down the document type and number for step 3, the former ones too, and check the devices against what was
collected.

## 3. Delete the RDA bundles from the FHIR store

The bundles cannot be found with one FHIR search. The RDA-Paciente of earlier backgrounds and the
bundles sent before the ids were deterministic cannot be worked out from the database, and the Cloud
Healthcare API does not support a search by the patient inside a bundle.

**Never delete what a search returns without checking it.** The Cloud Healthcare API ignores a search
parameter it does not support and returns every bundle. Send `Prefer: handling=strict`, so it answers
`400` instead. The script below does.

**Find them.** This script reads every bundle, page by page, and prints the id of each one with a
`Patient` whose identifier has the patient's document type and number. It changes nothing. It works
with any FHIR R4 server; on the pilot it read 3,373 bundles in 30 seconds.

```python
"""List the ids of every Bundle that holds a given patient (read-only).

    FHIR_BASE=... FHIR_TOKEN=... python3 find_patient_bundles.py <document type> <document number>
"""
import json, os, sys, urllib.request

base, token = os.environ["FHIR_BASE"], os.environ.get("FHIR_TOKEN")
doc_type, doc_number = sys.argv[1], sys.argv[2]
headers = {"Accept": "application/fhir+json", "Prefer": "handling=strict"}
if token:
    headers["Authorization"] = f"Bearer {token}"

url, seen, found = f"{base}/Bundle?_count=200", 0, []
while url:
    with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=120) as r:
        page = json.load(r)
    for e in page.get("entry", []):
        bundle = e["resource"]
        seen += 1
        for inner in bundle.get("entry", []):
            res = inner.get("resource", {})
            if res.get("resourceType") == "Patient" and any(
                i.get("value") == doc_number
                and any(c.get("code") == doc_type for c in i.get("type", {}).get("coding", []))
                for i in res.get("identifier", [])
            ):
                title = bundle.get("entry", [{}])[0].get("resource", {}).get("title")
                found.append((bundle["id"], title, bundle.get("meta", {}).get("lastUpdated")))
                break
    url = next((l["url"] for l in page.get("link", []) if l.get("relation") == "next"), None)

print(f"{seen} bundles read, {len(found)} hold the patient:", file=sys.stderr)
for bid, title, updated in found:
    print(bid, title, updated, sep="\t")
```

On the pilot:

```bash
export FHIR_BASE="https://healthcare.googleapis.com/v1/projects/<GCP_PROJECT_ID>/locations/<REGION>/datasets/<DATASET>/fhirStores/<FHIR_STORE>/fhir"
export FHIR_TOKEN="$(gcloud auth print-access-token)"
python3 find_patient_bundles.py TI 1234567890 > bundles.tsv
```

If step 2 listed former documents, run it once for each and add the ids to `bundles.tsv`. A former
document may have been written by mistake and belong to **another** patient: keep only the bundles
whose names and date of birth are this patient's.

Check the list: each patient has one RDA-Paciente per background sent and one RDA-Consulta per
visit.

**Delete them, with their history.** A deleted resource keeps its earlier versions in the FHIR
store, so each bundle is deleted and then purged:

```bash
cut -f1 bundles.tsv | while read -r id; do
  curl -s -o /dev/null -w "delete $id %{http_code}\n" -X DELETE \
    -H "Authorization: Bearer $FHIR_TOKEN" "$FHIR_BASE/Bundle/$id"
  curl -s -o /dev/null -w "purge  $id %{http_code}\n" -X DELETE \
    -H "Authorization: Bearer $FHIR_TOKEN" "$FHIR_BASE/Bundle/$id/\$purge"
done
```

Each line must end in `200`. Run the script again: it must find none. On a server other than the
Cloud Healthcare API, remove the history with that server's own operation (HAPI FHIR: `$expunge`,
which must be enabled in its configuration).

## 4. Delete the patient from the database

One transaction. It first writes the record of the deletion, who opened the record and when,
without the patient's data, to two CSV files on the operator's machine. Then it deletes the rows
that point to the patient, and the patient.

```sql
-- psql -v pid=<patients.id> -f delete.sql   (tested with psql 15)
BEGIN;
SELECT id FROM patients WHERE id = :'pid' FOR UPDATE;

-- The deletion record: who opened the record and when, without the patient's data.
COPY (SELECT accessed_at, actor_id, organization_id, channel, guardian_factor
      FROM patient_access_log WHERE patient_id = :'pid' ORDER BY accessed_at)
TO STDOUT WITH (FORMAT csv, HEADER) \g deletion-accesses.csv
COPY (SELECT occurred_at, received_at, user_id, uploaded_by, organization_id, reason
      FROM emergency_access_log
      WHERE patient_uid IN (SELECT device_uid FROM patients WHERE id = :'pid'
                            UNION
                            SELECT device_uid FROM retired_device_uids
                            WHERE patient_id = :'pid' AND device_role = 'patient')
      ORDER BY received_at)
TO STDOUT WITH (FORMAT csv, HEADER) \g deletion-emergency-accesses.csv

DELETE FROM emergency_access_log WHERE patient_uid IN (
    SELECT device_uid FROM patients WHERE id = :'pid'
    UNION
    SELECT device_uid FROM retired_device_uids WHERE patient_id = :'pid' AND device_role = 'patient'
);
DELETE FROM patient_access_log WHERE patient_id = :'pid';
DELETE FROM retired_device_uids WHERE patient_id = :'pid';
DELETE FROM patient_identity_corrections WHERE patient_id = :'pid';
DELETE FROM patients WHERE id = :'pid';
-- The last line must say DELETE 1. Then type COMMIT; (or ROLLBACK; if anything looks wrong).
```

- The emergency accesses are matched as the API matches them: by the patient device UID, current or
  retired (`list_emergency_access` in `app/services/access_log_service.py`).
- The tables have no `ON DELETE` rule: PostgreSQL refuses to delete the patient while a row of
  `patient_access_log`, `retired_device_uids` or `patient_identity_corrections` points to it, so a missed step fails instead of
  leaving rows behind.
- **The access log is kept** in the deletion record, as the two CSV files, without the patient's
  identity (project decision, 2026-12-17).

## 5. Destroy the devices

Destroy the patient device and the guardian devices collected in step 1. Their data stays on the
chip until then, and after the deletion no HWB app can tell that they are retired.

## 6. Keep the record of the deletion

guane keeps, without any data about the patient:

- who asked, who approved, who carried it out, when and why;
- the number of bundles deleted from the FHIR store, and of rows deleted from each table;
- the two CSV files of step 4;
- that the devices were destroyed, or why they could not be collected.

Related: [Technical Privacy Facts](privacy-facts.md) · [DPG checklist](dpg-checklist.md)
