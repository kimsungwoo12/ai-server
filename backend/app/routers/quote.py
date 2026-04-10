import os
import re
import unicodedata
from datetime import datetime
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response, FileResponse
from sqlalchemy.orm import Session

from ..database import get_db
from ..models import QuotePriceItem, QuoteSavedProposal, Product, User
from ..schemas import (
    QuotePriceItemResponse, QuotePriceItemUpdate,
    QuoteRequest, QuoteSavedResponse, QuoteScanResult,
)
from ..auth import get_current_user
from ..config import settings
from ..services import quote_price_service
from ..services.quote_excel_service import generate_quote_xlsx

router = APIRouter(prefix="/api/quote", tags=["quote"])


def _safe_filename(s: str) -> str:
    s = unicodedata.normalize("NFC", s)
    s = re.sub(r'[\\/:*?"<>|]', '_', s)
    return s[:80]


# ── 진단 엔드포인트 ───────────────────────────────────────────

@router.get("/debug")
def debug_price_dir(
    current_user: User = Depends(get_current_user),
):
    """단가표 폴더 구조와 Excel 헤더를 진단."""
    import openpyxl

    price_dir = os.path.join(settings.NAS_BASE, settings.QUOTE_PRICE_DIR)
    result = {
        "nas_base": settings.NAS_BASE,
        "quote_price_dir": settings.QUOTE_PRICE_DIR,
        "full_path": price_dir,
        "path_exists": os.path.exists(price_dir),
        "folders": [],
        "xlsx_files": [],
        "header_samples": [],
    }

    if not result["path_exists"]:
        return result

    for dirpath, dirnames, filenames in os.walk(price_dir):
        dirnames[:] = [d for d in dirnames if not d.startswith('.')]
        rel = os.path.relpath(dirpath, price_dir)
        result["folders"].append(rel)
        for f in filenames:
            ext = f.lower().rsplit('.', 1)[-1] if '.' in f else ''
            if ext not in ('xlsx', 'xls') or f.startswith('~$'):
                continue
            fpath = os.path.join(dirpath, f)
            info = {"path": os.path.join(rel, f), "ext": ext, "sheets": []}
            try:
                if ext == 'xlsx':
                    wb = openpyxl.load_workbook(fpath, read_only=True, data_only=True)
                    for ws in wb.worksheets:
                        rows_preview = [list(row[:15]) for i, row in enumerate(ws.iter_rows(min_row=1, max_row=5, values_only=True)) if i < 5]
                        info["sheets"].append({"name": ws.title, "first_5_rows": rows_preview})
                    wb.close()
                else:  # xls
                    import xlrd
                    wb = xlrd.open_workbook(fpath)
                    for ws in wb.sheets():
                        rows_preview = [list(ws.row_values(r))[:15] for r in range(min(5, ws.nrows))]
                        info["sheets"].append({"name": ws.name, "first_5_rows": rows_preview})
            except Exception as e:
                info["error"] = str(e)
            result["xlsx_files"].append(info)

    return result


# ── 진단: 스캔 사전 점검 ─────────────────────────────────────

@router.get("/scan-check")
def scan_check(current_user: User = Depends(get_current_user)):
    """스캔 전 환경 점검: xlrd 설치 여부, 폴더 존재, 파일 목록."""
    import os
    price_dir = os.path.join(settings.NAS_BASE, settings.QUOTE_PRICE_DIR)

    result = {
        "nas_base": settings.NAS_BASE,
        "quote_price_dir": settings.QUOTE_PRICE_DIR,
        "full_path": price_dir,
        "path_exists": os.path.exists(price_dir),
        "xlrd_available": False,
        "openpyxl_available": False,
        "excel_files": [],
    }

    try:
        import xlrd
        result["xlrd_available"] = True
        result["xlrd_version"] = xlrd.__version__
    except ImportError:
        result["xlrd_error"] = "xlrd 미설치 — pip install xlrd>=2.0.1 필요"

    try:
        import openpyxl
        result["openpyxl_available"] = True
    except ImportError:
        pass

    if result["path_exists"]:
        for dirpath, dirnames, filenames in os.walk(price_dir):
            dirnames[:] = [d for d in dirnames if not d.startswith('.')]
            for f in filenames:
                ext = os.path.splitext(f)[1].lower()
                if ext in ('.xlsx', '.xls') and not f.startswith('~$'):
                    result["excel_files"].append({
                        "file": os.path.relpath(os.path.join(dirpath, f), price_dir),
                        "ext": ext,
                    })

    return result


# ── 테스트 아이템 삽입 (UI 동작 확인용) ──────────────────────

@router.post("/test-insert")
def test_insert(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """테스트용 샘플 품목을 DB에 직접 삽입 (UI 동작 확인용)."""
    if current_user.role not in ("super_admin", "dept_admin"):
        raise HTTPException(status_code=403, detail="관리자 권한이 필요합니다.")

    samples = [
        {"code": "CHOFBRROYAL", "name": "ROYAL) 체어", "spec": "W620×D630×H880", "category": "CHAIR",
         "unit": "EA", "cost_price": 350000, "list_price": 560000, "install_rate": 10, "profit_rate": 20},
        {"code": "TEST-DESK01", "name": "테스트 데스크", "spec": "W1400×D700×H740", "category": "DESK",
         "unit": "EA", "cost_price": 200000, "list_price": 320000, "install_rate": 10, "profit_rate": 20},
    ]

    inserted = []
    for s in samples:
        existing = db.query(QuotePriceItem).filter(QuotePriceItem.code == s["code"]).first()
        if existing:
            inserted.append(f"{s['code']} (이미 존재 — 업데이트)")
            for k, v in s.items():
                setattr(existing, k if k != "cost" else "cost_price", v)
        else:
            db.add(QuotePriceItem(**{
                "category": s["category"], "subcategory": None,
                "code": s["code"], "name": s["name"], "spec": s["spec"],
                "unit": s["unit"], "cost_price": s["cost_price"],
                "list_price": s["list_price"], "install_rate": s["install_rate"],
                "profit_rate": s["profit_rate"], "source_file": "test",
            }))
            inserted.append(f"{s['code']} (신규 삽입)")

    db.commit()
    return {"inserted": inserted, "total": db.query(QuotePriceItem).count()}


# ── 단가표 스캔 ────────────────────────────────────────────────

@router.post("/scan", response_model=QuoteScanResult)
def scan_price_list(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if current_user.role not in ("super_admin", "dept_admin"):
        raise HTTPException(status_code=403, detail="관리자 권한이 필요합니다.")
    result = quote_price_service.scan_price_list(db)
    return result


# ── 카테고리 트리 ─────────────────────────────────────────────

@router.get("/categories")
def get_categories(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return quote_price_service.get_categories(db)


# ── 품목 목록 / 검색 ──────────────────────────────────────────

@router.get("/items", response_model=list[QuotePriceItemResponse])
def list_items(
    q: str = "",
    category: str = "",
    subcategory: str = "",
    limit: int = 60,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return quote_price_service.search_items(
        q=q,
        category=category or None,
        subcategory=subcategory or None,
        db=db,
        limit=limit,
    )


@router.get("/lookup/{code}")
def lookup_item(
    code: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """코드로 단가표 → 카탈로그 순서로 제품 정보 조회. 없으면 빈 정보 반환."""
    code = code.strip().upper()
    # 1) 단가표 DB
    item = db.query(QuotePriceItem).filter(QuotePriceItem.code == code).first()
    if item:
        return {
            "code": item.code, "name": item.name, "spec": item.spec or "",
            "unit": item.unit, "cost_price": item.cost_price,
            "list_price": item.list_price, "install_rate": item.install_rate,
            "profit_rate": item.profit_rate, "has_image": False,
        }
    # 2) 카탈로그 Products
    product = db.query(Product).filter(Product.code == code).first()
    if product:
        return {
            "code": product.code,
            "name": product.name,
            "spec": product.size_full or product.size_label or "",
            "unit": "EA",
            "cost_price": 0, "list_price": 0,
            "install_rate": 10, "profit_rate": 20,
            "has_image": bool(product.image_path),
        }
    # 3) 없음 → 빈 껍데기 반환 (수동입력 허용)
    return {
        "code": code, "name": "", "spec": "", "unit": "EA",
        "cost_price": 0, "list_price": 0,
        "install_rate": 10, "profit_rate": 20, "has_image": False,
    }


@router.get("/item/{item_id}", response_model=QuotePriceItemResponse)
def get_item(
    item_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    item = db.query(QuotePriceItem).filter(QuotePriceItem.id == item_id).first()
    if not item:
        raise HTTPException(status_code=404, detail="품목을 찾을 수 없습니다.")
    return item


@router.patch("/item/{item_id}", response_model=QuotePriceItemResponse)
def update_item(
    item_id: int,
    body: QuotePriceItemUpdate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if current_user.role not in ("super_admin", "dept_admin"):
        raise HTTPException(status_code=403, detail="관리자 권한이 필요합니다.")
    item = db.query(QuotePriceItem).filter(QuotePriceItem.id == item_id).first()
    if not item:
        raise HTTPException(status_code=404, detail="품목을 찾을 수 없습니다.")
    for field, value in body.model_dump(exclude_unset=True).items():
        setattr(item, field, value)
    db.commit()
    db.refresh(item)
    return item


# ── 이미지 프록시 (Product 테이블 재활용) ─────────────────────

@router.get("/image/{code}")
def get_item_image(
    code: str,
    db: Session = Depends(get_db),
):
    """제품 이미지 반환 — 인증 불필요 (img 태그에서 직접 사용).
    1) Products 테이블 image_path 우선
    2) NAS 이미지 폴더를 코드명으로 직접 검색 (하위 폴더 포함)
    """
    code = code.upper()

    # 1) 카탈로그 Products 테이블
    product = db.query(Product).filter(Product.code == code).first()
    if product and product.image_path:
        img_path = os.path.join(settings.NAS_BASE, product.image_path)
        if os.path.exists(img_path):
            with open(img_path, "rb") as f:
                data = f.read()
            ext = os.path.splitext(img_path)[1].lower()
            media_type = "image/jpeg" if ext in (".jpg", ".jpeg") else "image/png"
            return Response(content=data, media_type=media_type)

    # 2) NAS 이미지 폴더에서 코드명 파일 직접 검색
    img_root = os.path.join(settings.NAS_BASE, settings.NAS_IMAGE_DIR)
    if os.path.exists(img_root):
        for dirpath, _, filenames in os.walk(img_root):
            for fname in filenames:
                name_no_ext = os.path.splitext(fname)[0].upper()
                if name_no_ext == code:
                    fpath = os.path.join(dirpath, fname)
                    with open(fpath, "rb") as f:
                        data = f.read()
                    ext = os.path.splitext(fname)[1].lower()
                    media_type = "image/jpeg" if ext in (".jpg", ".jpeg") else "image/png"
                    return Response(content=data, media_type=media_type)

    raise HTTPException(status_code=404, detail="이미지 없음")


# ── 견적서 생성 (즉시 다운로드) ───────────────────────────────

@router.post("/generate")
def generate_quote(
    req: QuoteRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if not req.items:
        raise HTTPException(status_code=400, detail="품목이 없습니다.")

    items_dicts = [it.model_dump() for it in req.items]
    terms_dict  = req.terms.model_dump() if req.terms else None
    try:
        xlsx_bytes = generate_quote_xlsx(
            items=items_dicts,
            project_title=req.project_title,
            client_name=req.client_name,
            manager_name=req.manager_name,
            date_str=req.date_str,
            db=db,
            terms=terms_dict,
        )
    except Exception as e:
        import traceback; traceback.print_exc()
        raise HTTPException(status_code=500, detail=f"Excel 생성 오류: {e}")

    today = datetime.now().strftime("%y%m%d")
    safe_title = _safe_filename(req.project_title or "견적서")
    safe_client = _safe_filename(req.client_name or "")
    display_name = f"(견적서){today}_{safe_client}_{safe_title}_우피아.xlsx"

    return Response(
        content=xlsx_bytes,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{_url_encode(display_name)}"},
    )


# ── 견적서 저장 ────────────────────────────────────────────────

@router.post("/proposals", response_model=QuoteSavedResponse)
def save_quote(
    req: QuoteRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if not req.items:
        raise HTTPException(status_code=400, detail="품목이 없습니다.")

    items_dicts = [it.model_dump() for it in req.items]
    terms_dict  = req.terms.model_dump() if req.terms else None
    try:
        xlsx_bytes = generate_quote_xlsx(
            items=items_dicts,
            project_title=req.project_title,
            client_name=req.client_name,
            manager_name=req.manager_name,
            date_str=req.date_str,
            db=db,
            terms=terms_dict,
        )
    except Exception as e:
        import traceback; traceback.print_exc()
        raise HTTPException(status_code=500, detail=f"Excel 생성 오류: {e}")

    os.makedirs(settings.QUOTE_PROPOSALS_DIR, exist_ok=True)

    today = datetime.now().strftime("%y%m%d")
    safe_title = _safe_filename(req.project_title or "견적서")
    safe_client = _safe_filename(req.client_name or "")
    display_name = f"(견적서){today}_{safe_client}_{safe_title}_우피아.xlsx"

    record = QuoteSavedProposal(
        project_title=req.project_title,
        client_name=req.client_name,
        manager_name=req.manager_name,
        date_str=req.date_str,
        filename=display_name,
        file_path="",
        created_by=current_user.id,
    )
    db.add(record)
    db.flush()

    file_path = os.path.join(settings.QUOTE_PROPOSALS_DIR, f"quote_{record.id}.xlsx")
    with open(file_path, "wb") as f:
        f.write(xlsx_bytes)
    record.file_path = file_path
    db.commit()
    db.refresh(record)
    return record


@router.get("/proposals", response_model=list[QuoteSavedResponse])
def list_proposals(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return (
        db.query(QuoteSavedProposal)
        .order_by(QuoteSavedProposal.created_at.desc())
        .limit(50)
        .all()
    )


@router.get("/proposals/{proposal_id}/download")
def download_proposal(
    proposal_id: int,
    db: Session = Depends(get_db),
):
    rec = db.query(QuoteSavedProposal).filter(QuoteSavedProposal.id == proposal_id).first()
    if not rec:
        raise HTTPException(status_code=404, detail="견적서를 찾을 수 없습니다.")
    if not os.path.exists(rec.file_path):
        raise HTTPException(status_code=404, detail="파일이 없습니다.")
    return FileResponse(
        path=rec.file_path,
        filename=rec.filename,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )


@router.delete("/proposals/{proposal_id}")
def delete_proposal(
    proposal_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    rec = db.query(QuoteSavedProposal).filter(QuoteSavedProposal.id == proposal_id).first()
    if not rec:
        raise HTTPException(status_code=404, detail="견적서를 찾을 수 없습니다.")
    if os.path.exists(rec.file_path):
        os.remove(rec.file_path)
    db.delete(rec)
    db.commit()
    return {"ok": True}


def _url_encode(s: str) -> str:
    import urllib.parse
    return urllib.parse.quote(s, safe="")
