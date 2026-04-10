from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from typing import List, Optional

from ..database import get_db
from ..models import Department, Company, User
from ..schemas import DepartmentCreate, DepartmentResponse
from ..auth import get_current_user, require_super_admin

router = APIRouter(prefix="/api/departments", tags=["departments"])


@router.get("/", response_model=List[DepartmentResponse])
def list_departments(
    company_id: Optional[int] = None,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if current_user.role == "super_admin":
        q = db.query(Department)
        if company_id:
            q = q.filter(Department.company_id == company_id)
        return q.order_by(Department.name).all()

    # dept_admin / user: 자신에게 할당된 모든 부서 반환 (다중 부서 지원)
    dept_ids = current_user.department_ids
    if dept_ids:
        return db.query(Department).filter(Department.id.in_(dept_ids)).order_by(Department.name).all()
    return []


@router.post("/", response_model=DepartmentResponse)
def create_department(
    body: DepartmentCreate,
    current_user: User = Depends(require_super_admin),
    db: Session = Depends(get_db),
):
    if not db.query(Company).filter(Company.id == body.company_id).first():
        raise HTTPException(status_code=404, detail="관계사를 찾을 수 없습니다.")
    dept = Department(**body.model_dump())
    db.add(dept)
    db.commit()
    db.refresh(dept)
    return dept


@router.delete("/{department_id}")
def delete_department(
    department_id: int,
    current_user: User = Depends(require_super_admin),
    db: Session = Depends(get_db),
):
    dept = db.query(Department).filter(Department.id == department_id).first()
    if not dept:
        raise HTTPException(status_code=404, detail="부서를 찾을 수 없습니다.")
    db.delete(dept)
    db.commit()
    return {"message": "삭제되었습니다."}
