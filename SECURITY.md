# Security Policy

## Supported Versions

| Version                     | Supported          |
| --------------------------- | ------------------ |
| Latest release (1.x) and `develop` | :white_check_mark: |

## Reporting a Vulnerability

We take the security of Health Without Borders seriously, especially given that the system handles Protected Health Information (PHI) of vulnerable populations including migrant children.

**Please do NOT report security vulnerabilities through public GitHub issues.**

Instead, please report them via one of the following channels:

1. **Email:** Send a detailed report to **support@guane.com.co** with `[SECURITY]` at the start of the subject.
2. **GitHub private vulnerability reporting:** If the "Report a vulnerability" button is shown on the [Security tab](https://github.com/guane-hwb/health-without-borders/security/advisories) of this repository, you can use it instead.

### What to include

- Description of the vulnerability and its potential impact.
- Steps to reproduce the issue.
- Any relevant logs, screenshots, or proof-of-concept code.
- Your recommended fix, if applicable.

### What to expect

- **Acknowledgment** within 48 hours.
- **Initial assessment** within 7 business days.
- **Priority patching** for critical vulnerabilities affecting PHI.

### Scope

In scope: authentication/authorization bypass, patient data exposure (PII/PHI) to unauthenticated parties, cross-tenant access to **organization or user administration** data, bypass of the guardian device check (it is a server-side check, not a second factor), FHIR bundle injection, LLM prompt injection affecting clinical data, infrastructure misconfigurations in GCP deployment templates.

> **Note on patient access:** Patient clinical records are intentionally **global** — any authenticated clinician from any organization may read and update any patient, by design for cross-border humanitarian care. Cross-organization access to a *patient record* is therefore **not** a vulnerability. Tenant-isolation concerns apply only to organization and user administration.

Out of scope: third-party dependency vulnerabilities (report upstream), social engineering, DoS against development environments.

## Security Architecture

For details on security controls, see [docs/infrastructure/security.md](docs/infrastructure/security.md).