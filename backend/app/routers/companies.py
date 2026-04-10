from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from typing import List

from ..database import get_db
from ..models import Company, User
from ..schemas import CompanyCreate, CompanyResponse
from ..auth import get_current_user, require_super_admin

router = APIRouter(prefix="/api/companies", tags=["companies"])


@router.get("/", response_model=List[CompanyResponse])
def list_companies(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if current_user.role == "super_admin":
        return db.query(Company).order_by(Company.name).all()
    # dept_admin / user: 자신의 부서가 속한 관계사만
    if current_user.department_id:
        dept = current_user.department
        if dept:
            return db.query(Company).filter(Company.id == dept.company_id).all()
    return []


@router.post("/", response_model=CompanyResponse)
def create_company(
    body: CompanyCreate,
    current_user: User = Depends(require_super_admin),
    db: Session = Depends(get_db),
):
    if db.query(Company).filter(Company.name == body.name).first():
        raise HTTPException(status_code=400, detail="이미 존재하는 관계사 이름입니다.")
    company = Company(**body.model_dump())
    db.add(company)
    db.commit()
    db.refresh(company)
    return company


@router.delete("/{company_id}")
def delete_company(
    company_id: int,
    current_user: User = Depends(require_super_admin),
    db: Session = Depends(get_db),
):
    company = db.query(Company).filter(Company.id == company_id).first()
    if not company:
        raise HTTPException(status_code=404, detail="관계사를 찾을 수 없습니다.")
    db.delete(company)
    db.commit()
    return {"message": "삭제되었습니다."}
