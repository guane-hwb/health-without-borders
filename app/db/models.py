import enum  # stdlib
import uuid
from datetime import date, datetime, timezone
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy import Enum as SAEnum
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.sql import func

from app.db.base import Base


class Organization(Base):
    """
    Represents a specific clinical entity (e.g., an NGO or Clinic).
    Serves as the root boundary for the Multi-Tenant architecture.
    """
    __tablename__ = "organizations"
    
    id: Mapped[str] = mapped_column(String, primary_key=True, index=True, default=lambda: str(uuid.uuid4()))
    name: Mapped[str] = mapped_column(String, unique=True, index=True, nullable=False)
    is_active: Mapped[bool | None] = mapped_column(Boolean, default=True)
    
    # Relationships
    users: Mapped[list["User"]] = relationship("User", back_populates="organization")
    patients: Mapped[list["Patient"]] = relationship("Patient", back_populates="organization")

class UserRole(str, enum.Enum):
    superadmin = "superadmin"
    org_admin  = "org_admin"
    doctor     = "doctor"
    nurse      = "nurse"


class User(Base):
    """
    System users (Admins, Doctors, Nurses). 
    Strictly bound to an Organization.
    """
    __tablename__ = "users"

    id: Mapped[str] = mapped_column(String, primary_key=True, index=True, default=lambda: str(uuid.uuid4()))
    
    # Foreign Key: Binds user to an organization securely
    organization_id: Mapped[str] = mapped_column(String, ForeignKey("organizations.id"), nullable=False) 
    
    full_name: Mapped[str | None] = mapped_column(String, index=True)
    email: Mapped[str] = mapped_column(String, unique=True, index=True, nullable=False)
    hashed_password: Mapped[str] = mapped_column(String, nullable=False)
    
    # Allowed roles: "superadmin", "org_admin", "doctor", "nurse"
    role: Mapped[UserRole] = mapped_column(SAEnum(UserRole), nullable=False, default=UserRole.doctor)
    is_active: Mapped[bool | None] = mapped_column(Boolean, default=True)
    token_version: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0"),
        comment=(
            "Stamped into every token as 'tv'. Incrementing it invalidates every "
            "token issued before (deactivation, revoke-sessions, refresh reuse)."
        ),
    )
    created_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True,
        # No server default on purpose: rows that predate the column stay NULL
        # instead of getting the migration time, which would invalidate every
        # token issued before the deploy.
        default=lambda: datetime.now(timezone.utc),
        comment="Account creation time; NULL for accounts created before September 2026",
    )
    must_change_password: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false",
        comment=(
            "Set for an account created or reset by an administrator (who knows "
            "the password); cleared when the user chooses their own."
        ),
    )
    password_changed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True,
        comment="Last change or reset of the password; NULL if never changed",
    )
    document_type: Mapped[str | None] = mapped_column(
        String(5), nullable=True,
        comment=(
            "Identity document type of the professional (CC, CE, PA, PPT...); "
            "the app puts it on the visits they record (RDA Elem. 49.1)"
        ),
    )
    document_number: Mapped[str | None] = mapped_column(
        String(32), nullable=True,
        comment="Identity document number of the professional (RDA Elem. 49.2)",
    )

    # Relationships
    organization: Mapped["Organization"] = relationship("Organization", back_populates="users")


class Patient(Base):
    """
    Main Patient Entity.
    Stores relational columns for quick lookups and raw JSON for full clinical history.
    Implements Multi-Tenancy via organization_id.
    
    Relational columns mirror the most-queried RDA elements so the database 
    can filter without scanning JSON. The full_record_json column remains the 
    authoritative source for the complete patient payload.

    Server-generated PK. The frontend-generated ID is kept for correlation
    but the server controls the ID space with a per-org uniqueness constraint.
    """
    __tablename__ = "patients"

    # 1. SERVER-GENERATED PRIMARY KEY
    id: Mapped[str] = mapped_column(
        String, primary_key=True, index=True,
        default=lambda: str(uuid.uuid4()),
        comment="Server-generated UUID4 — the authoritative patient ID"
    )

    # Frontend-generated ID kept for sync correlation
    # Unique per organization so two orgs can independently register
    # the same frontend-generated ID without collision.
    frontend_patient_id: Mapped[str] = mapped_column(
        String, nullable=False, index=True,
        comment="Frontend-generated UUID sent during first sync"
    )

    # Foreign Key: Binds patient to the organization that registered them
    organization_id: Mapped[str] = mapped_column(String, ForeignKey("organizations.id"), nullable=False)
    
    # 2. THE HARDWARE ID (NFC patient device)
    device_uid: Mapped[str] = mapped_column(String, unique=True, index=True, nullable=False) 

    # --- RDA Identification (Res. 866/2021 Elems. 2.1, 2.2) ---
    document_type: Mapped[str | None] = mapped_column(String(5), index=True, nullable=True,
                           comment="Tipo de documento — CC, CE, PA, RC, TI, PT, etc.")
    document_number: Mapped[str | None] = mapped_column(String, index=True, nullable=True,
                             comment="Número de documento de identidad del paciente")
    
    # --- Demographics ---
    first_name: Mapped[str | None] = mapped_column(String, index=True)
    last_name: Mapped[str | None] = mapped_column(String, index=True, comment="Primer apellido (Elem. 3.1)")
    second_last_name: Mapped[str | None] = mapped_column(String, nullable=True, comment="Segundo apellido (Elem. 3.2)")
    birth_date: Mapped[date | None] = mapped_column(Date)
    biological_sex: Mapped[str | None] = mapped_column(String(2), nullable=True, comment="Sexo biológico M/F/I (Elem. 5)")
    blood_type: Mapped[str | None] = mapped_column(String(5))

    # --- Nationality (Elems. 1.1, 1.2) — critical for migrant population ---
    nationality_code: Mapped[str | None] = mapped_column(String(3), index=True, nullable=True,
                              comment="Código ISO 3166-1 alfa-3 del país de nacionalidad; "
                                      "el bundle FHIR lo convierte a numérico")

    # --- Guardian ---
    guardian_name: Mapped[str | None] = mapped_column(String)
    guardian_phone: Mapped[str | None] = mapped_column(String)
    guardian2_name: Mapped[str | None] = mapped_column(String, nullable=True, comment="Nombre del segundo guardián (opcional)")
    guardian2_phone: Mapped[str | None] = mapped_column(String, nullable=True, comment="Teléfono del segundo guardián (opcional)")
    
    # --- Raw Full JSON Storage (authoritative clinical payload) ---
    full_record_json: Mapped[dict[str, Any] | None] = mapped_column(JSON) 
    
    # --- FHIR Sync Tracking ---
    # Track synced encounters by UUID instead of count
    synced_encounter_ids: Mapped[list[str]] = mapped_column(
        JSON, default=list, nullable=False, server_default="[]",
        comment="List of encounterIdentifier UUIDs already sent to FHIR Store"
    )

    # Background data hash for RDA-Paciente delta detection
    background_data_hash: Mapped[str | None] = mapped_column(
        String(64), nullable=True,
        comment="SHA-256 hash of background data fields (patientInfo, guardianInfo, allergies, etc.)"
    )

    rda_paciente_sent: Mapped[bool] = mapped_column(
        Boolean, default=False, nullable=False, server_default="false",
        comment="Whether the RDA-Paciente bundle has been sent at least once"
    )

    rda_paciente_seq: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0"),
        comment=(
            "RDA-Paciente bundles the FHIR Store has accepted; part of the next "
            "one's id, so a background that returns to an earlier state is a new document"
        ),
    )

    fhir_delivery_claimed_until: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True,
        comment=(
            "Set while one /sync sends this patient's RDA bundles, so a concurrent "
            "/sync does not send them again; expires on its own if that request dies"
        ),
    )

    record_version: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default=text("1"),
        comment=(
            "Incremented by every /sync write. Clients send the version their copy "
            "is based on (baseVersion) so an older offline copy is detected."
        ),
    )
    
    patient_info_versions: Mapped[dict[str, int] | None] = mapped_column(
        JSON, nullable=True,
        comment=(
            "record_version at which each group of patientInfo (weight, muac, "
            "address…) last changed; a copy based on an older version does not "
            "take it back"
        ),
    )

    # Audit Metadata
    created_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    # Relationships
    organization: Mapped["Organization"] = relationship("Organization", back_populates="patients")

    # Composite unique constraint — one frontend_patient_id per org
    __table_args__ = (
        UniqueConstraint(
            "frontend_patient_id", "organization_id",
            name="uq_patient_frontend_id_org",
        ),
        Index("ix_patient_org_frontend", "organization_id", "frontend_patient_id"),
    )

    def __repr__(self):
        # Internal ids only: a log line that formats a Patient must not carry
        # the document number.
        return f"<Patient(id={self.id}, org={self.organization_id})>"


class NfcKey(Base):
    """
    An NFC key version, with its material wrapped by the KEK.

    Keys live here rather than in the environment so that creating and revoking
    a version is a runtime operation instead of a redeploy. Before this table,
    a leaked key kept working for months while a rotation was deployed twice
    and chips migrated on their own.

    ``wrapped_key`` is never usable on its own: it is AES-256-GCM sealed under
    the KEK, with the version number as associated data so a row cannot be
    moved to another version. ``kek_id`` records which KEK sealed it, so
    replacing the KEK later is a row-by-row re-wrap rather than guesswork.
    """

    __tablename__ = "nfc_keys"

    version: Mapped[int] = mapped_column(
        Integer, primary_key=True,
        comment="Key version, stamped into the NFC payload header",
    )
    wrapped_key: Mapped[str] = mapped_column(
        String, nullable=False,
        comment="Base64 of nonce+ciphertext+tag, sealed under the KEK",
    )
    kek_id: Mapped[str] = mapped_column(
        String, nullable=False,
        comment="Fingerprint of the KEK that sealed this row — not the secret",
    )
    status: Mapped[str] = mapped_column(
        String, nullable=False, server_default="live", index=True,
        comment="'live' (delivered to devices) or 'revoked' (never delivered)",
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_by: Mapped[str | None] = mapped_column(String, ForeignKey("users.id"), nullable=True)
    revoke_reason: Mapped[str | None] = mapped_column(String, nullable=True)


class NfcKeyringState(Base):
    """
    Single row holding which key version new writes use.

    Kept apart from :class:`NfcKey` so advancing the pointer is one conditional
    update: two Cloud Run instances acting at the same time must end with one
    new version and one advance, not two.
    """

    __tablename__ = "nfc_keyring_state"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1)
    current_version: Mapped[int] = mapped_column(Integer, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class NfcKeyEvent(Base):
    """
    Append-only log of what was done to the keyring, by whom and why.

    Covers all three operations, not only revocation: reconstructing an
    incident needs to know when a version appeared as much as when it stopped
    being served, and an adopting organisation needs it for its own compliance.
    """

    __tablename__ = "nfc_key_events"

    id: Mapped[str] = mapped_column(
        String, primary_key=True, index=True,
        default=lambda: str(uuid.uuid4()),
    )
    action: Mapped[str] = mapped_column(
        String, nullable=False, index=True,
        comment="'generated', 'rotated', 'revoked' or 'imported'",
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False, index=True)
    actor_id: Mapped[str | None] = mapped_column(String, ForeignKey("users.id"), nullable=True)
    reason: Mapped[str | None] = mapped_column(String, nullable=True)
    at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class NfcKeyVersionObservation(Base):
    """
    Append-only record of which NFC key version a chip was seen on.

    A version 0 chip carries no readable hint of which key encrypted it (from
    version 1 on the version byte is in clear, but only a device reads the chip)
    so this is the only way to learn how far a key rotation has actually
    drained. Retiring a version makes every
    chip still on it unreadable offline, and without this table that count is
    unknowable.

    **Append-only on purpose.** The device keeps one row per chip (its current
    state); the server keeps every sighting. The gap between consecutive
    sightings of the same chip is what a retention period has to be sized from,
    and an upsert here would destroy exactly that. Rows older than
    ``NFC_KEY_SIGHTING_RETENTION_DAYS`` are deleted.

    ``device_role`` separates patient devices from guardian devices. Both are written
    with the same keyring, and guardian devices are rewritten less often, so a
    version cannot be retired safely by counting patient devices alone.

    The chip is stored as ``device_ref``, an HMAC of its UID, never the UID: a
    UID resolves to its patient through ``/scan``, so with the reporter and the
    time it would be a trail of who saw which person, and when. No clinical
    data and no key material is stored here either.
    """

    __tablename__ = "nfc_key_version_observations"

    id: Mapped[str] = mapped_column(
        String, primary_key=True, index=True,
        default=lambda: str(uuid.uuid4()),
    )
    device_ref: Mapped[str] = mapped_column(
        String(64), index=True, nullable=False,
        comment="HMAC-SHA256 of the normalized chip UID: no UID is stored",
    )
    device_role: Mapped[str] = mapped_column(
        String, nullable=False, server_default="patient",
        comment="'patient' or 'guardian' device",
    )
    key_version: Mapped[int] = mapped_column(
        Integer, index=True, nullable=False,
        comment="NFC key version that decrypted this chip",
    )
    had_header: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default="false",
        comment="Whether the payload carried a version header (version >= 1)",
    )
    observed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False,
        comment="When the device read the chip (client clock)",
    )
    reported_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False,
        comment="When the server received it — may lag by days for a brigade "
                "that was offline",
    )
    reported_by: Mapped[str | None] = mapped_column(
        String, ForeignKey("users.id"), index=True, nullable=True,
        comment="User whose device reported the sighting",
    )
    organization_id: Mapped[str | None] = mapped_column(
        String, ForeignKey("organizations.id"), index=True, nullable=True,
        comment="Retained for traceability only, never for access control",
    )


class NfcWriteMetric(Base):
    """
    Append-only record of how big each NFC chip write was, against the chip.

    For every chip it writes, the app reports the size of the encrypted payload
    and of the whole NDEF message, the NDEF capacity the chip reported and, for
    a guardian copy, how many consultations and vaccines it kept out of how
    many it would carry on a chip with room for everything (at most three of
    each). A new payload format has to be sized from these
    numbers: how close writes come to each chip's capacity, and how often the
    guardian copy is trimmed to fit, can only be measured in the field.

    **Append-only on purpose**, and not de-duplicated: every write is a sample,
    and two equal writes are two samples. Rows older than
    ``NFC_WRITE_METRIC_RETENTION_DAYS`` are deleted.

    No chip UID, no patient id and no clinical content: there is no column for
    them. The consultation and vaccine counts say how much history a copy
    carried, not what it said. The reporter and the time remain, as in
    :class:`NfcKeyVersionObservation`, which is why rows do not outlive the
    retention period.
    """

    __tablename__ = "nfc_write_metrics"

    id: Mapped[str] = mapped_column(
        String, primary_key=True, index=True,
        default=lambda: str(uuid.uuid4()),
    )
    device_role: Mapped[str] = mapped_column(
        String, nullable=False, server_default="patient",
        comment="'patient' or 'guardian' device",
    )
    payload_format: Mapped[int] = mapped_column(
        Integer, nullable=False,
        comment="Payload format written: 1 = CBOR + DEFLATE + AES-GCM, 2 = v2",
    )
    key_version: Mapped[int] = mapped_column(
        Integer, nullable=False,
        comment="NFC key version the payload was encrypted with",
    )
    payload_bytes: Mapped[int] = mapped_column(
        Integer, nullable=False,
        comment="Encrypted payload, in bytes",
    )
    message_bytes: Mapped[int] = mapped_column(
        Integer, nullable=False,
        comment="Whole NDEF message written, in bytes",
    )
    chip_capacity: Mapped[int] = mapped_column(
        Integer, nullable=False,
        comment="NDEF capacity the chip reported, in bytes",
    )
    consultations_kept: Mapped[int | None] = mapped_column(
        Integer, nullable=True,
        comment="Guardian copy: consultations written to the chip; NULL if not reported",
    )
    consultations_total: Mapped[int | None] = mapped_column(
        Integer, nullable=True,
        comment="Guardian copy: consultations it carries with room for all (max 3); NULL if not reported",
    )
    vaccines_kept: Mapped[int | None] = mapped_column(
        Integer, nullable=True,
        comment="Guardian copy: vaccines written to the chip; NULL if not reported",
    )
    vaccines_total: Mapped[int | None] = mapped_column(
        Integer, nullable=True,
        comment="Guardian copy: vaccines it carries with room for all (max 3); NULL if not reported",
    )
    written_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False,
        comment="When the device wrote the chip (client clock)",
    )
    app_version: Mapped[str] = mapped_column(
        String(64), nullable=False, server_default="none",
        comment="X-App-Version of the reporting build: 'none' if absent, 'invalid' if malformed",
    )
    reported_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False, index=True,
        comment="When the server received it — may lag by days for a brigade "
                "that was offline",
    )
    reported_by: Mapped[str | None] = mapped_column(
        String, ForeignKey("users.id"), index=True, nullable=True,
        comment="User whose device reported the write",
    )
    organization_id: Mapped[str | None] = mapped_column(
        String, ForeignKey("organizations.id"), index=True, nullable=True,
        comment="Organization of the reporting user; an org admin's summary is limited to it",
    )


class RetiredDeviceUid(Base):
    """
    Append-only ledger of NFC device UIDs retired from a patient record.

    When a lost, damaged or replaced patient device or guardian device is
    re-labeled, the record keeps a single UID per device (updated in place — no
    duplicate patient record is ever created). The previous UID is recorded here
    so that:

      - a later scan of the retired patient device can be answered distinctly
        ("this tag was retired and no longer belongs to HWB") instead of the
        generic 404 that looks like a blank or unknown chip, and
      - there is an auditable trail of which UID belonged to which patient, in
        which role (patient device vs guardian device), when it was retired, by
        whom, and why.

    Rows are never updated or deleted — one row per retirement event. ``device_uid``
    is intentionally NOT unique: it is a historical ledger, not a live binding.
    """
    __tablename__ = "retired_device_uids"

    id: Mapped[str] = mapped_column(
        String, primary_key=True, index=True,
        default=lambda: str(uuid.uuid4()),
    )
    device_uid: Mapped[str] = mapped_column(
        String, index=True, nullable=False,
        comment="The retired hardware tag UID — no longer bound to any patient",
    )
    patient_id: Mapped[str] = mapped_column(
        String, ForeignKey("patients.id"), index=True, nullable=False,
        comment="Patient whose record this UID was retired from",
    )
    reason: Mapped[str] = mapped_column(
        String, nullable=False,
        comment="Why the UID was retired — 'lost', 'damaged' or 'replaced'",
    )
    device_role: Mapped[str] = mapped_column(
        String, nullable=False, server_default="patient",
        comment="Which device was retired — 'patient' or 'guardian' device",
    )
    retired_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False,
    )
    retired_by: Mapped[str | None] = mapped_column(
        String, nullable=True,
        comment="User id that performed the retirement, when known",
    )

    def __repr__(self):
        return (
            f"<RetiredDeviceUid(id={self.id}, "
            f"patient_id={self.patient_id}, role={self.device_role}, "
            f"reason={self.reason})>"
        )


class RevokedToken(Base):
    """
    Token revocation list.
    Stores the JTI (JWT ID) of tokens that have been explicitly revoked
    (e.g., via logout). Checked on every authenticated request.

    Entries can be cleaned up after their original expiry time passes
    (the token would be invalid anyway), keeping the table small.
    """
    __tablename__ = "revoked_tokens"

    jti: Mapped[str] = mapped_column(
        String, primary_key=True,
        comment="JWT ID claim from the revoked token"
    )
    revoked_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False,
    )
    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False,
        comment="Original token expiry — safe to delete row after this time"
    )
    replaced_by_jti: Mapped[str | None] = mapped_column(
        String, nullable=True,
        comment=(
            "For a rotated refresh token, the refresh token issued in its place. "
            "Lets a retry after a lost response get through without being taken "
            "for theft. NULL for tokens revoked by logout."
        ),
    )


class LoginFailure(Base):
    """
    Failed sign-ins per account, shared by every instance (see
    app/services/login_throttle.py). One row per account with recent failures.
    """
    __tablename__ = "login_failures"

    key: Mapped[str] = mapped_column(
        String(64), primary_key=True,
        comment="HMAC-SHA256 of the normalized email: no email is stored",
    )
    failures: Mapped[int] = mapped_column(Integer, nullable=False, comment="Failures in the current streak")
    first_failure_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    last_failure_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    blocked_until: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True,
        comment="Sign-in is paused for this account until then",
    )


class EmergencyAccessLog(Base):
    """
    Central, append-only audit ledger of break-glass (emergency) accesses to a
    minor's record made without the guardian's second factor present — the
    offline emergency path in the mobile app.

    The app records each access locally and syncs the pending entries here so
    there is a central trail. ``user_id`` is what the device declares;
    ``uploaded_by`` is the authenticated user whose session synced the entry.
    Online reads (/scan, /search) are recorded server-side in
    ``patient_access_log`` instead.

    Idempotency: the client generates a stable ``client_event_id`` (UUID) per
    entry. The local queue may retry, so re-sending the same entry is a no-op —
    the unique constraint on ``client_event_id`` de-duplicates server-side.

    Rows are never updated or deleted.
    """
    __tablename__ = "emergency_access_log"

    id: Mapped[str] = mapped_column(
        String, primary_key=True, index=True,
        default=lambda: str(uuid.uuid4()),
    )
    client_event_id: Mapped[str] = mapped_column(
        String, unique=True, index=True, nullable=False,
        comment="Client-generated UUID — idempotency/dedup key across retries",
    )
    patient_uid: Mapped[str] = mapped_column(
        String, index=True, nullable=False,
        comment="Hardware UID of the record that was accessed",
    )
    patient_name: Mapped[str | None] = mapped_column(
        String, nullable=True,
        comment=(
            "No longer written (the UID identifies the record); kept for entries "
            "synced before September 2026"
        ),
    )
    user_id: Mapped[str | None] = mapped_column(
        String, nullable=True,
        comment="Acting user reported by the client (the break-glass actor)",
    )
    uploaded_by: Mapped[str | None] = mapped_column(
        String, ForeignKey("users.id"), nullable=True, index=True,
        comment=(
            "Authenticated user whose session synced the entry. user_id is what "
            "the device declares; this is what the server verified. Null only "
            "for entries synced before the column existed."
        ),
    )
    organization_id: Mapped[str] = mapped_column(
        String, ForeignKey("organizations.id"), nullable=False,
        comment="Organization of the authenticated caller that synced the entry",
    )
    reason: Mapped[str] = mapped_column(
        String, nullable=False,
        comment="Why the emergency access happened (e.g. guardian_absent_offline)",
    )
    occurred_at: Mapped[str] = mapped_column(
        String, nullable=False,
        comment="Timestamp as reported by the client (ISO 8601; may be naive local time)",
    )
    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False,
        comment="Server receipt time — the defensible audit timestamp",
    )

    def __repr__(self):
        return (
            f"<EmergencyAccessLog(id={self.id}, "
            f"client_event_id={self.client_event_id}, reason={self.reason})>"
        )


class PatientAccessLog(Base):
    """
    Append-only ledger of who opened or changed which patient record.

    Patients are global: any doctor, nurse or org admin can read any record,
    and /search returns a minor's record without the guardian's second factor.
    Every successful /scan, /search and /sync writes one row here, with the
    authenticated actor (never a client-declared one) and the server's clock,
    so "who saw this child's record, when, how" has an answer.

    Rows are never updated or deleted.
    """
    __tablename__ = "patient_access_log"

    id: Mapped[str] = mapped_column(
        String, primary_key=True, index=True,
        default=lambda: str(uuid.uuid4()),
    )
    patient_id: Mapped[str] = mapped_column(
        String, ForeignKey("patients.id"), nullable=False, index=True,
        comment="Server id of the patient whose record was accessed",
    )
    actor_id: Mapped[str] = mapped_column(
        String, ForeignKey("users.id"), nullable=False, index=True,
        comment="Authenticated user who made the request",
    )
    organization_id: Mapped[str] = mapped_column(
        String, ForeignKey("organizations.id"), nullable=False, index=True,
        comment="Organization of the actor at the time of the access",
    )
    channel: Mapped[str] = mapped_column(
        String, nullable=False,
        comment="'scan' (patient device), 'search' (identity lookup) or 'sync' (write)",
    )
    guardian_factor: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false"),
        comment="Whether the guardian device was presented and matched",
    )
    reason: Mapped[str | None] = mapped_column(
        String, nullable=True,
        comment="Reason given by the caller, when the channel accepts one",
    )
    accessed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, index=True,
        # Set by the app (microseconds everywhere, so "newest first" is exact);
        # the database default covers rows written by anything else.
        default=lambda: datetime.now(timezone.utc),
        server_default=func.now(),
        comment="Server time of the access",
    )

    def __repr__(self):
        return (
            f"<PatientAccessLog(patient_id={self.patient_id}, "
            f"actor_id={self.actor_id}, channel={self.channel})>"
        )


class PatientIdentityCorrection(Base):
    """
    Append-only ledger of the corrections to who a patient is.

    ``/sync`` never changes a stored identity. An org_admin corrects one with
    ``/patients/identity-correction``, and each correction writes one row here in
    the same transaction: who, when, why, and the identity before and after.

    ``previous`` and ``corrected`` hold personal data. The API never returns
    them; they are deleted with the patient (docs/compliance/patient-deletion.md).
    """
    __tablename__ = "patient_identity_corrections"

    id: Mapped[str] = mapped_column(
        String, primary_key=True, index=True,
        default=lambda: str(uuid.uuid4()),
    )
    patient_id: Mapped[str] = mapped_column(
        String, ForeignKey("patients.id"), nullable=False, index=True,
        comment="Server id of the patient whose identity was corrected",
    )
    actor_id: Mapped[str] = mapped_column(
        String, ForeignKey("users.id"), nullable=False, index=True,
        comment="Authenticated org_admin who made the correction",
    )
    organization_id: Mapped[str] = mapped_column(
        String, ForeignKey("organizations.id"), nullable=False, index=True,
        comment="Organization of the actor at the time of the correction",
    )
    reason: Mapped[str] = mapped_column(
        String, nullable=False, comment="Why the identity was corrected",
    )
    previous: Mapped[dict[str, Any]] = mapped_column(
        JSON, nullable=False, comment="Identity fields of patientInfo before the correction",
    )
    corrected: Mapped[dict[str, Any]] = mapped_column(
        JSON, nullable=False, comment="Identity fields of patientInfo after the correction",
    )
    record_version: Mapped[int] = mapped_column(
        Integer, nullable=False, comment="record_version the correction produced",
    )
    corrected_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, index=True,
        default=lambda: datetime.now(timezone.utc),
        server_default=func.now(),
        comment="Server time of the correction",
    )
