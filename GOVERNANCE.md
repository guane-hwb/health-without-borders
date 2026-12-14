# Governance

This page says who owns Health Without Borders (HWB), who does what, and how decisions are made. It
covers both repositories of the project: this backend and the
[Flutter app](https://github.com/guane-hwb/health-without-borders-frontend).

## Owner

**GUANE ENTERPRISES S.A.S.** (guane) owns HWB. It holds the copyright of the source code
([LICENSE](LICENSE)) and the "Health Without Borders" and "HWB" marks
([PROJECT_CHARTER.md](PROJECT_CHARTER.md#5-trademarks)), and it builds and maintains the project.
guane does not provide health care and does not see patients: the health organizations that use HWB
do.

## Roles

| Role | Who | What they do |
|---|---|---|
| Owner | GUANE ENTERPRISES S.A.S. | Decides the license, the marks, the roadmap and what is submitted on the project's behalf, such as an application to the Digital Public Goods Alliance. Appoints the technical lead. |
| Technical lead | The person at guane who leads HWB | Leads the maintainers, decides on architecture, data model and security, and moderates the community spaces ([Content and Harassment Policy](docs/compliance/content-and-harassment-policy.md)). |
| Maintainers | guane team members with write access to the repositories | Review and merge pull requests, triage issues, and answer in GitHub Discussions. |
| Contributors | Anyone | Open issues, take part in Discussions and send pull requests ([CONTRIBUTING.md](CONTRIBUTING.md)). |
| Health organizations | The organizations that deploy or use HWB | Register and treat the patients, manage their staff's accounts, and report problems and needs to the maintainers. |

## How decisions are made

- **Day-to-day changes** go through a pull request to `develop`. A maintainer reviews it, and it is
  merged when the review approves it and the CI checks pass
  ([QA & PR Workflow](docs/development/qa-plan.md)). Merging to `develop` deploys.
- **Larger changes**, such as architecture, the data model, the NFC format, or anything that changes
  what personal data HWB collects, stores or shares, start as an issue or a discussion. The
  technical lead decides, and the decision is written down in the issue, the pull request or the
  documentation.
- **Privacy and legal texts** (privacy policy, consent, terms of use, data retention) change only
  after the project's documented legal review. The repositories describe what the software does
  ([Technical Privacy Facts](docs/compliance/privacy-facts.md)); they do not give legal opinions.
- **Security reports** are handled privately, as [SECURITY.md](SECURITY.md) explains.
- **Conduct** is governed by the [Code of Conduct](CODE_OF_CONDUCT.md), which names how to report a
  problem and who enforces it.

## Becoming a maintainer

A contributor with a record of accepted pull requests can be invited by the technical lead to become
a maintainer, with the owner's agreement.

## Changing this page

Changes to this page go through a pull request approved by the owner.
