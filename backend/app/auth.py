from typing import Optional

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from jose import JWTError, jwt
import bcrypt as _bcrypt
from sqlalchemy.orm import Session

from .config import settings
from .database import get_db

bearer_scheme = HTTPBearer(auto_error=False)


# ── 비밀번호 ──────────────────────────────────────
def hash_password(password: str) -> str:
    return _bcrypt.hashpw(password.encode("utf-8"), _bcrypt.gensalt()).decode("utf-8")


def verify_password(plain: str, hashed: str) -> bool:
    return _bcrypt.checkpw(plain.encode("utf-8"), hashed.encode("utf-8"))


# ── JWT ──────────────────────────────────────────
def create_access_token(data: dict, expires_delta=None) -> str:
    # exp 없음 — 토큰 자체는 만료되지 않음
    # 유효성은 DB의 계정 존재 여부(is_active)로만 판단
    payload = data.copy()
    return jwt.encode(payload, settings.SECRET_KEY, algorithm=settings.ALGORITHM)


def decode_token(token: str) -> Optional[dict]:
    try:
        # verify_exp=False: exp 클레임이 있어도 만료 검증 안 함 (기존 토큰 하위호환)
        return jwt.decode(
            token, settings.SECRET_KEY,
            algorithms=[settings.ALGORITHM],
            options={"verify_exp": False},
        )
    except JWTError:
        return None


# ── FastAPI 의존성 ─────────────────────────────────
def get_current_user(
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(bearer_scheme),
    db: Session = Depends(get_db),
):
    from .models import User  # avoid circular import

    if not credentials:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="인증이 필요합니다.")

    payload = decode_token(credentials.credentials)
    if not payload:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="토큰이 유효하지 않습니다.")

    user_id = payload.get("sub")
    user = db.query(User).filter(User.id == int(user_id)).first()
    if not user or not user.is_active:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="유효하지 않은 계정입니다.")
    return user


def require_super_admin(current_user=Depends(get_current_user)):
    if current_user.role != "super_admin":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="최고 관리자 권한이 필요합니다.")
    return current_user


def require_admin(current_user=Depends(get_current_user)):
    """dept_admin 이상"""
    if current_user.role not in ("super_admin", "dept_admin"):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="관리자 권한이 필요합니다.")
    return current_user


def check_dept_access(department_id: int, current_user) -> None:
    """super_admin 은 모든 부서 접근 가능. 나머지는 자신의 부서(들)만."""
    if current_user.role == "super_admin":
        return
    if department_id not in current_user.department_ids:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="해당 부서에 대한 접근 권한이 없습니다.")
