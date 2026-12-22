# Content and Harassment Policy (DPG indicators 9b and 9c)

**HWB holds no public content and has no messaging between users.** Its content is clinical
records written by authenticated health workers, and its community spaces are the GitHub
repositories. This policy says what content is not allowed in each, how to report it, who reviews
it, in what time, and how it is removed.

- **Approved:** 2026-12-11, by GUANE ENTERPRISES S.A.S. (guane), which builds and maintains HWB.
- **Not a legal opinion:** what counts as illegal content, and whom it must be reported to, are
  decided by guane's lawyer case by case (see [Illegal content](#illegal-content)).

## Who is who

- **GUANE ENTERPRISES S.A.S.** (guane) builds and maintains HWB. It does not provide health care and
  does not see patients.
- **The organization** is the health organization that uses HWB: its health workers register and
  treat the patients, and its administrators manage their accounts.
- **The HWB technical lead** is the person at guane who leads HWB and its maintainers.

## Scope

| Space | Who writes | Who reads |
|---|---|---|
| **The product:** the app and the API | Health workers with an account created by an administrator of their organization | Health workers of the same organization, and the services that receive the RDA |
| **The community:** issues, pull requests and Discussions in the GitHub repositories | Anyone with a GitHub account | Anyone |

Patients and guardians are not users: they cannot write in the product. **Minors are data subjects,
never users** of the app or of the community spaces.

## Content that is not allowed

**In the product:**

- Content that is not about the patient's care: remarks about the patient's or guardian's
  character, offensive or discriminatory language, jokes.
- Data about a person other than the patient, except the guardians and the family history the
  record asks for.
- Images other than the guardian's consent signature, the only image the record accepts.
- Any illegal content. Sexual content involving a minor is always illegal and is handled as in
  [Illegal content](#illegal-content).

**In the community spaces**, besides what the [Code of Conduct](https://github.com/guane-hwb/health-without-borders/blob/develop/CODE_OF_CONDUCT.md)
forbids:

- Patient data of any kind, real or in screenshots. Examples and tests use synthetic data only.
- Secrets: passwords, keys, tokens.
- Details of an unfixed vulnerability. Report it privately as [SECURITY.md](https://github.com/guane-hwb/health-without-borders/blob/develop/SECURITY.md) says.

## How to report

| What | Who reports | Where |
|---|---|---|
| Content in a patient record, or misuse of a patient's data | A health worker | Their organization's administrator |
| The care received, content in a patient record, or misuse of a patient's data | A patient or a guardian | **In person**, to the staff of the organization that provided the care. The organization handles it through its own complaint process |
| Content or behaviour in the community spaces | Anyone | support@guane.com.co, or GitHub's *Report content* |
| A vulnerability | Anyone | As [SECURITY.md](https://github.com/guane-hwb/health-without-borders/blob/develop/SECURITY.md) says |

guane does not receive complaints from patients or guardians: the organization that treats them
does. The organization escalates to guane, at support@guane.com.co, only what needs a change in
the software or in its data.

## Who reviews and in what time

| Report about | Reviews | Escalates to |
|---|---|---|
| The product | The administrator of the organization where it happened | The HWB technical lead, when it needs a change in the software or in the data |
| The community spaces, Discussions included | The HWB technical lead | The direction of guane |
| The person who should review it | Another member of the direction of guane | — |

| Step | Time |
|---|---|
| Acknowledge the report | 48 hours |
| Assess it and decide what to do | 7 business days |
| Illegal content or ongoing harm: block access to it | The same day |

These are the same times as [SECURITY.md](https://github.com/guane-hwb/health-without-borders/blob/develop/SECURITY.md).

## How content is corrected or removed

**In the product:**

- A health worker corrects a record by editing it and syncing it. The patient's identity is corrected
  by an administrator ([Correcting a Patient's Identity](identity-correction.md)).
- Inappropriate content is **corrected or redacted in the field where it is**; the patient's record
  is not deleted. A whole record is deleted only at the organization's request, following
  [Deleting a Patient](patient-deletion.md).
- There is no API to delete content from a patient record, so a redaction follows these steps:
    1. The organization's administrator asks for it in writing, at support@guane.com.co.
    2. A second person at guane approves it.
    3. An operator with access to the database and the FHIR store makes the change.
    4. guane records who asked, who approved, who made the change, what was changed, when and why,
       without copying the removed content.
- An administrator can deactivate a user, revoke their sessions or delete the account.

**In the community spaces**, the HWB technical lead and the maintainers can edit, hide or delete
comments, lock conversations and block accounts, following the Code of Conduct's enforcement
guidelines.

## Illegal content

When content that may be illegal is found, in the product or in the community:

1. Do not copy, forward or download it, except as the lawyer advises to keep evidence.
2. Block access to it the same day: hide the comment or block the account in GitHub; in the
   product, deactivate the user who wrote it.
3. Tell guane's lawyer and the direction of guane the same day.
4. guane's lawyer decides, case by case, which authority receives the report, and files it.

## Harassment

**In the product:**

- The app has no messaging, comments or public profiles, so users cannot contact each other or
  patients through it.
- Every time a record is opened or changed through the API (scan, search or sync), the backend
  logs the user, the channel and the time; break-glass emergency access is logged separately. An
  administrator can review these logs to detect a user who looks up a patient without reason.
  Offline reads of a patient's devices are not in that log.
- A user who misuses access is deactivated and their sessions are revoked.
- Minors are protected by not being users, by their guardian's consent and by the access control of
  their record ([Technical Privacy Facts](privacy-facts.md)).
- A patient or guardian who is harassed by a health worker reports it in person to the
  organization, as in [How to report](#how-to-report).

**In the community spaces**, the [Code of Conduct](https://github.com/guane-hwb/health-without-borders/blob/develop/CODE_OF_CONDUCT.md)
applies, with its enforcement contact, support@guane.com.co. The HWB technical lead moderates
Discussions, with the times above.

## Review

guane reviews this policy once a year, and whenever the product adds a way for people to write or
to contact each other.
