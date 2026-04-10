"""
NAS 카다로그 단가표 폴더 스캔 → quote_price_items DB 구축.
"""
import os
import re
from pathlib import Path
from sqlalchemy.orm import Session

from ..models import QuotePriceItem
from ..config import settings

# ── 정확 매핑 ─────────────────────────────────────────────────
_HEADER_MAP = {
    "제품코드": "code", "품목코드": "code", "코드": "code", "code": "code",
    "품번": "code", "모델번호": "code", "모델": "code", "제품번호": "code",
    "모델코드": "code", "아이템코드": "code", "itemcode": "code",
    "자재코드": "code", "품목번호": "code", "상품코드": "code",
    "item": "code", "itemno": "code", "partno": "code", "partnumber": "code",
    "제품코드명": "code", "품번호": "code", "시리즈코드": "code",
    "제품명": "name", "품명": "name", "이름": "name", "name": "name",
    "품목명": "name", "명칭": "name", "제품명칭": "name",
    "모델명": "name", "아이템명": "name", "상품명": "name",
    "제품명칭": "name", "시리즈명": "name", "제품시리즈": "name",
    "규격": "spec", "사이즈": "spec", "크기": "spec", "spec": "spec",
    "치수": "spec", "size": "spec", "사양": "spec", "제품규격": "spec",
    "외형치수": "spec", "제품사이즈": "spec",
    "단위": "unit", "unit": "unit",
    "원가": "cost", "매입가": "cost", "공급가": "cost", "매입단가": "cost",
    "원가단가": "cost", "매입원가": "cost",
    "단가": "list_price", "정가": "list_price", "제출가": "list_price",
    "판매가": "list_price", "price": "list_price", "공급단가": "list_price",
    "제안가": "list_price", "소비자가": "list_price", "소비자단가": "list_price",
    "납품단가": "list_price", "출고단가": "list_price", "판매단가": "list_price",
    "시공비": "install_rate", "시공비율": "install_rate", "설치비": "install_rate",
    "시공율": "install_rate", "설치비율": "install_rate",
    "이익율": "profit_rate", "이익률": "profit_rate", "마진": "profit_rate",
    "마진율": "profit_rate", "마진률": "profit_rate",
}


def _normalize(s) -> str:
    s = re.sub(r'[\r\n\t]+', ' ', str(s).strip())
    s = re.sub(r'[^\w가-힣ㄱ-ㅣ]', '', s)
    return s.lower()


def _fuzzy_field(key: str):
    if not key:
        return None
    if key.endswith("코드") or key.endswith("번호"):
        return "code"
    if key.endswith("명") or key.endswith("명칭") or key.endswith("품명"):
        return "name"
    if "원가" in key or ("매입" in key and "가" in key):
        return "cost"
    if ("단가" in key or "제안가" in key or "판매가" in key) and "매입" not in key and "원" not in key[:3]:
        return "list_price"
    if "시공" in key or ("설치" in key and ("비" in key or "율" in key)):
        return "install_rate"
    if "이익" in key or "마진" in key:
        return "profit_rate"
    if key == "단위" or key.endswith("단위"):
        return "unit"
    if "규격" in key or "사이즈" in key or "크기" in key or "치수" in key:
        return "spec"
    return None


def _to_int(v) -> int:
    if v is None:
        return 0
    try:
        cleaned = re.sub(r'[^\d\.]', '', str(v).split()[0] if str(v).strip() else '0')
        return int(float(cleaned)) if cleaned else 0
    except Exception:
        return 0


def _strip_num(name: str) -> str:
    return re.sub(r'^[\d\s\-\.]+', '', name).strip()


def _iter_excel_sheets(fpath: str):
    ext = os.path.splitext(fpath)[1].lower()
    if ext == ".xlsx":
        try:
            import openpyxl
            wb = openpyxl.load_workbook(fpath, read_only=True, data_only=True)
            for ws in wb.worksheets:
                rows = [tuple(row) for row in ws.iter_rows(values_only=True)]
                yield ws.title, rows
            wb.close()
        except Exception as e:
            print(f"[scan] xlsx 오류 {os.path.basename(fpath)}: {e}")
    elif ext == ".xls":
        try:
            import xlrd
            wb = xlrd.open_workbook(fpath)
            for ws in wb.sheets():
                rows = [tuple(ws.row_values(r)) for r in range(ws.nrows)]
                yield ws.name, rows
        except Exception as e:
            print(f"[scan] xls 오류 {os.path.basename(fpath)}: {e}")


def _detect_header_row(rows, fname=""):
    for row_idx, row in enumerate(rows[:30]):
        mapping = {}
        for col_idx, cell in enumerate(row):
            if cell is None or cell == "":
                continue
            key = _normalize(str(cell))
            if not key:
                continue
            field = _HEADER_MAP.get(key) or _fuzzy_field(key)
            if field and field not in mapping:
                mapping[field] = col_idx
        if "code" in mapping and "name" in mapping:
            print(f"[scan] 헤더 감지 성공: {fname} row={row_idx+1} map={mapping}")
            return row_idx, mapping

    preview = [list(str(c)[:20] for c in r[:8]) for r in rows[:3]]
    print(f"[scan] 헤더 감지 실패: {fname} | 첫3행={preview}")
    return -1, {}


def _safe_col(row, col_map, field):
    idx = col_map.get(field)
    if idx is None or idx >= len(row):
        return None
    v = row[idx]
    return v if v != "" else None


def scan_price_list(db: Session) -> dict:
    price_dir = os.path.join(settings.NAS_BASE, settings.QUOTE_PRICE_DIR)
    added = updated = skipped = files_found = 0
    _xlrd_ok = True
    _scan_error = ""

    if not os.path.exists(price_dir):
        return {
            "added": 0, "updated": 0, "total": db.query(QuotePriceItem).count(),
            "files_found": 0, "skipped_sheets": 0, "warning": "",
            "error": f"단가표 폴더 없음: {price_dir}",
        }

    try:
        import xlrd  # noqa
    except ImportError:
        _xlrd_ok = False
        print("[scan] xlrd 미설치 — .xls 파일 스킵됩니다.")

    # 이번 스캔에서 처리한 코드를 캐싱하여 중복 INSERT 방지
    seen: dict = {}  # code → QuotePriceItem

    try:
        for dirpath, dirnames, filenames in os.walk(price_dir):
            dirnames[:] = [d for d in dirnames if not d.startswith('.')]
            excel_files = [
                f for f in filenames
                if f.lower().endswith(('.xlsx', '.xls')) and not f.startswith('~$')
            ]
            if not excel_files:
                continue

            rel = os.path.relpath(dirpath, price_dir)
            parts = [p for p in Path(rel).parts if p != '.']
            category = _strip_num(parts[0]) if parts else None
            subcategory = _strip_num(parts[1]) if len(parts) > 1 else None

            for fname in excel_files:
                fpath = os.path.join(dirpath, fname)
                files_found += 1

                for sheet_name, rows in _iter_excel_sheets(fpath):
                    if not rows:
                        continue
                    header_row, col_map = _detect_header_row(rows, f"{fname}/{sheet_name}")
                    if header_row < 0:
                        skipped += 1
                        continue

                    for row in rows[header_row + 1:]:
                        try:
                            code_raw = _safe_col(row, col_map, "code")
                            name_raw = _safe_col(row, col_map, "name")
                            if not code_raw or not name_raw:
                                continue

                            code = str(code_raw).strip().upper()
                            name = str(name_raw).strip()

                            # xlrd가 숫자로 읽는 경우 정리 (e.g. "123.0" → "123")
                            if code.endswith(".0") and not code[:-2].isdigit() is False:
                                code = code[:-2]

                            if not code or not name:
                                continue
                            # 헤더행이 데이터로 읽히는 경우 스킵
                            if _normalize(code) in _HEADER_MAP:
                                continue

                            spec_raw = _safe_col(row, col_map, "spec")
                            spec = str(spec_raw).strip() if spec_raw else None
                            unit_raw = _safe_col(row, col_map, "unit")
                            unit = str(unit_raw).strip() if unit_raw else "EA"
                            cost = _to_int(_safe_col(row, col_map, "cost"))
                            list_price = _to_int(_safe_col(row, col_map, "list_price"))
                            install_rate = _to_int(_safe_col(row, col_map, "install_rate"))
                            profit_rate = _to_int(_safe_col(row, col_map, "profit_rate"))

                            # 이미 이번 스캔에서 처리한 코드 → 업데이트만
                            if code in seen:
                                obj = seen[code]
                                obj.name = name
                                if spec: obj.spec = spec
                                if cost: obj.cost_price = cost
                                if list_price: obj.list_price = list_price
                                updated += 1
                                continue

                            # DB에서 조회
                            existing = db.query(QuotePriceItem).filter(
                                QuotePriceItem.code == code
                            ).first()

                            if existing:
                                existing.name = name
                                existing.spec = spec
                                existing.unit = unit or "EA"
                                existing.cost_price = cost
                                existing.list_price = list_price
                                if install_rate: existing.install_rate = install_rate
                                if profit_rate: existing.profit_rate = profit_rate
                                existing.category = category or existing.category
                                existing.subcategory = subcategory or existing.subcategory
                                existing.source_file = fname
                                seen[code] = existing
                                updated += 1
                            else:
                                new_item = QuotePriceItem(
                                    category=category, subcategory=subcategory,
                                    code=code, name=name, spec=spec,
                                    unit=unit or "EA",
                                    cost_price=cost, list_price=list_price,
                                    install_rate=install_rate or 10,
                                    profit_rate=profit_rate or 20,
                                    source_file=fname,
                                )
                                db.add(new_item)
                                seen[code] = new_item
                                added += 1

                        except Exception as row_err:
                            print(f"[scan] 행 처리 오류 ({fname}): {row_err}")
                            continue

        db.commit()

    except Exception as e:
        print(f"[scan] 스캔 예외: {e}")
        try:
            db.rollback()
        except Exception:
            pass
        _scan_error = str(e)

    total = db.query(QuotePriceItem).count()
    warning = ""
    if not _xlrd_ok:
        warning = "xlrd 미설치 — .xls 파일을 읽지 못했습니다. pip install xlrd>=2.0.1"
    elif skipped > 0 and total == 0:
        warning = f"{skipped}개 시트에서 헤더를 인식하지 못했습니다. 서버 콘솔 로그를 확인하세요."

    result = {
        "added": added, "updated": updated, "total": total,
        "files_found": files_found, "skipped_sheets": skipped,
        "warning": warning, "error": _scan_error,
    }
    print(f"[scan] 완료: {result}")
    return result


def get_categories(db: Session) -> list:
    rows = db.query(QuotePriceItem.category, QuotePriceItem.subcategory).distinct().all()
    tree: dict = {}
    for cat, sub in rows:
        cat = cat or "기타"
        if cat not in tree:
            tree[cat] = {"category": cat, "subcategories": [], "count": 0}
        if sub and sub not in tree[cat]["subcategories"]:
            tree[cat]["subcategories"].append(sub)
    for cat in tree:
        tree[cat]["count"] = db.query(QuotePriceItem).filter(
            QuotePriceItem.category == cat
        ).count()
    return sorted(tree.values(), key=lambda x: x["category"])


def search_items(q: str, db: Session, category: str = None, subcategory: str = None, limit: int = 50) -> list:
    query = db.query(QuotePriceItem)
    if category:
        query = query.filter(QuotePriceItem.category == category)
    if subcategory:
        query = query.filter(QuotePriceItem.subcategory == subcategory)
    if q:
        query = query.filter(
            QuotePriceItem.code.ilike(f"%{q}%") |
            QuotePriceItem.name.ilike(f"%{q}%")
        )
    return query.order_by(QuotePriceItem.category, QuotePriceItem.code).limit(limit).all()
