import os
import re
import shutil
import tempfile
import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel
import openpyxl
from sqlalchemy.orm import Session
from sqlalchemy import text

from ..auth import get_current_user
from ..models import User
from ..database import get_db

router = APIRouter(prefix="/api/hotel-quote", tags=["hotel-quote"])

# 실제 발송 견적서를 베이스 템플릿으로 사용 (색상·로고 올바른 버전)
_TEMPLATE = os.path.join(
    os.path.expanduser("~"),
    "OneDrive", "바탕 화면", "claudecode",
    "260428 한국조에티스 (이송희님)  - 실제 견적서 발송본.xlsx",
)

_SAVE_DIR = os.path.join(
    os.path.expanduser("~"),
    "OneDrive", "바탕 화면", "claudecode",
    "hotel_quote_saves",
)

# ── 룸별 고정 정보 ────────────────────────────────────
ROOMS = {
    "conf7": {
        "item":   "7층 컨퍼런스7",
        "venue":  "7F Conference 7",
        "price":  330_000,
        "remark": "* 빔&스크린 이용 시, 노트북 주최측 준비 필수\n* 최대 유선1, 무선2",
    },
    "conf16": {
        "item":   "16층 컨퍼런스16",
        "venue":  "16F Conference 16",
        "price":  550_000,
        "remark": "* 빔&스크린 이용 시, 노트북 주최측 준비 필수\n* 최대 유선2, 무선2",
    },
    "glass": {
        "item":   "7층 글라스룸2",
        "venue":  "7F Glass Room 2",
        "price":  110_000,
        "remark": "* 빔&스크린 대신 TV 연결 가능\n* 마이크 없음",
    },
}

# 참고파일 행 구조:
# Row 13: 대관(conference)  Row 14: 빔프로젝터  Row 15: 음향시설
# Row 16: 포토월(고정)       Row 17: 현수막      Row 18: SUB-TOTAL(A)
# Row 22: 라까사(고정)       Row 23: 연회반상    Row 24-25: 뷔페(고정)
# Row 26-36: 기타 F&B       Row 37: 주차(고정)  Row 38: SUB-TOTAL(B)
# Row 39: GRAND TOTAL
# Row 60: 담당자/서명        Row 62: 견적일


class HotelQuoteData(BaseModel):
    event_name: str = ""
    organizer: str = ""
    date_str: str = ""
    time_str: str = ""
    guaranteed_no: int = 0
    telephone: str = ""
    email: str = ""
    room_type: str = "conf7"
    venue_hours: int = 1
    banner_qty: int = 0
    banquet_set_qty: int = 0
    western_a_qty: int = 0
    western_b_qty: int = 0
    western_c_qty: int = 0
    soft_drink_qty: int = 0
    beer_soju_qty: int = 0
    unlimited_drink_qty: int = 0
    coffee_tea_qty: int = 0
    coffee_break_a_qty: int = 0
    coffee_break_b_qty: int = 0
    snack_box_qty: int = 0
    water_qty: int = 0
    approved_by: str = ""
    discount_pct: float = 0      # 할인율 (%)
    discount_amt: int = 0        # (legacy, 사용 안 함)
    discount_extra: int = 0      # % 할인 외 추가 할인 금액
    fb_custom: list = []         # 커스텀 F&B 항목 [{label, price, qty}]


def _safe(s: str) -> str:
    return re.sub(r'[\\/:*?"<>|]', '_', s)


def _build_workbook(data: HotelQuoteData):
    """워크북 생성 후 임시 파일 경로와 파일명 반환."""
    print(f"======= _build_workbook START =======")
    print(f"  coffee_break_a_qty = {data.coffee_break_a_qty!r}")
    print(f"  coffee_break_b_qty = {data.coffee_break_b_qty!r}")
    if not os.path.exists(_TEMPLATE):
        raise HTTPException(status_code=404, detail=f"템플릿 파일을 찾을 수 없습니다: {_TEMPLATE}")

    room = ROOMS.get(data.room_type, ROOMS["conf7"])
    wb = openpyxl.load_workbook(_TEMPLATE)
    ws = wb.active

    # ── 행 높이 유지 ──────────────────────────────────────────
    ws.row_dimensions[1].height = 61.5
    ws.row_dimensions[2].height = 48.0

    # ── 기본 정보 ──────────────────────────────────────────────
    ws["B6"]  = data.event_name
    ws["B7"]  = data.organizer
    ws["B8"]  = data.date_str
    ws["B9"]  = room["venue"]
    ws["B10"] = data.time_str
    ws["H6"]  = data.guaranteed_no
    ws["H7"]  = None
    ws["H8"]  = data.telephone
    ws["H9"]  = data.email

    # ── Section A: 연회장 ────────────────────────────────────
    hours      = max(data.venue_hours, 1)
    venue_unit = room["price"]
    venue_amt  = venue_unit * hours

    ws["B13"] = room["item"]
    ws["C13"] = venue_unit
    ws["D13"] = hours
    ws["E13"] = venue_amt
    ws["F13"] = venue_amt
    ws["G13"] = room["remark"]

    if data.room_type == "glass":
        ws["D15"] = None
        ws["F15"] = "-"

    # ── REMARK: 식사/커피 안내 템플릿 고정 텍스트 교체 ──────────
    _NEW_FB_REMARK = (
        "*식사 진행 안내\n"
        "- 식사 메뉴 : \n"
        "- 식사 장소 : \n"
        "- 식사 시간 : \n"
        "\n"
        "*커피 진행 안내\n"
        "- 커피 메뉴 : \n"
        "- 세팅 장소 : \n"
        "- 세팅 시간 : \n"
        "\n"
        "\n"
        "\n"
        "* 생수 : 최초 인원수만큼 무료제공되며 추가 요청 시 1병당 1,000원 비용 발생.\n"
        "\n"
        "* 호텔 건물 내 주차 차량은 무료 등록 가능합니다.\n"
        "※ 주차장이 매우 협소합니다. (약 20대 수용) 호텔 주차 만차 시 개별적으로 \n"
        "외부 유료 주차장 이용하셔야 합니다."
    )
    for _row in ws.iter_rows():
        for _cell in _row:
            if _cell.value and isinstance(_cell.value, str) and "*식사 진행 안내" in _cell.value:
                _cell.value = _NEW_FB_REMARK
                break

    # ── 현수막 (Row 17) ──────────────────────────────────────────
    banner_amt = 0
    if data.room_type != "glass" and data.banner_qty > 0:
        ws["D17"] = data.banner_qty
        banner_amt = 110_000 * data.banner_qty
        ws["F17"] = banner_amt

    raw_sub_a  = venue_amt + banner_amt
    pct_disc   = round(raw_sub_a * data.discount_pct / 100) if data.discount_pct > 0 else 0
    extra_disc = data.discount_extra if data.discount_extra > 0 else 0
    total_disc = min(pct_disc + extra_disc, raw_sub_a)
    sub_a      = raw_sub_a - total_disc
    ws["F18"]  = sub_a
    if total_disc > 0:
        parts = []
        if pct_disc > 0:
            parts.append(f"할인 {data.discount_pct:.0f}% (-{pct_disc:,}원)")
        if extra_disc > 0:
            parts.append(f"추가할인 {extra_disc:,}원")
        ws["G18"] = " + ".join(parts)

    # ── Section B: 식사/주차 ─────────────────────────────────
    # 병합 셀 진단: D열(col=4)에 걸친 병합 범위 출력
    for _mr in ws.merged_cells.ranges:
        if _mr.min_col <= 4 <= _mr.max_col and _mr.min_row <= 36 and _mr.max_row >= 23:
            print(f"[merge] {_mr} (min_row={_mr.min_row}, min_col={_mr.min_col})")

    # 모든 F&B 행: 병합 무시하고 마스터 셀(col=min_col)에 직접 클리어
    _fb_rows = (23, 26, 27, 28, 29, 30, 31, 32, 33, 34, 35, 36)

    def _master_col(row, col):
        """병합 셀이면 마스터(top-left) 컬럼 반환, 아니면 원래 컬럼."""
        for _mr in ws.merged_cells.ranges:
            if _mr.min_row <= row <= _mr.max_row and _mr.min_col <= col <= _mr.max_col:
                return _mr.min_col
        return col

    for _r in _fb_rows:
        for _c in (4, 5, 6):
            mc = _master_col(_r, _c)
            ws.cell(row=_r, column=mc).value = None

    print(f"[diag] D33 after clear={ws.cell(row=33, column=_master_col(33, 4)).value!r}")

    # 추후 결정 스타일 (템플릿 F26 기준: 파란색, 맑은 고딕 13pt, 우측 정렬)
    from openpyxl.styles import Font, Alignment
    _tbd_font = Font(name="맑은 고딕", size=13, color="0070C0")
    _tbd_align = Alignment(horizontal="right", vertical="center")

    sub_b = 0

    if data.fb_custom:
        # 커스텀 F&B: 프론트에서 전달한 [{label, price, qty}] 사용
        for i, ci in enumerate(data.fb_custom[:len(_fb_rows)]):
            row_num = _fb_rows[i]
            label   = str(ci.get("label", "")) if isinstance(ci, dict) else ""
            price   = int(ci.get("price", 0))  if isinstance(ci, dict) else 0
            qty     = int(ci.get("qty",   0))   if isinstance(ci, dict) else 0
            mc_d    = _master_col(row_num, 4)
            mc_f    = _master_col(row_num, 6)
            if label:
                ws.cell(row=row_num, column=2).value = label
            ws.cell(row=row_num, column=3).value = price or None
            if qty <= 0:
                c = ws.cell(row=row_num, column=mc_f)
                c.value = "추후 결정"
                c.font  = _tbd_font
                c.alignment = _tbd_align
            else:
                ws.cell(row=row_num, column=mc_d).value = qty
                amt = price * qty
                ws[f"E{row_num}"] = amt
                ws.cell(row=row_num, column=mc_f).value = amt
                sub_b += amt
        # 남은 행 초기화
        for i in range(len(data.fb_custom), len(_fb_rows)):
            row_num = _fb_rows[i]
            ws.cell(row=row_num, column=2).value = None
            ws.cell(row=row_num, column=3).value = None
    else:
        fb_items = [
            (23, 30_000,  data.banquet_set_qty),
            (26, 99_000,  data.western_a_qty),
            (27, 120_000, data.western_b_qty),
            (28, 140_000, data.western_c_qty),
            (29,  6_000,  data.soft_drink_qty),
            (30,  6_000,  data.beer_soju_qty),
            (31, 15_500,  data.unlimited_drink_qty),
            (32,  7_000,  data.coffee_tea_qty),
            (33, 16_000,  data.coffee_break_a_qty),
            (34, 23_000,  data.coffee_break_b_qty),
            (35, 100_000, data.snack_box_qty),
            (36,  1_000,  data.water_qty),
        ]
        for row_num, unit_price, val in fb_items:
            mc_d = _master_col(row_num, 4)
            mc_f = _master_col(row_num, 6)
            if val <= 0:
                c = ws.cell(row=row_num, column=mc_f)
                c.value = "추후 결정"
                c.font  = _tbd_font
                c.alignment = _tbd_align
                continue
            ws.cell(row=row_num, column=mc_d).value = val
            amt = unit_price * val
            ws[f"E{row_num}"] = amt
            ws.cell(row=row_num, column=mc_f).value = amt
            sub_b += amt

    # 현수막 금액 셀(F17) 폰트: 수량>0이면 검은색, 0이면 파란색(추후결정) 유지
    if banner_amt > 0:
        ws["F17"].font = Font(name="맑은 고딕", size=13, color="000000")

    ws["F38"] = sub_b
    ws["F39"] = sub_a + sub_b

    # ── 담당자 / 견적일 ──────────────────────────────────────
    # A60: "LACASA HOTEL GWANGMYEONG" (템플릿 고정 텍스트, 수정 안 함)
    # A61: 담당자명 (황혜인/강설희 등 선택값으로 덮어씀)
    if data.approved_by:
        ws["A61"] = f"{data.approved_by} / BQ  Manager"
    ws["B62"] = datetime.now().strftime("%Y-%m-%d")

    # ── 로고 크기 조정 (저장 전 openpyxl anchor 수정) ──────────
    # editAs='twoCell'로 변경 + to.row=2 → Excel이 앵커 범위로 크기 결정
    # row0(61.5pt=781050 EMU) + row1(48pt=609600 EMU) + 157350 = 1548000 EMU = 4.3cm
    for img in ws._images:
        if img.anchor._from.row == 0:  # 로고: 첫 번째 행에서 시작
            img.anchor.editAs = 'twoCell'
            img.anchor.to.row = 2
            img.anchor.to.rowOff = 157350
            print(f"[logo] anchor → twoCell, to.row=2, rowOff=157350 (4.3cm)")
            break
    # 템플릿 이미지(로고, 직인마크 등)는 모두 그대로 유지

    filename = f"{data.date_str or 'quote'}_{_safe(data.event_name or '견적')}_{_safe(room['item'])}.xlsx"

    tmp = tempfile.NamedTemporaryFile(suffix=".xlsx", delete=False)
    tmp.close()
    wb.save(tmp.name)

    # ── 저장 후 D33 검증 ──────────────────────────────────────
    _vwb = openpyxl.load_workbook(tmp.name)
    _vd33 = _vwb.active.cell(row=33, column=4).value
    _vwb.close()
    print(f"[VERIFY] D33 in saved file = {_vd33!r}  (coffee_break_a_qty sent = {data.coffee_break_a_qty!r})")

    return tmp.name, filename




@router.post("/generate")
async def generate_hotel_quote(
    data: HotelQuoteData,
    current_user: User = Depends(get_current_user),
):
    print(f"### /generate HIT ### cb_a={data.coffee_break_a_qty} banquet={data.banquet_set_qty}", flush=True)
    tmp_path, filename = _build_workbook(data)
    return FileResponse(
        path=tmp_path,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        filename=filename,
    )


import json as _json


class _FbItem(BaseModel):
    label: str
    price: int = 0
    note: str = "수량 입력"

class _FbItemsBody(BaseModel):
    items: list  # list of {label, price, note}

class _SaveStatusBody(BaseModel):
    status: str  # 'quote' | 'contract' | 'cancelled'


class _ExportBody(BaseModel):
    ids: list  # list of int save IDs


def _save_to_dict(r) -> dict:
    return {
        "id":              r.id,
        "event_name":      r.event_name,
        "organizer":       r.organizer,
        "date_str":        r.date_str,
        "room_type":       r.room_type,
        "filename":        r.filename,
        "created_at":      r.created_at,
        "creator":         r.creator or "",
        "approved_by":     r.approved_by or "",
        "form_data":       r.form_data or None,
        "contract_status": r.contract_status or "quote",
    }


@router.get("/fb-items")
def get_fb_items(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    rows = db.execute(text(
        "SELECT label, price, note FROM hotel_fb_items ORDER BY sort_order ASC, id ASC"
    )).fetchall()
    if not rows:
        return []
    return [{"label": r.label, "price": r.price, "note": r.note or "수량 입력"} for r in rows]


@router.put("/fb-items")
def save_fb_items(
    body: _FbItemsBody,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if not body.items:
        raise HTTPException(status_code=400, detail="항목을 1개 이상 입력해주세요.")
    db.execute(text("DELETE FROM hotel_fb_items"))
    for i, item in enumerate(body.items):
        label = str(item.get("label", "")).strip() if isinstance(item, dict) else str(item)
        price = int(item.get("price", 0)) if isinstance(item, dict) else 0
        note  = str(item.get("note", "수량 입력")) if isinstance(item, dict) else "수량 입력"
        if not label:
            continue
        db.execute(text(
            "INSERT INTO hotel_fb_items (sort_order, label, price, note) VALUES (:s, :l, :p, :n)"
        ), {"s": i, "l": label, "p": price, "n": note})
    db.commit()
    return {"message": "저장되었습니다."}


@router.post("/save")
async def save_hotel_quote(
    data: HotelQuoteData,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    tmp_path, filename = _build_workbook(data)

    os.makedirs(_SAVE_DIR, exist_ok=True)
    unique_name = f"{uuid.uuid4().hex}_{filename}"
    dest_path = os.path.join(_SAVE_DIR, unique_name)
    shutil.move(tmp_path, dest_path)

    form_data_json = _json.dumps(data.dict(), ensure_ascii=False)

    db.execute(text(
        "INSERT INTO hotel_quote_saves "
        "(event_name, organizer, date_str, room_type, filename, file_path, created_by, form_data, contract_status, approved_by) "
        "VALUES (:event_name, :organizer, :date_str, :room_type, :filename, :file_path, :created_by, :form_data, 'quote', :approved_by)"
    ), {
        "event_name":  data.event_name  or "",
        "organizer":   data.organizer   or "",
        "date_str":    data.date_str    or "",
        "room_type":   data.room_type   or "conf7",
        "filename":    filename,
        "file_path":   dest_path,
        "created_by":  current_user.id,
        "form_data":   form_data_json,
        "approved_by": data.approved_by or "",
    })
    db.commit()
    row_id = db.execute(text("SELECT last_insert_rowid()")).scalar()
    return {"id": row_id, "filename": filename, "message": "저장되었습니다."}


@router.get("/saves")
def list_hotel_quote_saves(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    rows = db.execute(text(
        "SELECT h.id, h.event_name, h.organizer, h.date_str, h.room_type, "
        "h.filename, h.created_at, h.form_data, h.contract_status, h.approved_by, "
        "u.display_name AS creator "
        "FROM hotel_quote_saves h LEFT JOIN users u ON h.created_by = u.id "
        "ORDER BY h.created_at DESC"
    )).fetchall()
    return [_save_to_dict(r) for r in rows]


@router.post("/export-excel")
async def export_quotes_excel(
    body: _ExportBody,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """선택된 견적서들의 고객 정보를 엑셀로 내보내기"""
    if not body.ids:
        raise HTTPException(status_code=400, detail="내보낼 항목을 선택해주세요.")

    # 안전한 IN 절 생성 (int 변환으로 injection 방지)
    safe_ids = ",".join(str(int(i)) for i in body.ids)
    rows = db.execute(text(
        f"SELECT id, event_name, organizer, date_str, room_type, "
        f"form_data, approved_by, contract_status "
        f"FROM hotel_quote_saves WHERE id IN ({safe_ids}) "
        f"ORDER BY date_str DESC, id DESC"
    )).fetchall()

    _STATUS_KO = {"quote": "견적중", "contract": "계약완료", "cancelled": "계약해지"}
    _ROOM_KO   = {k: v["item"] for k, v in ROOMS.items()}

    from openpyxl.styles import Font, PatternFill, Alignment
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "세미나 견적 고객 목록"

    headers = ["행사명", "주최사/담당자", "핸드폰번호", "이메일주소", "행사일자", "장소", "담당자", "계약상태"]
    col_widths = [30, 22, 16, 30, 14, 20, 12, 10]
    header_fill = PatternFill(start_color="2563EB", end_color="2563EB", fill_type="solid")
    header_font = Font(color="FFFFFF", bold=True, name="맑은 고딕", size=11)

    for ci, (h, w) in enumerate(zip(headers, col_widths), start=1):
        cell = ws.cell(row=1, column=ci, value=h)
        cell.font      = header_font
        cell.fill      = header_fill
        cell.alignment = Alignment(horizontal="center", vertical="center")
        ws.column_dimensions[ws.cell(row=1, column=ci).column_letter].width = w

    ws.row_dimensions[1].height = 22

    for ri, row in enumerate(rows, start=2):
        fd = {}
        if row.form_data:
            try:
                fd = _json.loads(row.form_data)
            except Exception:
                pass
        telephone = fd.get("telephone", "")
        email     = fd.get("email", "")
        ws.append([
            row.event_name,
            row.organizer,
            telephone,
            email,
            row.date_str,
            _ROOM_KO.get(row.room_type, row.room_type),
            row.approved_by or "",
            _STATUS_KO.get(row.contract_status, row.contract_status or "견적중"),
        ])
        # 짝수 행 연한 배경
        if ri % 2 == 0:
            for ci in range(1, len(headers) + 1):
                ws.cell(row=ri, column=ci).fill = PatternFill(
                    start_color="EFF6FF", end_color="EFF6FF", fill_type="solid"
                )

    today = datetime.now().strftime("%Y%m%d")
    tmp = tempfile.NamedTemporaryFile(suffix=".xlsx", delete=False)
    tmp.close()
    wb.save(tmp.name)

    return FileResponse(
        path=tmp.name,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        filename=f"세미나견적_고객목록_{today}.xlsx",
    )


@router.patch("/saves/{save_id}/status")
def update_save_status(
    save_id: int,
    body: _SaveStatusBody,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    allowed = {"quote", "contract", "cancelled"}
    if body.status not in allowed:
        raise HTTPException(status_code=400, detail="올바르지 않은 상태값입니다.")
    row = db.execute(text("SELECT id FROM hotel_quote_saves WHERE id = :id"), {"id": save_id}).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="저장된 견적서를 찾을 수 없습니다.")
    db.execute(text(
        "UPDATE hotel_quote_saves SET contract_status = :status WHERE id = :id"
    ), {"status": body.status, "id": save_id})
    db.commit()
    return {"message": "상태가 업데이트되었습니다.", "status": body.status}


@router.put("/saves/{save_id}")
async def update_hotel_quote_save(
    save_id: int,
    data: HotelQuoteData,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """저장된 견적서 수정 (파일 재생성 + DB 업데이트)"""
    row = db.execute(text(
        "SELECT file_path, created_by FROM hotel_quote_saves WHERE id = :id"
    ), {"id": save_id}).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="저장된 견적서를 찾을 수 없습니다.")
    if current_user.role != "super_admin" and row.created_by != current_user.id:
        raise HTTPException(status_code=403, detail="권한이 없습니다.")

    # 기존 파일 삭제
    if os.path.exists(row.file_path):
        os.remove(row.file_path)

    tmp_path, filename = _build_workbook(data)
    os.makedirs(_SAVE_DIR, exist_ok=True)
    unique_name = f"{uuid.uuid4().hex}_{filename}"
    dest_path = os.path.join(_SAVE_DIR, unique_name)
    shutil.move(tmp_path, dest_path)

    form_data_json = _json.dumps(data.dict(), ensure_ascii=False)

    db.execute(text(
        "UPDATE hotel_quote_saves SET "
        "event_name=:event_name, organizer=:organizer, date_str=:date_str, room_type=:room_type, "
        "filename=:filename, file_path=:file_path, form_data=:form_data, approved_by=:approved_by "
        "WHERE id=:id"
    ), {
        "event_name":  data.event_name  or "",
        "organizer":   data.organizer   or "",
        "date_str":    data.date_str    or "",
        "room_type":   data.room_type   or "conf7",
        "filename":    filename,
        "file_path":   dest_path,
        "form_data":   form_data_json,
        "approved_by": data.approved_by or "",
        "id":          save_id,
    })
    db.commit()
    return {"id": save_id, "filename": filename, "message": "수정되었습니다."}


@router.get("/saves/{save_id}/download")
def download_hotel_quote_save(
    save_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    row = db.execute(text(
        "SELECT filename, file_path FROM hotel_quote_saves WHERE id = :id"
    ), {"id": save_id}).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="저장된 견적서를 찾을 수 없습니다.")
    if not os.path.exists(row.file_path):
        raise HTTPException(status_code=404, detail="파일을 찾을 수 없습니다.")
    return FileResponse(
        path=row.file_path,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        filename=row.filename,
    )


@router.delete("/saves/{save_id}")
def delete_hotel_quote_save(
    save_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    row = db.execute(text(
        "SELECT file_path, created_by FROM hotel_quote_saves WHERE id = :id"
    ), {"id": save_id}).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="저장된 견적서를 찾을 수 없습니다.")

    if current_user.role != "super_admin" and row.created_by != current_user.id:
        raise HTTPException(status_code=403, detail="권한이 없습니다.")

    if os.path.exists(row.file_path):
        os.remove(row.file_path)
    db.execute(text("DELETE FROM hotel_quote_saves WHERE id = :id"), {"id": save_id})
    db.commit()
    return {"message": "삭제되었습니다."}
