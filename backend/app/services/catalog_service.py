"""
NAS 이미지 폴더 스캔 → 제품 카탈로그 DB 자동 구축.

파일명 패턴 예시: ARON_데스크_직각기본형1200_DKAR12WH001.png
  → code: DKAR12WH001

NAS 경로: NAS_BASE / NAS_IMAGE_DIR 하위 모든 이미지 파일 스캔.
"""
import os
import re
from pathlib import Path
from sqlalchemy.orm import Session

from ..models import Product
from ..config import settings

# 제품 코드 정규식 (완화):
#   영문 2~10자 + 숫자 1~5자 + 영문 1~6자 + 숫자 1~5자
# 예) DKAR12WH001 / PBC2400BK01 / AB10C1 / ABCDEF12GH123 등
_CODE_PAT = re.compile(r'([A-Z]{2,10}\d{1,5}[A-Z]{1,6}\d{1,5})')

# NAS 폴더명에서 카테고리명 추출 (숫자 prefix 제거)
_NUM_PAT = re.compile(r'^\d+[\-\s]+')


def _strip_num(name: str) -> str:
    return _NUM_PAT.sub('', name).strip()


def _extract_code(filename: str) -> str | None:
    """파일명에서 제품 코드 추출."""
    upper = filename.upper()
    m = _CODE_PAT.search(upper)
    return m.group(1) if m else None


def _parse_name_from_filename(filename: str, series: str) -> str:
    """파일명에서 제품 설명명 추출. 코드 부분 제거."""
    stem = Path(filename).stem
    # 코드 부분 제거
    cleaned = _CODE_PAT.sub('', stem).strip(' _-')
    # 언더스코어를 공백으로
    cleaned = cleaned.replace('_', ' ').strip()
    return cleaned if cleaned else series


def _extract_size(filename: str) -> str | None:
    """파일명에서 mm 규격(1200, 1400 등) 추출."""
    m = re.search(r'(\d{3,4})(?=mm|_|\s|$)', filename, re.IGNORECASE)
    return m.group(1) if m else None


def _extract_color(code: str) -> str | None:
    """코드에서 색상코드 추출 (예: DKAR12WH001 → WH)."""
    m = re.search(r'[A-Z]{2,6}\d{2}([A-Z]{2,3})\d{2,3}', code)
    return m.group(1) if m else None


def _parse_folder_meta(rel_path: str) -> dict:
    """
    NAS 상대경로에서 category/subcategory/series/group 파싱.
    예: 01 이미지/01 워크스테이션(workstation)/01 데스크시스템(desk system)/03 아론(aron)/01 썸네일/01 아론 일자형 데스크/파일.png
    """
    parts = Path(rel_path).parts
    # parts[0] = '01 이미지'
    meta = {"category": None, "subcategory": None, "series": None, "product_type": None}
    if len(parts) > 1:
        raw_cat = parts[1]
        # 괄호 안 영문 제거 → "01 워크스테이션(workstation)" → "워크스테이션"
        meta["category"] = re.sub(r'\(.*?\)', '', _strip_num(raw_cat)).strip()
    if len(parts) > 2:
        raw_sub = parts[2]
        meta["subcategory"] = re.sub(r'\(.*?\)', '', _strip_num(raw_sub)).strip()
    if len(parts) > 3:
        raw_ser = parts[3]
        meta["series"] = re.sub(r'\(.*?\)', '', _strip_num(raw_ser)).strip().upper()
    # product_type: 파일명에서 '데스크', '체어' 등 추출
    filename = parts[-1] if parts else ""
    for pt in ['데스크', '체어', '소파', '테이블', '스토리지', '화이트보드', '파티션', '스크린']:
        if pt in filename:
            meta["product_type"] = pt
            break
    return meta


def scan_nas(db: Session) -> dict:
    """
    NAS 이미지 폴더를 스캔해서 products 테이블 구축.
    NAS_IMAGE_DIR 하위 모든 이미지 파일 대상.
    Returns: {added, updated, total}
    """
    nas_image_root = os.path.join(settings.NAS_BASE, settings.NAS_IMAGE_DIR)
    added = updated = 0

    for dirpath, dirnames, filenames in os.walk(nas_image_root):
        # 시스템·숨김 폴더 건너뜀
        dirnames[:] = [d for d in dirnames if not d.startswith('.') and d.lower() not in ('$recycle.bin', 'system volume information')]
        # .DS_Store, Thumbs.db 등 시스템 파일 제외
        image_files = [f for f in filenames if f.lower().endswith(('.jpg', '.jpeg', '.png'))
                       and not f.startswith('.') and f.lower() not in ('thumbs.db',)]

        for fname in image_files:
            code = _extract_code(fname)
            if not code:
                continue

            full_path = os.path.join(dirpath, fname)
            # NAS base 기준 상대경로
            rel_path = os.path.relpath(full_path, settings.NAS_BASE).replace('\\', '/')

            meta = _parse_folder_meta(rel_path)
            series = meta["series"] or ""
            name = _parse_name_from_filename(fname, series)
            size_label = _extract_size(fname)
            color_code = _extract_color(code)

            existing = db.query(Product).filter(Product.code == code).first()
            if existing:
                # 이미지 경로 갱신
                if existing.image_path != rel_path:
                    existing.image_path = rel_path
                    updated += 1
            else:
                product = Product(
                    code=code,
                    name=name,
                    series=series,
                    category=meta["category"],
                    subcategory=meta["subcategory"],
                    product_type=meta["product_type"],
                    size_label=size_label,
                    color_code=color_code,
                    image_path=rel_path,
                )
                db.add(product)
                added += 1

    db.commit()
    total = db.query(Product).count()
    return {"added": added, "updated": updated, "total": total}


def find_and_register(code: str, db: Session):
    """
    NAS를 직접 탐색해서 코드가 포함된 이미지를 찾고 DB에 즉시 등록.
    NAS 스캔 없이 코드를 직접 입력했을 때 폴백으로 사용.
    """
    nas_image_root = os.path.join(settings.NAS_BASE, settings.NAS_IMAGE_DIR)
    if not os.path.exists(nas_image_root):
        return None

    for dirpath, dirnames, filenames in os.walk(nas_image_root):
        dirnames[:] = [d for d in dirnames if not d.startswith('.') and d.lower() not in ('$recycle.bin', 'system volume information')]
        for fname in filenames:
            if not fname.lower().endswith(('.jpg', '.jpeg', '.png')):
                continue
            extracted = _extract_code(fname)
            if extracted != code:
                continue
            # 파일 발견 → DB에 등록
            full_path = os.path.join(dirpath, fname)
            rel_path = os.path.relpath(full_path, settings.NAS_BASE).replace('\\', '/')
            meta = _parse_folder_meta(rel_path)
            series = meta["series"] or ""
            product = Product(
                code=code,
                name=_parse_name_from_filename(fname, series),
                series=series,
                category=meta["category"],
                subcategory=meta["subcategory"],
                product_type=meta["product_type"],
                size_label=_extract_size(fname),
                color_code=_extract_color(code),
                image_path=rel_path,
            )
            db.add(product)
            db.commit()
            db.refresh(product)
            return product
    return None


def get_image_bytes(code: str, db: Session) -> bytes | None:
    """코드로 NAS 이미지 바이트 반환."""
    product = db.query(Product).filter(Product.code == code).first()
    if not product:
        return None
    full_path = os.path.join(settings.NAS_BASE, product.image_path)
    if not os.path.exists(full_path):
        return None
    with open(full_path, 'rb') as f:
        return f.read()


def search_products(q: str, db: Session, limit: int = 20) -> list:
    """코드 또는 이름으로 제품 검색."""
    return (
        db.query(Product)
        .filter(
            Product.code.ilike(f'%{q}%') |
            Product.name.ilike(f'%{q}%') |
            Product.series.ilike(f'%{q}%')
        )
        .order_by(Product.code)
        .limit(limit)
        .all()
    )


def search_nas_by_prefix(q: str, db: Session, limit: int = 15) -> list:
    """
    NAS 파일 시스템에서 코드가 q(접두사)로 시작하는 제품을 직접 탐색.
    DB에 없는 제품은 자동 등록 후 반환.
    4글자 이상 쿼리에서만 호출 권장.
    """
    q_upper = q.upper()
    nas_root = os.path.join(settings.NAS_BASE, settings.NAS_IMAGE_DIR)
    if not os.path.exists(nas_root):
        return []

    found_codes: set[str] = set()
    results: list[Product] = []

    for dirpath, _dirs, filenames in os.walk(nas_root):
        _dirs[:] = [d for d in _dirs if not d.startswith('.') and d.lower() not in ('$recycle.bin', 'system volume information')]
        for fname in filenames:
            if not fname.lower().endswith(('.jpg', '.jpeg', '.png')):
                continue
            code = _extract_code(fname)
            if not code or not code.startswith(q_upper) or code in found_codes:
                continue
            found_codes.add(code)

            # DB에서 먼저 확인
            product = db.query(Product).filter(Product.code == code).first()
            if not product:
                # DB에 없으면 즉시 등록
                full_path = os.path.join(dirpath, fname)
                rel_path = os.path.relpath(full_path, settings.NAS_BASE).replace('\\', '/')
                meta = _parse_folder_meta(rel_path)
                series = meta["series"] or ""
                product = Product(
                    code=code,
                    name=_parse_name_from_filename(fname, series),
                    series=series,
                    category=meta["category"],
                    subcategory=meta["subcategory"],
                    product_type=meta["product_type"],
                    size_label=_extract_size(fname),
                    color_code=_extract_color(code),
                    image_path=rel_path,
                )
                db.add(product)
                try:
                    db.commit()
                    db.refresh(product)
                except Exception:
                    db.rollback()
                    product = db.query(Product).filter(Product.code == code).first()
                    if not product:
                        continue

            results.append(product)
            if len(results) >= limit:
                return results

    return results
