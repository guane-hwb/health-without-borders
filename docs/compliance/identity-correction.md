# Correcting a Patient's Identity

A wrong name, surname, date of birth, sex or document of a patient already saved on the server is
corrected with `POST /api/v1/patients/identity-correction`. Syncing does not do it: the server keeps
the identity it has and answers `identity_edit_not_applied`, so that a mistaken copy never turns one
child into another.

Everything else (address, nationality, phone, guardians, weight, allergies…) is corrected by editing
the record in the app and syncing it.

## Who can do it

The `org_admin` of the **organization that registered the patient**, always with a reason. This is
the same organization that decides on a [deletion](patient-deletion.md). A doctor, a nurse, a
`superadmin` or another organization's administrator gets `403`.

## How

**The app has no screen for this yet**: until it does, the correction is made through the API.
Check the new data against the document or with the guardian first.

```bash
API="https://<backend>/api/v1"
read -rp "Email: " EMAIL; read -rsp "Password: " PASSWORD; echo
TOKEN=$(curl -s "$API/login/access-token" --data-urlencode "username=$EMAIL" \
  --data-urlencode "password=$PASSWORD" | jq -r .access_token)

# 1. Find the patient with the identity as it is stored now, mistakes included.
curl -s "$API/patients/search" -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{"document_number": "SINT-0001", "birth_date": "2016-05-01", "first_name": "Ana",
       "last_name": "Prueba", "access_reason": "Identity correction"}' \
  | jq '{patientId, recordVersion, identity: (.patientInfo | {identification, firstName, secondName,
         firstLastName, secondLastName, dob, biologicalSex})}' > correction.json

# 2. In correction.json, correct the identity and add the reason (10 to 500 characters):
#    "reason": "The birth certificate says 2019, not 2016"

# 3. Send it, and delete the file: it holds patient data.
curl -s "$API/patients/identity-correction" -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" -d @correction.json
rm correction.json
```

Every identity field is sent, not only the wrong one. A field left out is refused with `422`, so that
a second name is never erased by mistake; a patient without one sends `null`.

| Answer | What it means |
|---|---|
| `200` | Corrected. `changed_fields` says what changed |
| `409 duplicate_identity` | Another patient already has that document. Nothing was changed: check whether they are the same child registered twice |
| `409 record_changed` | Someone changed the record in the meantime. Search again |
| `409 identity_unchanged` | The record already says that |
| `403 other_organization` | Another organization registered the patient. Ask its administrator |

## What it changes and what it leaves

| Place | What happens |
|---|---|
| Database | The identity changes. Visits, vaccines, allergies, guardians and devices stay as they were |
| Record of the correction | Who, when, why, and the identity before and after, in `patient_identity_corrections`. `/patients/access-log` lists the corrections without the values |
| FHIR store | A new RDA-Paciente is sent with the corrected identity. If the store does not answer (`fhir_status` is not `success`), the patient's next sync sends it. **RDA documents already sent keep the identity they were issued with** |
| Patient device and guardian devices | **They keep the old identity until the app writes them again.** Read offline, they still show it |
| Health workers' phones | A copy with the old identity still syncs its visits. Its identity is not applied |

**A corrected date of birth can change who counts as a minor**, and with it whether the guardian
device is required to open the record. If the patient becomes a minor, check that a guardian and
their device are registered.

Related: [Technical Privacy Facts](privacy-facts.md) · [Deleting a Patient](patient-deletion.md) ·
[Database](../infrastructure/database.md)
