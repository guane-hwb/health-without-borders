# Privacy Policy — Personal Data Processing Policy

**Health Without Borders** · Version 1.0 (standalone edition) — effective 17 December 2026

Versión en español: [Política de privacidad](privacy-policy-es.md)

**Purpose of this document:** To describe the conditions under which Guane Enterprises SAS processes personal data — including sensitive health data of children and adolescents — through the Health Without Borders platform, in compliance with Law 1581 of 2012 and related regulations.

## 1. Data Controller, Data Protection Officer, and Processor

**1.1.** Data Controller: Guane Enterprises SAS, CL 67 52 20, Complejo Ruta N, OF 1040, Medellín, Antioquia, Colombia. Inquiries: contact@guane.com.co — Subject: "Personal Data — Health Without Borders". Phone: +57 315 567 5665.

**1.2.** Data Protection Officer (DPO): Guane Enterprises SAS has designated a Data Protection Officer responsible for all requests related to personal-data processing on the platform, in line with External Circular 002 of 2015 of the SIC on the data of children and adolescents. Contact: contact@guane.com.co — Subject: "Children's Personal Data — Health Without Borders". Response times: 10 business days for inquiries, 15 business days for complaints (extendable with prior notice to the applicant, Arts. 14–15, Law 1581 of 2012).

**1.3.** Technical Data Processor: Google LLC (Google Cloud Platform), region us-central1 (Iowa, USA). This international transfer is conducted under Article 26 of Law 1581 of 2012, supported by the Data Processing Addendum (DPA) executed between Guane Enterprises SAS and Google LLC. Data is stored with AES-256 encryption at rest. In the same region, Google LLC also processes, with its Gemini artificial-intelligence model (Vertex AI), the clinical notes of each consultation and the descriptions of chronic conditions and family history, to suggest ICD diagnosis codes; the notes are sent as written, and the platform keeps only the codes the model returns. Data subjects may request a copy of the protection instrument at contact@guane.com.co.

## 2. Data we process

Health data is sensitive data under Article 5 of Law 1581 of 2012; its processing requires explicit authorization, and authorization is never a condition for a child to receive emergency medical care. Without the authorization, a child may only be registered in the medical emergencies described in §8. The processing of children's and adolescents' data respects their prevailing rights and best interest (Art. 44, Political Constitution; Art. 7, Law 1581 of 2012; Law 1098 of 2006): it is carried out with the authorization of the legal representative, and minors aged 12 or older are heard and give their assent in accordance with their progressive autonomy, as recorded in the consent instrument.

**2.1.** Child data: full name and date of birth; country of origin (used to adapt international vaccination protocols); identity document number if available (not mandatory); the NFC device serial number — a technical code that any NFC reader can read and that is not secret: it only lets authenticated users of the platform find the record, and it constitutes personal data under Law 1581 of 2012 (it is not biometric data and contains no direct medical information); medical history (ICD-10/ICD-11 diagnoses, disease history, personal and family history); vaccination record (date, dose, place); identified allergies with reaction type and severity; physical data (weight, height, blood type); and, as optional sensitive data required by the Digital Health Care Summary (Resolution 1888 of 2025), ethnic group and community, disability and gender identity.

**2.2.** Legal representative / guardian data: full name; relationship to the child; phone contact number; type and number of identity document (optional); email (optional); the handwritten signature of the authorization; and the serial number of the guardian's NFC device. For a second guardian, if any: name and phone.

**2.3.** Not collected: biometric data, real-time geolocation or financial information.

**2.4.** Anonymized statistics: the platform may generate fully anonymized public-health statistics with no possibility of re-identification; such data falls outside Law 1581 of 2012.

## 3. Purposes of processing

Data is used exclusively for: (a) ensuring continuity of medical care for the child throughout the migration corridor, allowing any authorized care point to consult prior medical history; (b) preventing duplicate vaccine administration and the administration of medications to which the child has a known allergy; (c) facilitating interoperability of clinical data among participating health organizations, in alignment with the HL7 FHIR R4 standard established by Resolution 1888 of 2025 (Digital Health Care Summary — RDA — within the IHCE framework); (d) generating completely anonymized public-health statistics; (e) suggesting ICD diagnosis codes to the professional from the clinical notes, with the artificial-intelligence model described in §1.3.

It is expressly prohibited to use the data for marketing, sale to third parties, creation of migration profiles, or any purpose of migration control or deportation.

## 4. Access and disclosure

**4.1.** Within the platform, access to a child's medical history is limited to: physicians and nurses of the participating health organizations, within their clinical scope, who may consult a history registered by another organization to provide continuity of care between care points; administrators of each organization, to find a child whose device was lost or damaged; and technical staff of Guane Enterprises SAS exclusively for support and maintenance, with audit recording of any access. Every consultation by health personnel and administrators is also recorded, with the user, their organization and the date and time.

**4.2.** Guarantee of non-disclosure to migration authorities: the child's data will not be shared with migration, police, or border-control authorities, nor used for any migration-control or deportation purpose. This guarantee applies unless a competent Colombian judicial authority issues a duly reasoned court order, in which case the guardian will be informed to the extent permitted by law.

## 5. Security measures

In compliance with Article 17 of Law 1581 of 2012: encryption in transit (HTTPS, TLS 1.2 or higher); encryption at rest (AES-256, Google Cloud SQL); role-based access control; to open a minor's record by scanning their device, the platform also asks for the registered guardian device and compares its serial number (searching by document and the emergency access in §8 do not ask for it, and are recorded); audit records (masked identifier, organization, device reference, timestamp); user accounts managed by each organization; credential management through Google Secret Manager (no password or cryptographic key in source code); centralized logs in Google Cloud Logging and an audit record of every access to the FHIR store; automated incident alerts are being implemented.

## 6. Data retention

| Data type | Retention period | Regulatory basis |
|---|---|---|
| Electronic medical history | Minimum 15 years from last care | Res. 1995/1999 (as amended by Res. 839/2017) and Res. 2654/2019, Ministry of Health |
| Consent record | Minimum 5 years from signature | Art. 17g, Law 1581 of 2012 |
| Access audit logs | Minimum 5 years | Art. 17g, Law 1581 of 2012 |
| Anonymized statistics | Indefinite (outside Law 1581) | N/A |

Upon expiry, data is deleted through a certified, irreversible deletion procedure, carried out by the Data Controller.

## 7. Rights of data subjects and their representatives

Under Law 1581 of 2012, legal guardians may, at any time and free of charge, exercise the rights of access (10 business days), update and rectification (15 business days), deletion (30 business days, subject to legally required clinical-record retention), revocation of authorization (access block within 15 business days and definitive deletion of identifiable data within 30 business days, carried out manually by Guane Enterprises SAS technical staff, who record who did it and when; with written confirmation to the legal guardian, printed or through the health professional), information on the use given to the child's data, proof of the granted authorization (Art. 8b — a copy of the authorization is given whenever the legal guardian requests it, printed or through the health professional at the care point), and complaint before the SIC (www.sic.gov.co or 01800-910165). Requests: contact@guane.com.co.

Revoking authorization never affects the child's right to receive emergency medical care. Fully anonymized, irreversible statistics may be retained for public-health purposes.

## 8. Access in medical emergencies

Article 10, literal c, of Law 1581 of 2012 permits processing without prior authorization in cases of medical or health emergency, in concurrence with Article 6, literal b, which allows processing sensitive data when necessary to safeguard the vital interest of the data subject and they are physically or legally incapacitated. If a child arrives at a care point without an adult companion, unconscious or in life-threatening danger, health personnel may consult the history to verify critical allergies, review vaccination, or identify contraindications. In such cases the professional may open the history without the guardian device: offline, through the app's emergency access, stating the reason; or online, by searching for the child by their document. Each access is recorded with the professional's identifier, their organization, the date and time, and the reason given.

## 9. Changes to this Policy

Modifications will be notified at least 30 days in advance to the registered email or through the care point where the child was registered. Any future modification must pass the project's documented internal legal-review process. The current version is published at https://guane-hwb.github.io/health-without-borders/legal/privacy-policy/ (English) and https://guane-hwb.github.io/health-without-borders/legal/privacy-policy-es/ (Spanish) and, from their next version, the mobile and web applications show it in full when the authorization is given.

## 10. Regulatory framework

Political Constitution of Colombia (Arts. 15, 44) · Law 1581 of 2012 · Decree 1074 of 2015, Ch. 25 · External Circular 002 of 2015 (SIC) · Resolutions 1995/1999 and 2654/2019 · Law 2015 of 2020 (IHCE) · Resolution 866 of 2021 · Resolution 1888 of 2025 (RDA/IHCE, HL7 FHIR R4) · Law 23 of 1981 · Law 1098 of 2006 · Resolution 839 of 2017 · Law 527 of 1999 and Decree 2364 of 2012 · Privacy Guidelines of the UNICEF Innovation Fund, Contract 43450748.

## 11. Effective date and database validity

This policy is in force as of 17 December 2026, consolidating the policy content published in v1.3. The platform's databases remain valid while the purposes described in §3 subsist; once fulfilled, data is subject to the retention periods and certified-deletion regime of §6 and of the Data Retention Policy. (Element required by Decree 1074 of 2015, Art. 2.2.2.25.3.1.)
