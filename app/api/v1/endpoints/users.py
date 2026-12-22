import logging
from datetime import datetime, timezone
from typing import List

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.deps import (
    find_user_by_email,
    get_current_user,
    get_current_user_allowing_temporary_password,
    revoke_all_sessions,
)
from app.core.config import settings
from app.core.errors import CURRENT_PASSWORD_INCORRECT, PASSWORD_UNCHANGED, ApiError
from app.core.rate_limit import limiter
from app.core.security import (
    NFC_KEYRING_FINGERPRINT_HEADER,
    generate_temporary_password,
    get_password_hash,
    is_browser_request,
    nfc_key_claims,
    token_pair_for,
    verify_password,
)
from app.db.models import Organization, User, UserRole
from app.db.session import get_db
from app.schemas.token import TokenPair
from app.schemas.user import (
    PasswordChange,
    PasswordResetResponse,
    PractitionerDocumentType,
    UserCreate,
    UserResponse,
    UserUpdate,
)
from app.services import login_throttle

logger = logging.getLogger(__name__)
router = APIRouter()

def _duplicate_email_detail(current_user: User) -> str:
    """
    An org admin is told nothing about where the email is used: "already exists
    in the system" told them another NGO had the person on its staff (audit
    be-oct26-oraculo-de-correos-entre-organizaciones).
    """
    if current_user.role == UserRole.org_admin:
        return "This email cannot be used for a new account."
    return "The user with this email already exists in the system."


@router.post("/", response_model=UserResponse, status_code=status.HTTP_201_CREATED)
def create_user(
    user_in: UserCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    """
    Create a new user in the system.

    **Role restrictions:**
    - `superadmin`: Can only create `org_admin` accounts, in any organization.
    Must provide `organization_id` in the request body.
    - `org_admin`: Can only create `doctor` or `nurse` accounts.
    The new user is automatically assigned to the caller's organization,
    regardless of any `organization_id` provided in the body.

    **Responses:**
    - `201`: User created successfully.
    - `400`: A user with that email already exists.
    - `400`: `superadmin` did not provide `organization_id`.
    - `403`: Caller is a `doctor` or `nurse`.
    - `403`: `org_admin` attempted to create an `org_admin` or `superadmin`.
    - `403`: `superadmin` attempted to create any role other than `org_admin`.
    - `404`: `superadmin` provided an `organization_id` that does not exist.
    """
    logger.info(f"User creation attempt by actor_id={current_user.id} (Role: {current_user.role}).")

    # 1. Authorization Check (Only Admins allowed)
    if current_user.role not in {UserRole.superadmin, UserRole.org_admin}:
        logger.warning(f"Unauthorized user creation attempt by actor_id={current_user.id}")
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Not enough privileges to create users."
        )

    # 2. Role Restriction for Org Admins
    if current_user.role == UserRole.org_admin and user_in.role not in [UserRole.doctor, UserRole.nurse]:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Organization Admins can only create 'doctor' or 'nurse' accounts."
        )

    # A superadmin has no clinical access and must not grant it to itself by
    # creating a clinical account: each organization creates its own staff.
    if current_user.role == UserRole.superadmin and user_in.role != UserRole.org_admin:
        logger.warning(
            "superadmin actor_id=%s tried to create a user with role=%s",
            current_user.id,
            user_in.role.value,
        )
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Superadmins can only create 'org_admin' accounts.",
        )

    # 3. Check if email already exists globally
    user = find_user_by_email(db, user_in.email)
    if user:
        if (
            current_user.role == UserRole.org_admin
            and user.organization_id != current_user.organization_id
        ):
            # Emails are unique across organizations, so a refusal cannot be
            # hidden; but an org admin probing for other NGOs' staff is logged.
            logger.warning(
                "org_admin actor_id=%s tried to create a user whose email belongs "
                "to another organization",
                current_user.id,
            )
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=_duplicate_email_detail(current_user),
        )

    ## 4. Enforce Multi-Tenancy based on Role
    if current_user.role == UserRole.superadmin:
        # A superadmin creates the org_admin of any organization, but must specify the target organization
        if not user_in.organization_id:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="SuperAdmins must provide an 'organization_id' when creating users."
            )
        target_org_id = user_in.organization_id
        if db.query(Organization.id).filter(Organization.id == target_org_id).first() is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Organization not found.",
            )
    else:
        # This ensures that org_admins can only create users within their own organization, regardless of the input.
        target_org_id = current_user.organization_id

    # 5. Create the DB User object
    db_user = User(
        email=user_in.email,
        full_name=user_in.full_name,
        hashed_password=get_password_hash(user_in.password),
        role=user_in.role,
        is_active=user_in.is_active,
        organization_id=target_org_id,
        must_change_password=True,  # the administrator chose it
        document_type=user_in.document_type.value if user_in.document_type else None,
        document_number=user_in.document_number,
    )
    
    db.add(db_user)
    try:
        db.commit()
    except IntegrityError:
        # Two simultaneous requests with the same email both pass the check
        # above; the unique index stops the second, which used to be a 500.
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=_duplicate_email_detail(current_user),
        )
    db.refresh(db_user)

    logger.info(f"User user_id={db_user.id} created successfully in Org {target_org_id}.")
    
    return db_user

@router.get("/", response_model=List[UserResponse])
def get_users_by_organization(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user)
):
    """
    List all users belonging to the caller's organization.

    - `superadmin`: Returns all users across all organizations.
    - `org_admin`: Returns only users within their own organization.
    - `doctor` / `nurse`: Access denied.

    **Responses:**
    - `200`: List of users.
    - `403`: Caller is a `doctor` or `nurse`.
    """
    # 1. Authorization
    if current_user.role not in {UserRole.superadmin, UserRole.org_admin}:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Not enough privileges to view user lists."
        )

    # 2. Strict Multi-Tenant Query
    if current_user.role == UserRole.superadmin:
        users = db.query(User).all()
    else:
        users = db.query(User).filter(
            User.organization_id == current_user.organization_id
        ).all()
    
    return users

@router.get("/me", response_model=UserResponse)
def get_current_user_profile(
    request: Request,
    current_user: User = Depends(get_current_user_allowing_temporary_password),
    db: Session = Depends(get_db),
):
    """Return the current user's profile, including the NFC keyring so the
    device can repopulate its in-memory key after a cold start. A browser gets
    no keys, and a device that reports holding this exact ring does not get it
    again."""
    return UserResponse(
        id=current_user.id,
        email=current_user.email,
        # Every creation path sets a name; a row edited by hand to NULL shows
        # the email instead of failing the response.
        full_name=current_user.full_name or current_user.email,
        role=current_user.role,
        is_active=current_user.is_active,
        organization_id=current_user.organization_id,
        must_change_password=bool(current_user.must_change_password),
        # The app keeps them to fill the practitioner of visits, offline too.
        document_type=(
            PractitionerDocumentType(current_user.document_type)
            if current_user.document_type
            else None
        ),
        document_number=current_user.document_number,
        **nfc_key_claims(
            role=current_user.role,
            db=db,
            must_change_password=bool(current_user.must_change_password),
            browser=is_browser_request(request),
            held_fingerprint=request.headers.get(NFC_KEYRING_FINGERPRINT_HEADER),
        ),
    )


def _load_manageable_target(
    user_id: str, db: Session, current_user: User, action: str
) -> User:
    """
    Fetch the target user and enforce shared management guards used by both
    the PATCH (deactivate) and DELETE endpoints.

    Guards:
      - Only `superadmin` / `org_admin` may manage users.
      - Nobody may act on their own account (prevents self lock-out).
      - `org_admin` may only act on `doctor` / `nurse` in their OWN organization.
      - `superadmin` accounts can never be targeted through this API.
    """
    if current_user.role not in {UserRole.superadmin, UserRole.org_admin}:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Not enough privileges to manage users.",
        )

    target = db.query(User).filter(User.id == user_id).first()
    if target is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found.",
        )

    if target.id == current_user.id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"You cannot {action} your own account.",
        )

    if target.role == UserRole.superadmin:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="SuperAdmin accounts cannot be managed through this endpoint.",
        )

    if current_user.role == UserRole.org_admin:
        if target.organization_id != current_user.organization_id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="You can only manage users within your own organization.",
            )
        if target.role not in {UserRole.doctor, UserRole.nurse}:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Organization Admins can only manage 'doctor' or 'nurse' accounts.",
            )

    return target


@router.patch("/{user_id}", response_model=UserResponse)
def update_user_status(
    user_id: str,
    user_in: UserUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Activate or deactivate a user (soft state change), or set their identity
    document. A field left out of the body is not changed.

    Deactivating is the safe default for revoking access: the account and its
    audit trail are preserved while login and API access are blocked. It also
    revokes every session, so reactivating the account does not revive them.

    `document_type` and `document_number` go together; both `null` clears
    them. An administrator sets them, not the user: the app writes them into
    the practitioner of every visit the user records.

    - **Allowed roles:** `superadmin`, `org_admin` (scoped to own org / clinical roles).
    - **Responses:**
    - `200`: Updated user.
    - `400`: Attempt to change own account.
    - `403`: Not enough privileges, cross-org, or targeting a superadmin/admin.
    - `404`: User not found.
    - `422`: Empty body, `is_active: null`, or only one of the document fields.
    """
    sent = user_in.model_fields_set
    action = "deactivate" if "is_active" in sent else "update"
    target = _load_manageable_target(user_id, db, current_user, action=action)
    if "is_active" in sent:
        if target.is_active and not user_in.is_active:
            # Reactivating later must not revive tokens issued before (a stolen
            # device's refresh token included).
            revoke_all_sessions(target)
        target.is_active = user_in.is_active
    if "document_type" in sent:
        target.document_type = user_in.document_type.value if user_in.document_type else None
        target.document_number = user_in.document_number
    db.commit()
    db.refresh(target)
    # Field names only: the document number is personal data.
    logger.info(
        "actor_id=%s updated user_id=%s fields=%s active=%s",
        current_user.id, target.id, ",".join(sorted(sent)), target.is_active,
    )
    return target


@router.post("/me/password", response_model=TokenPair)
@limiter.limit(settings.RATE_LIMIT_LOGIN)
def change_own_password(
    request: Request,
    body: PasswordChange,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user_allowing_temporary_password),
):
    """
    Change the caller's own password.

    Every other session of the user ends (a password that may have been exposed
    must not leave a stolen device signed in); this device gets a new token
    pair in the response, so it stays signed in. Clears `must_change_password`.

    - **Allowed roles:** any authenticated user, also on a temporary password
      (with `GET /users/me`, the only routes it reaches; the rest answer `403`
      `password_change_required`).
    - **Responses:**
    - `200`: Password changed; new token pair (same shape as the login response).
    - `400`: The current password is wrong (`code` `current_password_incorrect`),
      or the new one equals it (`password_unchanged`).
    - `422`: The new password breaks the policy (at least 12 characters, at most
      72 bytes, not a common password).
    - `429`: Too many attempts (same limit as the login).
    """
    # Guessing the current password counts against the account like a sign-in,
    # and is counted before it is checked.
    login_throttle.reserve_attempt(db, current_user.email)
    # 400, not 401: a 401 makes the app refresh its session and retry.
    if not verify_password(body.current_password, current_user.hashed_password):
        logger.warning("Password change with a wrong current password user_id=%s", current_user.id)
        raise ApiError(
            status.HTTP_400_BAD_REQUEST,
            "The current password is not correct.",
            code=CURRENT_PASSWORD_INCORRECT,
        )
    login_throttle.clear_failures(db, current_user.email)
    if verify_password(body.new_password, current_user.hashed_password):
        raise ApiError(
            status.HTTP_400_BAD_REQUEST,
            "The new password must be different from the current one.",
            code=PASSWORD_UNCHANGED,
        )

    current_user.hashed_password = get_password_hash(body.new_password)
    current_user.must_change_password = False
    current_user.password_changed_at = datetime.now(timezone.utc)
    revoke_all_sessions(current_user)
    db.commit()
    logger.info("user_id=%s changed their password; other sessions revoked", current_user.id)

    access, refresh = token_pair_for(current_user)
    return TokenPair(
        access_token=access,
        refresh_token=refresh,
        expires_in=settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60,
        must_change_password=False,
        **nfc_key_claims(
            role=current_user.role,
            db=db,
            browser=is_browser_request(request),
        ),
    )


@router.post("/{user_id}/reset-password", response_model=PasswordResetResponse)
def reset_user_password(
    user_id: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Give a user a new temporary password (forgotten, or possibly exposed).

    The server generates it and returns it once; give it to the user, who
    should replace it with their own (`must_change_password` is set). Every
    session of the user ends, so a stolen device stops working too.

    - **Allowed roles:** `superadmin`, `org_admin` (scoped like PATCH).
    - **Responses:**
    - `200`: `{"temporary_password": "..."}`.
    - `400`: Attempt on own account (use POST /users/me/password).
    - `403`: Not enough privileges, cross-org, or targeting a superadmin/admin.
    - `404`: User not found.
    """
    target = _load_manageable_target(user_id, db, current_user, action="reset the password of")
    temporary = generate_temporary_password()
    target.hashed_password = get_password_hash(temporary)
    target.must_change_password = True
    target.password_changed_at = datetime.now(timezone.utc)
    revoke_all_sessions(target)
    db.commit()
    # The user may have paused their own sign-in while trying to remember it.
    login_throttle.clear_failures(db, target.email)
    logger.info("actor_id=%s reset the password of user_id=%s", current_user.id, user_id)
    return PasswordResetResponse(temporary_password=temporary)


@router.post("/{user_id}/revoke-sessions", status_code=status.HTTP_204_NO_CONTENT)
def revoke_user_sessions(
    user_id: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Sign a user out everywhere: every access and refresh token issued so far
    stops working (lost or stolen device). The account stays active; the user
    signs in again. Their devices also stop receiving NFC keys until they do.

    - **Allowed roles:** `superadmin`, `org_admin` (scoped like PATCH).
    - **Responses:**
    - `204`: Sessions revoked.
    - `400`: Attempt on own account.
    - `403`: Not enough privileges, cross-org, or targeting a superadmin/admin.
    - `404`: User not found.
    """
    target = _load_manageable_target(user_id, db, current_user, action="revoke sessions of")
    revoke_all_sessions(target)
    db.commit()
    logger.info("actor_id=%s revoked all sessions of user_id=%s", current_user.id, user_id)
    return None


@router.delete("/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_user(
    user_id: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Permanently delete a user (hard delete).

    - **Allowed roles:** `superadmin`, `org_admin` (scoped to own org / clinical roles).
    - **Guards:** cannot delete your own account; cannot delete a superadmin;
      cannot delete the LAST `org_admin` of an organization (which would leave
      it unmanageable — deactivate or delete the organization instead).
    - **Responses:**
    - `204`: User deleted.
    - `400`: Attempt to delete own account.
    - `403`: Not enough privileges, cross-org, or targeting a superadmin/admin.
    - `404`: User not found.
    - `409`: Target is the last administrator of its organization.
    - `409`: Target is referenced by audit records (deactivate it instead).
    """
    target = _load_manageable_target(user_id, db, current_user, action="delete")

    # Last-admin guard: only a superadmin can reach an org_admin here, and we
    # must not strip an organization of its only administrator.
    if target.role == UserRole.org_admin:
        other_admins = (
            db.query(func.count(User.id))
            .filter(
                User.organization_id == target.organization_id,
                User.role == UserRole.org_admin,
                User.id != target.id,
            )
            .scalar()
        ) or 0
        if other_admins == 0:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    "Cannot delete the last administrator of an organization. "
                    "Provision another admin first, or delete the organization."
                ),
            )

    db.delete(target)
    try:
        db.commit()
    except IntegrityError:
        # NFC telemetry and key events reference the user; deleting it would
        # orphan the audit trail, so the database refuses.
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                "This user is referenced by audit records and cannot be deleted. "
                "Deactivate the account instead."
            ),
        )
    logger.info("actor_id=%s hard-deleted user_id=%s", current_user.id, user_id)
    return None