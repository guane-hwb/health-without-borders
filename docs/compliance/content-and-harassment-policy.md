# Content and Harassment Policy (DPG indicators 9b and 9c)

**Status: draft, not in force.** The items marked **[Decision pending]** wait for a decision by
guane emerging technologies. This page is not a legal opinion: what counts as illegal content and
whom it must be reported to are for the project's lawyer to confirm.

**HWB holds no public content and has no messaging between users.** Its content is clinical
records written by authenticated health workers, and its community spaces are the GitHub
repositories. This policy says what content is not allowed in each, how to report it, and how it is
reviewed and removed.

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
| Content in a patient record | A health worker | Their organization's administrator |
| Content in a patient record, or misuse of a patient's data | A patient, a guardian or anyone else | support@guane.com.co. **[Decision pending]** a channel patients and guardians can reach, in Spanish, without email |
| Content or behaviour in the community spaces | Anyone | support@guane.com.co, or GitHub's *Report content* |
| A vulnerability | Anyone | As [SECURITY.md](https://github.com/guane-hwb/health-without-borders/blob/develop/SECURITY.md) says |

## Who reviews and in what time

**[Decision pending]**:

- Who reviews reports about the product and who reviews reports about the community spaces.
- The time to acknowledge a report and the time to act on it.
- Who reviews when the report is about a reviewer.

## How content is corrected or removed

**In the product:**

- A health worker corrects a record by editing it and syncing it.
- **There is no API to delete a patient record or part of it.** Removing content today needs an
  operator with direct access to the database and the FHIR store. **[Decision pending]** who may do
  it, who approves it, and how it is logged.
- An administrator can deactivate a user, revoke their sessions or delete the account.

**In the community spaces**, maintainers can edit, hide or delete comments, lock conversations and
block accounts, following the Code of Conduct's enforcement guidelines.

## Illegal content

When content that may be illegal is found, in the product or in the community:

1. Do not copy, forward or download it, except as the lawyer advises to keep evidence.
2. Restrict access to it at once: hide the comment or block the account in GitHub; in the product,
   deactivate the user who wrote it.
3. Tell the lawyer and the direction of guane emerging technologies (proposed: the same day).
4. Report it to the competent authorities. **[Decision pending]**, with the lawyer: which authority,
   in which country, and who files the report.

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

**In the community spaces**, the [Code of Conduct](https://github.com/guane-hwb/health-without-borders/blob/develop/CODE_OF_CONDUCT.md)
applies, with its enforcement contact, support@guane.com.co. **[Decision pending]** who moderates
Discussions.

## Review

**[Decision pending]** how often it is reviewed. Proposed: once a year, and whenever the product
adds a way for people to write or to contact each other.
