"""
auth.py — Local Postgres JWT authentication
Includes: signup, login, password reset, forgot password.
"""
import os
import uuid
import secrets
from datetime import datetime, timedelta
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from jose import JWTError, jwt
from passlib.context import CryptContext
from sqlalchemy import func
from sqlalchemy.orm import Session
from database import get_db, User, Workspace
from dotenv import load_dotenv

load_dotenv()

_PUBLIC_KEYS = {"", "aibridge-secret-key", "aibridge-super-secret-key-change-this-in-production"}


def _signing_key() -> str:
    """The key that signs sign-in tokens. SECRET_KEY from .env if set to something private; otherwise a random key
    made once and kept in ~/.aibridge/keys/signing.key (0600, outside the repo). The old built-in defaults are
    public on GitHub, so they are never used: anyone could make a valid sign-in with them."""
    env = os.getenv("SECRET_KEY", "").strip()
    if env not in _PUBLIC_KEYS:
        return env
    from pathlib import Path
    path = Path(os.getenv("AIBRIDGE_SIGNING_KEY_FILE", str(Path.home() / ".aibridge" / "keys" / "signing.key")))
    try:
        return path.read_text().strip()
    except FileNotFoundError:
        pass
    path.parent.mkdir(parents=True, exist_ok=True)
    key = secrets.token_urlsafe(48)
    try:
        fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(key)
    except FileExistsError:  # another process made it first
        return path.read_text().strip()
    print(f"[Auth] made a private sign-in key at {path} (set SECRET_KEY in .env to choose your own)")
    return key


SECRET_KEY = _signing_key()
ALGORITHM  = os.getenv("JWT_ALGORITHM", "HS256")
EXPIRE_MIN = int(os.getenv("JWT_EXPIRE_MINUTES", 10080))

pwd_ctx  = CryptContext(schemes=["bcrypt"], deprecated="auto", bcrypt__rounds=12)  # 4 was far too weak; old hashes still verify
security = HTTPBearer()

# In-memory reset token store (use Redis in production)
_reset_tokens: dict = {}


def hash_password(password: str) -> str:
    return pwd_ctx.hash(password)

def verify_password(plain: str, hashed: str) -> bool:
    return pwd_ctx.verify(plain, hashed)

def create_token(user_id: str, email: str) -> str:
    expire = datetime.utcnow() + timedelta(minutes=EXPIRE_MIN)
    return jwt.encode(
        {"sub": user_id, "email": email, "exp": expire},
        SECRET_KEY, algorithm=ALGORITHM
    )

def decode_token(token: str) -> dict:
    try:
        return jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
    except JWTError:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired token. Please log in again."
        )

async def get_current_user(
    credentials: HTTPAuthorizationCredentials = Depends(security),
    db: Session = Depends(get_db)
):
    payload = decode_token(credentials.credentials)
    user    = db.query(User).filter(User.id == payload["sub"]).first()
    if not user:
        raise HTTPException(status_code=401, detail="User not found")
    try:
        from team import store as team_store
        blocked = team_store.login_block_reason(str(user.id))
    except Exception:
        blocked = None
    if blocked:  # access turned off by an admin: an existing sign-in stops working too
        raise HTTPException(status_code=401, detail=blocked)
    return user


async def require_install_team(user=Depends(get_current_user)):
    """The AI team area (Mission Control, Virtual Office, Approvals, agent chat) is shared by everything on this
    install, so only the install's own admins and developers may use it."""
    try:
        from team import store as team_store
        ok = team_store.is_install_team(str(user.id))
    except Exception:
        ok = False
    if not ok:
        raise HTTPException(status_code=403, detail="The AI team area is only for this company's admins and developers.")
    return user


def signup_mode() -> str:
    """Who may create an account: 'invite' (default: only invited emails) or 'open' (anyone, in their own
    empty business). Set AIBRIDGE_SIGNUP=open in backend/.env for trials."""
    return "open" if os.getenv("AIBRIDGE_SIGNUP", "invite").strip().lower() == "open" else "invite"


def signup(email: str, password: str, full_name: str, db: Session) -> dict:
    email = (email or "").strip().lower()
    if db.query(User).filter(func.lower(User.email) == email).first():
        raise HTTPException(status_code=400, detail="Email already registered")
    if len(password or "") < 8:
        raise HTTPException(status_code=400, detail="Use a password of at least 8 characters")
    first_user = db.query(User).first() is None  # a brand-new install: the first person sets it up
    if signup_mode() == "invite" and not first_user and not _pending_invite(email):
        raise HTTPException(status_code=403, detail="This AIBridge is invite-only. Ask your company's AIBridge "
                                                    "admin to invite this email, then sign up again.")
    user = User(
        id        = str(uuid.uuid4()),
        email     = email,
        full_name = full_name,
        password  = hash_password(password)
    )
    db.add(user)
    db.flush()
    invite = _pending_invite(email)
    if not invite:  # an invited email joins the inviting business instead of getting its own
        workspace = Workspace(
            id       = str(uuid.uuid4()),
            owner_id = user.id,
            name     = f"{full_name}'s Workspace",
            plan     = "starter"
        )
        db.add(workspace)
    db.commit()
    db.refresh(user)
    if invite:
        try:
            from team import store as team_store
            team_store.accept_invite(invite, str(user.id))
        except Exception:
            pass

    # Send welcome email (non-blocking)
    try:
        from notifications import notify_signup_welcome
        notify_signup_welcome(email, full_name)
    except Exception:
        pass

    return {
        "success": True,
        "message": ("Account created. You've joined the business that invited you. Please log in."
                    if invite else "Account created successfully. Please log in."),
        "user_id": str(user.id),
        "joined_business": bool(invite),
    }


def _pending_invite(email: str):
    try:
        from team import store as team_store
        return team_store.pending_invite(email)
    except Exception:
        return None


def _business_workspace(user_id: str, db: Session, builders_only: bool = False):
    """The workspace a person works in: the one they own, else the business they're an active member of."""
    ws = db.query(Workspace).filter(Workspace.owner_id == user_id).first()
    if ws:
        return ws
    try:
        from team import store as team_store
        ws_id = team_store.member_workspace(str(user_id))
        if not ws_id:
            return None
        if builders_only:  # ETL / Exchange / Migration pages: admins and developers only
            from privacy import policy
            from team.store import BUILDER_ROLES
            if policy.role_of({"id": str(user_id)}) not in BUILDER_ROLES:
                return None
        return db.query(Workspace).filter(Workspace.id == ws_id).first()
    except Exception:
        return None


def login(email: str, password: str, db: Session) -> dict:
    user = db.query(User).filter(func.lower(User.email) == (email or "").strip().lower()).first()
    if not user or not verify_password(password, user.password):
        raise HTTPException(status_code=401, detail="Invalid email or password")
    try:
        from team import store as team_store
        blocked = team_store.login_block_reason(str(user.id))
    except Exception:
        blocked = None
    if blocked:
        raise HTTPException(status_code=403, detail=blocked)
    try:
        from team import accounts as team_accounts
        team_accounts.record_login(str(user.id))
    except Exception:
        pass
    token     = create_token(str(user.id), user.email)
    workspace = _business_workspace(str(user.id), db)
    return {
        "success":      True,
        "access_token": token,
        "token_type":   "bearer",
        "user": {
            "id":        str(user.id),
            "email":     user.email,
            "full_name": user.full_name,
            "workspace": {
                "id":   str(workspace.id)   if workspace else None,
                "name": workspace.name      if workspace else None,
                "plan": workspace.plan      if workspace else None,
            }
        }
    }


def forgot_password(email: str, db: Session) -> dict:
    """Generate a password reset token and send email."""
    user = db.query(User).filter(User.email == email).first()
    if not user:
        # Don't reveal if email exists
        return {"success": True, "message": "If that email exists, a reset link has been sent."}

    token = secrets.token_urlsafe(32)
    _reset_tokens[token] = {
        "user_id": str(user.id),
        "expires": datetime.utcnow() + timedelta(hours=1)
    }

    try:
        from notifications import notify_password_reset
        notify_password_reset(email, token)
    except Exception as e:
        print(f"Reset email failed: {e}")

    return {"success": True, "message": "If that email exists, a reset link has been sent."}


def reset_password(token: str, new_password: str, db: Session) -> dict:
    """Reset password using the token from email."""
    if token not in _reset_tokens:
        raise HTTPException(status_code=400, detail="Invalid or expired reset token")

    data = _reset_tokens[token]
    if datetime.utcnow() > data["expires"]:
        del _reset_tokens[token]
        raise HTTPException(status_code=400, detail="Reset token has expired")

    user = db.query(User).filter(User.id == data["user_id"]).first()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")

    user.password = hash_password(new_password)
    db.commit()
    del _reset_tokens[token]

    return {"success": True, "message": "Password reset successfully. Please log in."}


def get_user_workspace(user_id: str, db: Session) -> dict:
    """ETL/connector pages: the owner's workspace, also for admins and developers added to it. Others get none."""
    ws = _business_workspace(str(user_id), db, builders_only=True)
    if not ws:
        return {}
    return {"id": str(ws.id), "name": ws.name, "plan": ws.plan}
