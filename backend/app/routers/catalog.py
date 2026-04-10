import os
import urllib.parse
from fastapi import APIRouter, Depends, HTTPException, BackgroundTasks
from fastapi.responses import Response, StreamingResponse, FileResponse
from sqlalchemy.orm import Session

from ..database import get_db
from ..models import Product, User, CatalogSavedProposal
from ..schemas import (
    ProductResponse, ProductUpdate,
    ScanResultResponse,
    CatalogPptxRequest,
    CatalogSavedProposalResponse,
)
from ..auth import get_current_user
from ..services import catalog_service
from ..services.pptx_catalog_service import generate_catalog_pptx, reload_excel_cache
from ..config import settings

router = APIRouter(prefix="/api/catalog", tags=["catalog"])


# ── 제품 카탈로그 ────────────────────────────────────────────────

@router.post("/scan", response_model=ScanResultResponse)
def scan_nas(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """NAS 이미지 폴더 스캔 → products DB 갱신 (super_admin / dept_admin 전용)."""
    if current_user.role not in ("super_admin", "dept_admin"):
        raise HTTPException(status_code=403, detail="관리자 권한이 필요합니다.")
    result = catalog_service.scan_nas(db)
    return result


@router.get("/products", response_model=list[ProductResponse])
def list_products(
    category: str = None,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """전체 제품 목록 (카테고리 필터 선택)."""
    q = db.query(Product)
    if category:
        q = q.filter(Product.category.ilike(f"%{category}%"))
    return q.order_by(Product.code).all()


@router.get("/search", response_model=list[ProductResponse])
def search_products(
    q: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """코드 / 이름 / 시리즈로 제품 검색.
    4글자 이상이면 NAS 파일 시스템도 직접 탐색해 미등록 제품까지 반환.
    """
    if not q or len(q) < 1:
        return []

    db_results = catalog_service.search_products(q, db)

    # 4글자 이상: NAS 접두사 검색으로 미등록 제품까지 포함
    if len(q) >= 4:
        db_codes = {p.code for p in db_results}
        nas_results = catalog_service.search_nas_by_prefix(q, db)
        for p in nas_results:
            if p.code not in db_codes:
                db_results.append(p)
                db_codes.add(p.code)

    return sorted(db_results, key=lambda p: p.code)[:15]


@router.get("/product/{code}", response_model=ProductResponse)
def get_product(
    code: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    product = db.query(Product).filter(Product.code == code.upper()).first()
    if not product:
        # DB에 없으면 NAS에서 직접 탐색하여 자동 등록 시도
        product = catalog_service.find_and_register(code.upper(), db)
    if not product:
        raise HTTPException(status_code=404, detail=f"제품 코드 {code} 를 찾을 수 없습니다. NAS 스캔을 먼저 실행하거나 코드를 확인해 주세요.")
    return product


@router.patch("/product/{code}", response_model=ProductResponse)
def update_product(
    code: str,
    body: ProductUpdate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """제품 수동 보완 (size_full, material 등)."""
    if current_user.role not in ("super_admin", "dept_admin"):
        raise HTTPException(status_code=403, detail="관리자 권한이 필요합니다.")
    product = db.query(Product).filter(Product.code == code.upper()).first()
    if not product:
        raise HTTPException(status_code=404, detail="제품을 찾을 수 없습니다.")
    for field, value in body.model_dump(exclude_none=True).items():
        setattr(product, field, value)
    db.commit()
    db.refresh(product)
    return product


@router.get("/image/{code}")
def get_image(
    code: str,
    db: Session = Depends(get_db),
):
    """NAS 이미지를 프록시 서빙."""
    product = db.query(Product).filter(Product.code == code.upper()).first()
    if not product:
        raise HTTPException(status_code=404, detail="제품을 찾을 수 없습니다.")
    img_path = os.path.join(settings.NAS_BASE, product.image_path)
    if not os.path.exists(img_path):
        raise HTTPException(status_code=404, detail="이미지 파일을 찾을 수 없습니다.")
    ext = os.path.splitext(img_path)[1].lower()
    media_type = "image/png" if ext == ".png" else "image/jpeg"
    with open(img_path, "rb") as f:
        return Response(content=f.read(), media_type=media_type)


# ── Excel 캐시 리로드 ─────────────────────────────────────────────

@router.post("/reload-excel")
def reload_excel(
    current_user: User = Depends(get_current_user),
):
    """Excel 제품 정보 캐시 리로드 (파일 변경 후 호출)."""
    if current_user.role not in ("super_admin", "dept_admin"):
        raise HTTPException(status_code=403, detail="관리자 권한이 필요합니다.")
    result = reload_excel_cache()
    return {"loaded": len(result), "message": f"Excel 캐시 리로드 완료 ({len(result)}개 코드)"}


# ── PPTX 생성 ────────────────────────────────────────────────────

@router.post("/pptx")
def generate_pptx(
    req: CatalogPptxRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """카탈로그 제안서 PPTX 생성."""
    spaces_raw = [
        {
            "space_name": sp.space_name,
            "items": [{"code": it.code, "qty": it.qty} for it in sp.items],
        }
        for sp in req.spaces
    ]
    try:
        pptx_bytes = generate_catalog_pptx(
            project_title=req.project_title,
            client_name=req.client_name,
            date_str=req.date_str,
            spaces=spaces_raw,
            db=db,
        )
    except FileNotFoundError as e:
        raise HTTPException(status_code=500, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"PPTX 생성 실패: {e}")

    def _safe(s: str) -> str:
        return (s or '').replace("/", "-").replace("\\", "-").strip()

    filename_stem = f"{_safe(req.project_title)}_{_safe(req.client_name)}"[:80]
    encoded = urllib.parse.quote(filename_stem + ".pptx")
    return Response(
        content=pptx_bytes,
        media_type="application/vnd.openxmlformats-officedocument.presentationml.presentation",
        headers={"Content-Disposition": f'attachment; filename="catalog.pptx"; filename*=UTF-8\'\'{encoded}'},
    )


# ── 저장된 제안서 ──────────────────────────────────────────────────

def _safe_filename(s: str) -> str:
    return (s or '').replace("/", "-").replace("\\", "-").replace(" ", "_").strip()


@router.post("/proposals", response_model=CatalogSavedProposalResponse)
def save_catalog_proposal(
    req: CatalogPptxRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """카탈로그 제안서 PPTX를 서버에 저장."""
    spaces_raw = [
        {"space_name": sp.space_name, "items": [{"code": it.code, "qty": it.qty} for it in sp.items]}
        for sp in req.spaces
    ]
    try:
        pptx_bytes = generate_catalog_pptx(
            project_title=req.project_title,
            client_name=req.client_name,
            date_str=req.date_str,
            spaces=spaces_raw,
            db=db,
        )
    except FileNotFoundError as e:
        raise HTTPException(status_code=500, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"PPTX 생성 실패: {e}")

    # 저장 디렉터리 생성
    save_dir = settings.CATALOG_PROPOSALS_DIR
    os.makedirs(save_dir, exist_ok=True)

    filename = f"{_safe_filename(req.project_title)}_{_safe_filename(req.client_name)}_{_safe_filename(req.date_str)}.pptx"
    # DB id 없이 임시 저장 후 id로 rename
    import tempfile, shutil
    tmp_fd, tmp_path = tempfile.mkstemp(suffix='.pptx', dir=save_dir)
    try:
        with os.fdopen(tmp_fd, 'wb') as f:
            f.write(pptx_bytes)
        proposal = CatalogSavedProposal(
            project_title=req.project_title,
            client_name=req.client_name or '',
            date_str=req.date_str or '',
            filename=filename,
            file_path=tmp_path,
            created_by=current_user.id,
        )
        db.add(proposal)
        db.commit()
        db.refresh(proposal)
        # id가 생긴 뒤 실제 파일명으로 이동
        final_path = os.path.join(save_dir, f"{proposal.id}_{filename}")
        shutil.move(tmp_path, final_path)
        proposal.file_path = final_path
        db.commit()
        db.refresh(proposal)
    except Exception:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)
        raise
    return proposal


@router.get("/proposals", response_model=list[CatalogSavedProposalResponse])
def list_catalog_proposals(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """저장된 제안서 목록 반환 (최신순)."""
    return (
        db.query(CatalogSavedProposal)
        .order_by(CatalogSavedProposal.created_at.desc())
        .all()
    )


@router.get("/proposals/{proposal_id}/download")
def download_catalog_proposal(
    proposal_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """저장된 제안서 다운로드."""
    proposal = db.query(CatalogSavedProposal).filter(CatalogSavedProposal.id == proposal_id).first()
    if not proposal:
        raise HTTPException(status_code=404, detail="저장된 제안서를 찾을 수 없습니다.")
    if not os.path.exists(proposal.file_path):
        raise HTTPException(status_code=404, detail="파일이 존재하지 않습니다.")
    encoded = urllib.parse.quote(proposal.filename)
    return FileResponse(
        path=proposal.file_path,
        media_type="application/vnd.openxmlformats-officedocument.presentationml.presentation",
        headers={"Content-Disposition": f'attachment; filename="catalog.pptx"; filename*=UTF-8\'\'{encoded}'},
    )


@router.delete("/proposals/{proposal_id}", status_code=204)
def delete_catalog_proposal(
    proposal_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """저장된 제안서 삭제 (파일 + DB)."""
    proposal = db.query(CatalogSavedProposal).filter(CatalogSavedProposal.id == proposal_id).first()
    if not proposal:
        raise HTTPException(status_code=404, detail="저장된 제안서를 찾을 수 없습니다.")
    if os.path.exists(proposal.file_path):
        os.remove(proposal.file_path)
    db.delete(proposal)
    db.commit()
