import json
from datetime import datetime
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session
from sqlalchemy import text

from ..auth import get_current_user
from ..models import User
from ..database import get_db

router = APIRouter(prefix="/api/layout", tags=["layout"])


class LayoutSaveCreate(BaseModel):
    project_name: str
    project_data: dict  # the full snapshot JSON


class LayoutSaveOut(BaseModel):
    id: int
    project_name: str
    created_by: Optional[int]
    created_at: Optional[str]
    updated_at: Optional[str]


class LayoutSaveDetail(LayoutSaveOut):
    project_data: dict


@router.get("/saves", response_model=List[LayoutSaveOut])
def list_saves(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """현재 사용자의 레이아웃 저장 목록"""
    rows = db.execute(
        text("SELECT id, project_name, created_by, created_at, updated_at FROM layout_saves WHERE created_by = :uid ORDER BY updated_at DESC"),
        {"uid": current_user.id},
    ).fetchall()
    return [
        LayoutSaveOut(
            id=r[0],
            project_name=r[1],
            created_by=r[2],
            created_at=r[3],
            updated_at=r[4],
        )
        for r in rows
    ]


@router.post("/saves", response_model=LayoutSaveOut, status_code=201)
def create_save(
    body: LayoutSaveCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """새 레이아웃 프로젝트 저장"""
    now = datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%S")
    data_str = json.dumps(body.project_data, ensure_ascii=False)
    result = db.execute(
        text(
            "INSERT INTO layout_saves (project_name, project_data, created_by, created_at, updated_at) "
            "VALUES (:name, :data, :uid, :now, :now)"
        ),
        {"name": body.project_name, "data": data_str, "uid": current_user.id, "now": now},
    )
    db.commit()
    new_id = result.lastrowid
    return LayoutSaveOut(
        id=new_id,
        project_name=body.project_name,
        created_by=current_user.id,
        created_at=now,
        updated_at=now,
    )


@router.get("/saves/{save_id}", response_model=LayoutSaveDetail)
def get_save(
    save_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """저장된 레이아웃 프로젝트 단건 조회"""
    row = db.execute(
        text("SELECT id, project_name, project_data, created_by, created_at, updated_at FROM layout_saves WHERE id = :id AND created_by = :uid"),
        {"id": save_id, "uid": current_user.id},
    ).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="프로젝트를 찾을 수 없습니다.")
    data = json.loads(row[2]) if isinstance(row[2], str) else row[2]
    return LayoutSaveDetail(
        id=row[0],
        project_name=row[1],
        project_data=data,
        created_by=row[3],
        created_at=row[4],
        updated_at=row[5],
    )


@router.put("/saves/{save_id}", response_model=LayoutSaveOut)
def update_save(
    save_id: int,
    body: LayoutSaveCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """기존 레이아웃 프로젝트 덮어쓰기"""
    row = db.execute(
        text("SELECT id FROM layout_saves WHERE id = :id AND created_by = :uid"),
        {"id": save_id, "uid": current_user.id},
    ).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="프로젝트를 찾을 수 없습니다.")
    now = datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%S")
    data_str = json.dumps(body.project_data, ensure_ascii=False)
    db.execute(
        text("UPDATE layout_saves SET project_name=:name, project_data=:data, updated_at=:now WHERE id=:id"),
        {"name": body.project_name, "data": data_str, "now": now, "id": save_id},
    )
    db.commit()
    return LayoutSaveOut(
        id=save_id,
        project_name=body.project_name,
        created_by=current_user.id,
        created_at=now,
        updated_at=now,
    )


@router.delete("/saves/{save_id}", status_code=204)
def delete_save(
    save_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """레이아웃 프로젝트 삭제"""
    row = db.execute(
        text("SELECT id FROM layout_saves WHERE id = :id AND created_by = :uid"),
        {"id": save_id, "uid": current_user.id},
    ).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="프로젝트를 찾을 수 없습니다.")
    db.execute(text("DELETE FROM layout_saves WHERE id = :id"), {"id": save_id})
    db.commit()
