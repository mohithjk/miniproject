"""Authentication, token encryption, JWT handling, and GitHub OAuth endpoints."""
import secrets
from datetime import datetime, timedelta, timezone
from typing import Optional
from urllib.parse import quote, urlencode, urlsplit

import httpx
import jwt
from cryptography.fernet import Fernet, InvalidToken
from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import RedirectResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import resolve_redirect_uri, settings
from app.db import get_db
from app.models import Member, Project, User
from app.schemas import TokenResponse, UserResponse

auth_router = APIRouter(prefix="/auth", tags=["auth"])
security = HTTPBearer(auto_error=False)


# --- Fernet Token Encryption ---
def _get_fernet() -> Fernet:
    return Fernet(settings.FERNET_KEY.encode())


def encrypt_token(token: str) -> str:
    """Encrypt a plain GitHub access token."""
    if not token:
        return ""
    f = _get_fernet()
    return f.encrypt(token.encode()).decode()


def decrypt_token(token_enc: str) -> str:
    """Decrypt an encrypted GitHub access token."""
    if not token_enc:
        return ""
    f = _get_fernet()
    try:
        return f.decrypt(token_enc.encode()).decode()
    except InvalidToken:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to decrypt GitHub token: encryption key mismatch or corrupted token",
        )


# --- JWT Handling ---
def create_access_token(user_id: int, expires_delta: Optional[timedelta] = None) -> str:
    """Create a signed JWT session token."""
    expire = datetime.now(timezone.utc) + (
        expires_delta or timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES)
    )
    payload = {
        "sub": str(user_id),
        "iat": datetime.now(timezone.utc),
        "exp": expire,
    }
    return jwt.encode(payload, settings.SECRET_KEY, algorithm=settings.JWT_ALGORITHM)


def decode_access_token(token: str) -> dict:
    """Decode and validate a JWT access token."""
    try:
        return jwt.decode(token, settings.SECRET_KEY, algorithms=[settings.JWT_ALGORITHM])
    except jwt.ExpiredSignatureError:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Session token expired",
            headers={"WWW-Authenticate": "Bearer"},
        )
    except jwt.PyJWTError:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid authentication credentials",
            headers={"WWW-Authenticate": "Bearer"},
        )


# --- FastAPI Dependencies ---
async def get_current_user(
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(security),
    db: AsyncSession = Depends(get_db),
) -> User:
    """FastAPI dependency to extract and verify the logged-in User."""
    if not credentials or not credentials.credentials:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Not authenticated",
            headers={"WWW-Authenticate": "Bearer"},
        )

    payload = decode_access_token(credentials.credentials)
    user_id_raw = payload.get("sub")
    if not user_id_raw:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid token payload",
            headers={"WWW-Authenticate": "Bearer"},
        )

    try:
        user_id = int(user_id_raw)
    except ValueError:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid user ID in token",
            headers={"WWW-Authenticate": "Bearer"},
        )

    stmt = select(User).where(User.id == user_id)
    result = await db.execute(stmt)
    user = result.scalar_one_or_none()

    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="User not found",
            headers={"WWW-Authenticate": "Bearer"},
        )

    return user


async def require_member(
    request: Request,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> Project:
    """
    Enforce that the authenticated user is a member of the project identified
    by 'id' or 'project_id' in the route path.
    """
    raw_id = request.path_params.get("id") or request.path_params.get("project_id")
    if not raw_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Project ID missing from path parameters",
        )

    try:
        project_id = int(raw_id)
    except ValueError:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid project ID format",
        )

    # Fetch project
    stmt = select(Project).where(Project.id == project_id)
    result = await db.execute(stmt)
    project = result.scalar_one_or_none()

    if not project:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Project not found",
        )

    # Check membership: either member record exists or user is the project owner
    member_stmt = select(Member).where(
        Member.project_id == project_id,
        Member.user_id == current_user.id,
    )
    member_result = await db.execute(member_stmt)
    member = member_result.scalar_one_or_none()

    if not member and project.owner_id != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access forbidden: You are not a member of this project",
        )

    return project


# --- GitHub OAuth State & Redirect Validation ---
def validate_safe_redirect(redirect: Optional[str]) -> Optional[str]:
    """Allow only safe relative app paths (e.g. '/invite/token'); reject external URLs."""
    if redirect is None:
        return None
    cleaned = redirect.strip()
    if not cleaned:
        return None
    if any(ch in cleaned for ch in ("\\", "\r", "\n", "\t", "\x00")):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid redirect URL",
        )
    if not cleaned.startswith("/") or cleaned.startswith("//"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid redirect URL",
        )
    parsed = urlsplit(cleaned)
    if parsed.scheme or parsed.netloc or not parsed.path.startswith("/"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid redirect URL",
        )
    return cleaned


def create_oauth_state(
    redirect_to: Optional[str],
    role: Optional[str],
    purpose: str = "github_oauth_state",
    redirect_uri: Optional[str] = None,
) -> str:
    """Create a short-lived signed JWT carrying validated OAuth redirect & role."""
    now = datetime.now(timezone.utc)
    payload = {
        "purpose": purpose,
        "nonce": secrets.token_urlsafe(16),
        "redirect": redirect_to,
        "role": role,
        "redirect_uri": redirect_uri,
        "iat": now,
        "exp": now + timedelta(minutes=10),
    }
    return jwt.encode(payload, settings.SECRET_KEY, algorithm=settings.JWT_ALGORITHM)


def _decode_oauth_state_payload(
    state: str,
    expected_purpose: str = "github_oauth_state",
) -> tuple[Optional[str], Optional[str], Optional[str]]:
    """Verify and extract redirect path, role, and OAuth callback URI from a signed state token."""
    try:
        payload = jwt.decode(state, settings.SECRET_KEY, algorithms=[settings.JWT_ALGORITHM])
    except jwt.PyJWTError:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid or expired OAuth state",
        )

    if payload.get("purpose") != expected_purpose:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid OAuth state",
        )

    redirect_raw = payload.get("redirect")
    safe_redirect = validate_safe_redirect(redirect_raw) if isinstance(redirect_raw, str) else None
    role_raw = payload.get("role")
    role = role_raw if role_raw in {"student", "mentor"} else None
    redirect_uri_raw = payload.get("redirect_uri")
    redirect_uri = redirect_uri_raw if isinstance(redirect_uri_raw, str) and redirect_uri_raw else None
    return safe_redirect, role, redirect_uri


def decode_oauth_state(
    state: str,
    expected_purpose: str = "github_oauth_state",
) -> tuple[Optional[str], Optional[str]]:
    """Verify and extract redirect path and role from a signed OAuth state token."""
    safe_redirect, role, _ = _decode_oauth_state_payload(state, expected_purpose=expected_purpose)
    return safe_redirect, role


# --- GitHub OAuth Endpoints ---
@auth_router.get("/github/login")
async def github_login(
    request: Request,
    role: Optional[str] = None,
    redirect: Optional[str] = None,
    state: Optional[str] = None,
):
    """Redirect user to GitHub OAuth authorize screen with signed or caller-provided state."""
    callback_uri = resolve_redirect_uri(settings.GITHUB_REDIRECT_URI, request)
    if state is not None:
        if not settings.GITHUB_CLIENT_ID:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="GitHub OAuth is not configured",
            )
        if len(state) < 16 or len(state) > 128:
            raise HTTPException(status_code=400, detail="Invalid OAuth state")
        state_token = state
    else:
        safe_redirect = validate_safe_redirect(redirect)
        safe_role = role if role in {"student", "mentor"} else None
        state_token = create_oauth_state(safe_redirect, safe_role, redirect_uri=callback_uri)
    github_auth_url = (
        "https://github.com/login/oauth/authorize"
        f"?client_id={settings.GITHUB_CLIENT_ID}"
        f"&redirect_uri={quote(callback_uri, safe=':/')}"
        "&scope=read:user%20public_repo"
        f"&state={quote(state_token, safe='')}"
    )
    return RedirectResponse(url=github_auth_url)


@auth_router.get("/github/callback", response_model=TokenResponse)
async def github_callback(
    request: Request,
    code: str,
    state: Optional[str] = None,
    db: AsyncSession = Depends(get_db),
):
    """Exchange GitHub OAuth code for access token, upsert user, and return JWT."""
    redirect_to: Optional[str] = None
    role: Optional[str] = None
    state_redirect_uri: Optional[str] = None
    if state is not None:
        redirect_to, role, state_redirect_uri = _decode_oauth_state_payload(state)

    callback_uri = state_redirect_uri or resolve_redirect_uri(settings.GITHUB_REDIRECT_URI, request)
    token_url = "https://github.com/login/oauth/access_token"
    token_payload = {
        "client_id": settings.GITHUB_CLIENT_ID,
        "client_secret": settings.GITHUB_CLIENT_SECRET,
        "code": code,
        "redirect_uri": callback_uri,
    }

    async with httpx.AsyncClient() as client:
        # 1. Exchange code for GitHub token
        token_res = await client.post(
            token_url,
            json=token_payload,
            headers={"Accept": "application/json"},
        )
        if token_res.status_code != status.HTTP_200_OK:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Failed to retrieve token from GitHub",
            )

        token_data = token_res.json()
        gh_access_token = token_data.get("access_token")
        if not gh_access_token:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"GitHub OAuth error: {token_data.get('error_description', 'No access token')}",
            )

        # 2. Fetch user profile
        user_res = await client.get(
            "https://api.github.com/user",
            headers={
                "Authorization": f"Bearer {gh_access_token}",
                "User-Agent": "AI-Project-Coordinator",
            },
        )
        if user_res.status_code != status.HTTP_200_OK:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Failed to fetch user profile from GitHub",
            )

        profile = user_res.json()
        gh_id = profile["id"]
        username = profile.get("login") or f"user_{gh_id}"
        avatar_url = profile.get("avatar_url")

    # 3. Upsert user in database
    encrypted_token = encrypt_token(gh_access_token)
    stmt = select(User).where(User.github_id == gh_id)
    result = await db.execute(stmt)
    user = result.scalar_one_or_none()

    if user:
        user.username = username
        user.avatar_url = avatar_url
        user.gh_token_enc = encrypted_token
        if role in {"student", "mentor"}:
            user.account_role = role
    else:
        user = User(
            github_id=gh_id,
            username=username,
            avatar_url=avatar_url,
            gh_token_enc=encrypted_token,
            auth_provider="github",
            account_role=role if role in {"student", "mentor"} else "student",
        )
        db.add(user)

    await db.commit()
    await db.refresh(user)

    # 4. Issue JWT session token
    jwt_token = create_access_token(user.id)
    return TokenResponse(
        access_token=jwt_token,
        token_type="bearer",
        user=UserResponse.model_validate(user),
        redirect_to=redirect_to,
        role=role or user.account_role,
    )


# --- Google OAuth Endpoints (Mentor Sign-In) ---
@auth_router.get("/google/login")
async def google_login(
    request: Request,
    role: Optional[str] = "mentor",
    redirect: Optional[str] = None,
    state: Optional[str] = None,
):
    """Redirect mentor to Google OAuth consent screen with signed state."""
    if not settings.GOOGLE_CLIENT_ID:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Google OAuth is not configured",
        )

    callback_uri = resolve_redirect_uri(settings.GOOGLE_REDIRECT_URI, request)
    if state is not None:
        if len(state) < 16 or len(state) > 128:
            raise HTTPException(status_code=400, detail="Invalid OAuth state")
        state_token = state
    else:
        safe_redirect = validate_safe_redirect(redirect)
        safe_role = role if role in {"student", "mentor"} else "mentor"
        state_token = create_oauth_state(
            safe_redirect,
            safe_role,
            purpose="google_oauth_state",
            redirect_uri=callback_uri,
        )

    google_auth_url = "https://accounts.google.com/o/oauth2/v2/auth?" + urlencode(
        {
            "client_id": settings.GOOGLE_CLIENT_ID,
            "redirect_uri": callback_uri,
            "response_type": "code",
            "scope": "openid email profile",
            "access_type": "online",
            "prompt": "select_account",
            "state": state_token,
        }
    )
    return RedirectResponse(url=google_auth_url)


@auth_router.get("/google/callback", response_model=TokenResponse)
async def google_callback(
    request: Request,
    code: str,
    state: Optional[str] = None,
    db: AsyncSession = Depends(get_db),
):
    """Exchange Google OAuth code for user profile, upsert mentor User, and return JWT."""
    if not settings.GOOGLE_CLIENT_ID or not settings.GOOGLE_CLIENT_SECRET:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Google OAuth is not configured",
        )

    redirect_to: Optional[str] = None
    role: Optional[str] = "mentor"
    state_redirect_uri: Optional[str] = None
    if state is not None:
        redirect_to, parsed_role, state_redirect_uri = _decode_oauth_state_payload(
            state,
            expected_purpose="google_oauth_state",
        )
        if parsed_role:
            role = parsed_role

    callback_uri = state_redirect_uri or resolve_redirect_uri(settings.GOOGLE_REDIRECT_URI, request)
    async with httpx.AsyncClient() as client:
        token_res = await client.post(
            "https://oauth2.googleapis.com/token",
            data={
                "client_id": settings.GOOGLE_CLIENT_ID,
                "client_secret": settings.GOOGLE_CLIENT_SECRET,
                "code": code,
                "redirect_uri": callback_uri,
                "grant_type": "authorization_code",
            },
            headers={"Accept": "application/json"},
        )
        if token_res.status_code != status.HTTP_200_OK:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Failed to retrieve token from Google",
            )

        token_data = token_res.json()
        google_access_token = token_data.get("access_token")
        if not google_access_token:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Google OAuth error: {token_data.get('error_description', 'No access token')}",
            )

        user_res = await client.get(
            "https://openidconnect.googleapis.com/v1/userinfo",
            headers={"Authorization": f"Bearer {google_access_token}"},
        )
        if user_res.status_code != status.HTTP_200_OK:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Failed to fetch user profile from Google",
            )

        profile = user_res.json()
        google_sub = str(profile.get("sub") or "")
        if not google_sub:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Google profile missing account identifier",
            )
        email = profile.get("email")
        display_name = (profile.get("name") or "").strip()
        fallback_name = email.split("@")[0] if isinstance(email, str) and "@" in email else f"mentor_{google_sub[:8]}"
        username = display_name or fallback_name
        avatar_url = profile.get("picture")

    stmt = select(User).where(User.google_id == google_sub)
    user = (await db.execute(stmt)).scalar_one_or_none()
    if user:
        user.username = username
        user.email = email
        user.avatar_url = avatar_url
        user.auth_provider = "google"
        user.account_role = role or "mentor"
    else:
        user = User(
            google_id=google_sub,
            email=email,
            username=username,
            avatar_url=avatar_url,
            auth_provider="google",
            account_role=role or "mentor",
        )
        db.add(user)

    await db.commit()
    await db.refresh(user)

    jwt_token = create_access_token(user.id)
    return TokenResponse(
        access_token=jwt_token,
        token_type="bearer",
        user=UserResponse.model_validate(user),
        redirect_to=redirect_to,
        role=user.account_role,
    )
