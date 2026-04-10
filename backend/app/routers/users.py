import json

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from typing import List, Optional

from ..database import get_db
from ..models import User, Department
from ..schemas import UserCreate, UserResponse, UserPasswordChange, UserUpdate
from ..auth import get_current_user, require_super_admin, require_admin, hash_password

router = APIRouter(prefix="/api/users", tags=["users"])


@router.get("/", response_model=List[UserResponse])
def list_users(
    department_id: Optional[int] = None,
    current_user: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    all_users = db.query(User).order_by(User.username).all()
    if current_user.role == "super_admin":
        if department_id:
            return [u for u in all_users if department_id in u.department_ids]
        return all_users
    else:
        # dept_admin: 자신의 부서가 포함된 사용자 모두 표시 (다중 부서 지원)
        return [u for u in all_users if current_user.department_id in u.department_ids]


@router.post("/", response_model=UserResponse)
def create_user(
    body: UserCreate,
    current_user: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    # department_ids 정규화 (department_ids 우선, 없으면 department_id 단일 사용)
    if body.department_ids is not None:
        dept_ids = body.department_ids
    elif body.department_id:
        dept_ids = [body.department_id]
    else:
        dept_ids = []

    # 권한 체크
    if current_user.role == "dept_admin":
        if body.role != "user":
            raise HTTPException(status_code=403, detail="부서 관리자는 일반 사용자만 생성할 수 있습니다.")
        if dept_ids != [current_user.department_id]:
            raise HTTPException(status_code=403, detail="자신의 부서에만 사용자를 생성할 수 있습니다.")

    # super_admin이 아닌 사용자 생성 시 부서 필수
    if body.role != "super_admin" and not dept_ids:
        raise HTTPException(status_code=400, detail="부서를 선택해 주세요.")

    # 부서 존재 확인
    for did in dept_ids:
        if not db.query(Department).filter(Department.id == did).first():
            raise HTTPException(status_code=404, detail="부서를 찾을 수 없습니다.")

    # 중복 확인
    if db.query(User).filter(User.username == body.username).first():
        raise HTTPException(status_code=400, detail="이미 사용 중인 아이디입니다.")

    primary_dept = dept_ids[0] if dept_ids else None
    extra_ids = dept_ids[1:] if len(dept_ids) > 1 else []

    user = User(
        username=body.username,
        hashed_password=hash_password(body.password),
        display_name=body.display_name,
        role=body.role,
        department_id=primary_dept,
        extra_dept_ids=json.dumps(extra_ids),
        is_active=True,
        must_change_password=True,   # 최초 로그인 시 비밀번호 변경 강제
        allowed_tabs=body.allowed_tabs if body.allowed_tabs else None,
        created_by_id=current_user.id,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


@router.put("/{user_id}", response_model=UserResponse)
def update_user(
    user_id: int,
    body: UserUpdate,
    current_user: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    user = db.query(User).filter(User.id == user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="사용자를 찾을 수 없습니다.")

    # dept_admin은 자신의 부서 user만 수정 가능
    if current_user.role == "dept_admin":
        if user.department_id != current_user.department_id or user.role != "user":
            raise HTTPException(status_code=403, detail="권한이 없습니다.")

    if body.display_name is not None:
        user.display_name = body.display_name
    if body.is_active is not None:
        user.is_active = body.is_active
    if body.allowed_tabs is not None:
        _VALID_TABS = {'chat', 'docs', 'proposal', 'catalog', 'quote', 'hotel', 'seminar', 'layout'}
        if body.allowed_tabs:
            tabs = [t.strip() for t in body.allowed_tabs.split(',') if t.strip()]
            invalid = [t for t in tabs if t not in _VALID_TABS]
            if invalid:
                raise HTTPException(status_code=400, detail=f"유효하지 않은 탭: {', '.join(invalid)}")
            user.allowed_tabs = ','.join(tabs) if tabs else None
        else:
            user.allowed_tabs = None
    if body.department_ids is not None:
        if body.department_ids:
            user.department_id = body.department_ids[0]
            user.extra_dept_ids = json.dumps(body.department_ids[1:])
        else:
            user.department_id = None
            user.extra_dept_ids = "[]"

    db.commit()
    db.refresh(user)
    return user


@router.put("/{user_id}/password")
def change_password(
    user_id: int,
    body: UserPasswordChange,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    user = db.query(User).filter(User.id == user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="사용자를 찾을 수 없습니다.")

    # 자기 자신이거나 super_admin이어야 함
    if current_user.id != user_id and current_user.role != "super_admin":
        # dept_admin은 자신의 부서 user 비밀번호 변경 가능
        if current_user.role == "dept_admin" and user.department_id == current_user.department_id and user.role == "user":
            pass
        else:
            raise HTTPException(status_code=403, detail="권한이 없습니다.")

    user.hashed_password = hash_password(body.new_password)
    # 본인이 직접 변경하면 강제 변경 플래그 해제, 관리자가 타인 변경하면 다시 강제 설정
    if current_user.id == user_id:
        user.must_change_password = False
    else:
        user.must_change_password = True
    db.commit()
    return {"message": "비밀번호가 변경되었습니다."}


@router.delete("/{user_id}")
def delete_user(
    user_id: int,
    current_user: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    user = db.query(User).filter(User.id == user_id).first()
    if not user:
        raise HTTPException(status_code=404, detail="사용자를 찾을 수 없습니다.")

    # 자기 자신 삭제 불가
    if user.id == current_user.id:
        raise HTTPException(status_code=400, detail="자신의 계정은 삭제할 수 없습니다.")

    # dept_admin은 자신의 부서 일반 user만 삭제 가능
    if current_user.role == "dept_admin":
        if user.department_id != current_user.department_id or user.role != "user":
            raise HTTPException(status_code=403, detail="권한이 없습니다.")

    db.delete(user)
    db.commit()
    return {"message": "삭제되었습니다."}
