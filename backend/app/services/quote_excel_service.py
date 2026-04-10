"""
견적서 Excel 생성 서비스 (템플릿 없이 from-scratch 생성).

레이아웃 (reference: NanoH2O 파일 기준):
  Row 1     : "Estimate" 타이틀 (B1:Y1 병합)
  Row 2     : 작성일
  Row 3     : 업체명
  Row 4     : 현장명
  Row 5     : 안내 문구
  Row 6     : 공백
  Row 7     : 견적금액합계 표시
  Row 8     : 공백
  Row 9     : 컬럼 헤더
  Row 10+   : 데이터 행 (n개)
  sep_row   : 구분선 (B:Y 병합)
  sum_row+0 : 견 적 금 액
  sum_row+1 : 부 가 세 액
  sum_row+2 : 합 계
  blank_row : 공백
  terms_row : 특이사항 (rows +0~+6)
  foot_row  : 회사 안내/계좌/URL

컬럼 (row 9 기준):
  B(2)=Section, C(3)=공간명, D(4)=Image, E(5)=Code,
  F:G(6:7)=Name(병합), H:I(8:9)=Spec(병합), J(10)=Unit, K(11)=Q'ty,
  L(12)=Url, M(13)=원가, N(14)=원가금액, O(15)=시중율(8%),
  P(16)=시중금액, Q(17)=납품원가, R(18)=납품금액,
  S(19)=마크업률, T(20)=25년 단가표, U(21)=Price, V(22)=Amount,
  W(23)=네고단가(헤더없음), X(24)=네고금액(헤더없음), Y(25)=Remark
"""
import io
import math
import os
import tempfile
from datetime import date

from openpyxl.utils import get_column_letter
from ..config import settings

# ── 컬럼 인덱스 ──────────────────────────────────────────────────
C_SECTION   = 2   # B  Section
C_SPACE     = 3   # C  공간명
C_IMAGE     = 4   # D  Image
C_CODE      = 5   # E  Code
C_NAME      = 6   # F  Name (F:G 병합)
C_SPEC      = 8   # H  Spec (H:I 병합)
C_UNIT      = 10  # J  Unit
C_QTY       = 11  # K  Q'ty
C_URL       = 12  # L  Url
C_COST      = 13  # M  원가
C_COST_AMT  = 14  # N  원가금액
C_INST_RATE = 15  # O  시중율(8%)
C_INST_AMT  = 16  # P  시중금액
C_EFF_UNIT  = 17  # Q  납품원가
C_EFF_AMT   = 18  # R  납품금액
C_PROFIT    = 19  # S  마크업률
C_PRIOR     = 20  # T  25년 단가표
C_PRICE     = 21  # U  Price
C_AMOUNT    = 22  # V  Amount
C_NEGO_UNIT = 23  # W  네고단가 (헤더 없음)
C_NEGO_AMT  = 24  # X  네고금액 (헤더 없음)
C_REMARK    = 25  # Y  Remark

DATA_START_ROW = 10


# ── 숫자 계산 ─────────────────────────────────────────────────────
def _int_price(v) -> int:
    try:
        return max(0, int(round(float(v))))
    except (TypeError, ValueError):
        return 0


def _roundup(value: float, decimals: int) -> int:
    """Excel ROUNDUP(value, decimals) 구현. decimals=-3 → 천 원 단위 올림."""
    factor = 10 ** (-decimals)
    return int(math.ceil(value / factor) * factor)


def _calc_prices(cost_price: int, qty: int, install_rate: int, profit_rate: int) -> dict:
    prof_f = profit_rate / 100.0

    # install_rate > 100 이면 프론트에서 금액(원)으로 잘못 전달된 경우
    # → 금액을 그대로 사용. 100 이하면 %(퍼센트)로 해석.
    if install_rate > 100:
        inst_unit = install_rate                   # 이미 원 단위 금액
    else:
        inst_unit = int(cost_price * install_rate / 100.0)   # % → 원
    cost_amt  = cost_price * qty                  # N  원가금액
    inst_amt  = inst_unit * qty                   # P  시중금액
    eff_unit  = cost_price + inst_unit            # Q  납품원가(단가)
    eff_amt   = eff_unit * qty                    # R  납품금액

    if 0 < prof_f < 1:
        price = _roundup(eff_unit / (1 - prof_f), -3)   # U  Price
    else:
        price = eff_unit

    amount    = price * qty                       # V  Amount
    nego_unit = _roundup(price * 0.938, -3)       # W  네고단가
    nego_amt  = nego_unit * qty                   # X  네고금액
    profit    = (price - eff_unit) / price if price > 0 else 0.0  # S  마크업률

    return dict(
        cost_amt=cost_amt,
        inst_unit=inst_unit, inst_amt=inst_amt,
        eff_unit=eff_unit,   eff_amt=eff_amt,
        profit=profit,
        price=price,         amount=amount,
        nego_unit=nego_unit, nego_amt=nego_amt,
    )


# ── 스타일 헬퍼 ──────────────────────────────────────────────────
def _font(bold=False, size=11, name="맑은 고딕", italic=False, color=None):
    from openpyxl.styles import Font
    kw = dict(name=name, bold=bold, size=size, italic=italic)
    if color:
        kw["color"] = color
    return Font(**kw)


def _fill(rgb: str):
    from openpyxl.styles import PatternFill
    return PatternFill("solid", fgColor=rgb)


def _side(style="thin"):
    from openpyxl.styles import Side
    return Side(style=style)


def _border(left="thin", right="thin", top="thin", bottom="thin"):
    from openpyxl.styles import Border
    return Border(
        left=_side(left) if left else _side(None),
        right=_side(right) if right else _side(None),
        top=_side(top) if top else _side(None),
        bottom=_side(bottom) if bottom else _side(None),
    )


def _align(h="center", v="center", wrap=False):
    from openpyxl.styles import Alignment
    return Alignment(horizontal=h, vertical=v, wrap_text=wrap)


def _write(ws, row, col, value, font=None, fill=None, border=None, align=None,
           number_format=None):
    """단순 셀 쓰기 (병합 없음)."""
    cell = ws.cell(row=row, column=col, value=value)
    if font:   cell.font   = font
    if fill:   cell.fill   = fill
    if border: cell.border = border
    if align:  cell.alignment = align
    if number_format: cell.number_format = number_format
    return cell


def _merge_write(ws, row, col, end_col, value, font=None, fill=None,
                 border=None, align=None, number_format=None):
    """셀을 col~end_col로 병합 후 값 쓰기."""
    _write(ws, row, col, value, font=font, fill=fill,
           border=border, align=align, number_format=number_format)
    if end_col > col:
        ws.merge_cells(
            start_row=row, start_column=col,
            end_row=row,   end_column=end_col,
        )


def _fix_merged_borders(ws):
    """병합 셀 테두리 복원.

    openpyxl에서 merge_cells() 후 non-top-left 셀은 MergedCell 프록시가 되어
    스타일을 저장하지 않는다. Excel은 병합 범위의 '외곽 엣지 셀'에서 테두리를
    읽기 때문에, 해당 위치에 실제 Cell 객체(얇은 테두리 포함)를 직접 삽입한다.
    """
    from openpyxl.cell.cell import Cell as _Cell, MergedCell as _MC
    from openpyxl.styles import Border as _Bdr, Side as _Side
    _thin = _Side(style='thin')

    for m in ws.merged_cells.ranges:
        r1, c1, r2, c2 = m.min_row, m.min_col, m.max_row, m.max_col
        for r in range(r1, r2 + 1):
            for c in range(c1, c2 + 1):
                if r == r1 and c == c1:
                    continue
                on_top    = (r == r1)
                on_bottom = (r == r2)
                on_left   = (c == c1)
                on_right  = (c == c2)
                if not (on_top or on_bottom or on_left or on_right):
                    continue
                if not isinstance(ws._cells.get((r, c)), _MC):
                    continue
                new_cell = _Cell(ws, row=r, column=c)
                new_cell.border = _Bdr(
                    left=  _thin if on_left   else _Side(),
                    right= _thin if on_right  else _Side(),
                    top=   _thin if on_top    else _Side(),
                    bottom=_thin if on_bottom else _Side(),
                )
                ws._cells[(r, c)] = new_cell


def _apply_thin_border_range(ws, r1, c1, r2, c2):
    """사각형 범위에 얇은 테두리 적용."""
    from openpyxl.cell.cell import MergedCell
    from openpyxl.styles import Border as B, Side as S
    t = S(style="thin")
    br = B(left=t, right=t, top=t, bottom=t)
    for r in range(r1, r2 + 1):
        for c in range(c1, c2 + 1):
            cell = ws.cell(row=r, column=c)
            if not isinstance(cell, MergedCell):
                cell.border = br


def _apply_outer_border(ws, r1, c1, r2, c2, style="medium"):
    """외곽에 지정 굵기 테두리 추가."""
    from openpyxl.cell.cell import MergedCell
    from openpyxl.styles import Border as B, Side as S
    thick = S(style=style)
    thin  = S(style="thin")

    def _cell_border(r, c):
        cell = ws.cell(row=r, column=c)
        if isinstance(cell, MergedCell):
            return
        l  = thick if c == c1 else thin
        ri = thick if c == c2 else thin
        t  = thick if r == r1 else thin
        bo = thick if r == r2 else thin
        cell.border = B(left=l, right=ri, top=t, bottom=bo)

    for r in range(r1, r2 + 1):
        for c in range(c1, c2 + 1):
            _cell_border(r, c)


# ── 메인 생성 함수 ────────────────────────────────────────────────

def generate_quote_xlsx(
    items: list[dict],
    project_title: str,
    client_name: str  = "",
    manager_name: str = "",
    date_str: str     = "",
    db=None,
    terms: dict | None = None,
) -> bytes:
    import openpyxl

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "견적서"

    n = len(items)
    data_end = DATA_START_ROW + n - 1

    sep_row   = data_end + 1
    sum_row   = data_end + 2
    vat_row   = data_end + 3
    total_row = data_end + 4
    blank_row = data_end + 5
    terms_b   = data_end + 6
    terms_e   = terms_b + 6
    tag_row   = terms_e + 1
    acct_row  = tag_row + 1
    url_row   = acct_row + 1

    # ── 컬럼 너비 ─────────────────────────────────────────────────
    col_widths = {
        1:  2.44,  # A (margin)
        2:  6.66,  # B Section
        3:  9.0,   # C 공간명
        4:  18.44, # D Image
        5:  13.0,  # E Code
        6:  6.66,  # F Name(L)
        7:  13.0,  # G Name(R)
        8:  12.44, # H Spec(L)
        9:  5.55,  # I Spec(R)
        10: 4.89,  # J Unit
        11: 6.22,  # K Q'ty
        12: 5.78,  # L Url
        13: 10.78, # M 원가
        14: 13.89, # N 원가금액
        15: 13.55, # O 시중율
        16: 10.78, # P 시중금액
        17: 13.0,  # Q 납품원가
        18: 13.89, # R 납품금액
        19: 8.55,  # S 마크업률
        20: 11.44, # T 25년단가표
        21: 11.44, # U Price
        22: 13.22, # V Amount
        23: 13.22, # W 네고단가
        24: 13.0,  # X 네고금액
        25: 41.11, # Y Remark
        26: 2.44,  # Z (margin)
    }
    for col_idx, width in col_widths.items():
        ws.column_dimensions[get_column_letter(col_idx)].width = width

    # ── 행 높이 ───────────────────────────────────────────────────
    ws.row_dimensions[1].height = 50.1
    for r in [2, 3, 5, 9]:
        ws.row_dimensions[r].height = 24.95
    ws.row_dimensions[4].height = 24.0
    ws.row_dimensions[6].height = 9.95
    ws.row_dimensions[7].height = 30.0
    ws.row_dimensions[8].height = 9.95
    for r in range(DATA_START_ROW, data_end + 1):
        ws.row_dimensions[r].height = 87.0
    ws.row_dimensions[sep_row].height   = 9.95
    ws.row_dimensions[sum_row].height   = 30.0
    ws.row_dimensions[vat_row].height   = 30.0
    ws.row_dimensions[total_row].height = 30.0
    ws.row_dimensions[blank_row].height = 9.95
    for r in range(terms_b, terms_e + 1):
        ws.row_dimensions[r].height = 24.95
    ws.row_dimensions[tag_row].height  = 29.25
    ws.row_dimensions[acct_row].height = 24.95
    ws.row_dimensions[url_row].height  = 24.95

    # ── 공통 폰트/스타일 ─────────────────────────────────────────
    F_NORMAL = _font(size=11)
    F_BOLD   = _font(bold=True, size=11)
    F_TITLE  = _font(bold=True, size=36)
    F_HEADER = _font(bold=True, size=11)
    F_DATA   = _font(size=11)

    A_CENTER = _align("center", "center")
    A_LEFT   = _align("left",   "center")
    A_RIGHT  = _align("right",  "center")

    FMT_NUM  = "#,##0"
    FMT_PCT  = "0.0%"

    FILL_BLUE  = _fill("DCE6F1")
    FILL_SUM   = _fill("4F81BD")
    FILL_VAT   = _fill("DCE6F1")
    FILL_TOTAL = _fill("17375E")

    # ── Row 1: 타이틀 ─────────────────────────────────────────────
    _merge_write(ws, 1, 2, 25, "Estimate",
                 font=F_TITLE, align=A_CENTER)

    # ── Row 2: 작성일 (C열 빈칸, D:G=날짜, H:I 빈칸 — 3/4행과 동일 구조) ──
    _write(ws, 2, 2, " 작성일 :", font=F_BOLD, align=A_LEFT, border=_border())
    ws.cell(row=2, column=3).border = _border()          # C2 빈칸
    _merge_write(ws, 2, 4, 7,
                 date_str or date.today().strftime('%Y-%m-%d'),
                 font=F_NORMAL, align=A_LEFT, border=_border())
    _merge_write(ws, 2, 8, 9, "", border=_border())      # H:I 빈칸

    # ── Row 3: 업체명 ─────────────────────────────────────────────
    _write(ws, 3, 2, " 업체명 :", font=F_BOLD, align=A_LEFT, border=_border())
    ws.cell(row=3, column=3).border = _border()
    _merge_write(ws, 3, 4, 7, client_name, font=F_NORMAL, align=A_LEFT, border=_border())
    _merge_write(ws, 3, 8, 9, "견적", font=F_BOLD, align=A_CENTER, border=_border())

    # ── Row 4: 현장명 ─────────────────────────────────────────────
    _write(ws, 4, 2, " 현장명 :", font=F_BOLD, align=A_LEFT, border=_border())
    ws.cell(row=4, column=3).border = _border()
    _merge_write(ws, 4, 4, 7, manager_name, font=F_NORMAL, align=A_LEFT, border=_border())
    _merge_write(ws, 4, 8, 9, "용", font=F_BOLD, align=A_CENTER, border=_border())

    # ── Row 5: 안내 ──────────────────────────────────────────────
    _merge_write(ws, 5, 2, 25,
                 " * 아래와 같이 견적드립니다.",
                 font=F_BOLD, align=A_LEFT, border=_border())

    # ── Row 6: 공백 ──────────────────────────────────────────────

    # ── Row 7: 견적금액합계 ───────────────────────────────────────
    V_col = get_column_letter(C_AMOUNT)   # "V"
    _merge_write(ws, 7, 2, 3, "견 적 금 액 합 계",
                 font=_font(bold=True, size=12), align=A_CENTER, border=_border())
    _merge_write(ws, 7, 4, 7,
                 f"={V_col}{total_row}",
                 font=_font(bold=True, size=14), align=A_CENTER,
                 number_format=FMT_NUM, border=_border())
    _merge_write(ws, 7, 8, 9, "VAT 포함",
                 font=F_BOLD, align=A_CENTER, border=_border())

    # ── Row 8: 공백 ──────────────────────────────────────────────

    # ── Row 9: 컬럼 헤더 (레퍼런스 양식 기준) ────────────────────
    headers = [
        (C_SECTION,   C_SECTION,   "Section"),
        (C_SPACE,     C_SPACE,     ""),              # 공간명 — 헤더 없음
        (C_IMAGE,     C_IMAGE,     "Image"),
        (C_CODE,      C_CODE,      "Code"),
        (C_NAME,      C_NAME + 1,  "Name"),          # F:G
        (C_SPEC,      C_SPEC + 1,  "Spec"),          # H:I
        (C_UNIT,      C_UNIT,      "Unit"),
        (C_QTY,       C_QTY,       "Q'ty"),
        (C_URL,       C_URL,       "Url"),
        (C_COST,      C_COST,      "원가"),
        (C_COST_AMT,  C_COST_AMT,  "원가금액"),
        (C_INST_RATE, C_INST_RATE, "시중율(8%)"),
        (C_INST_AMT,  C_INST_AMT,  "시중금액"),
        (C_EFF_UNIT,  C_EFF_UNIT,  "납품원가"),
        (C_EFF_AMT,   C_EFF_AMT,   "납품금액"),
        (C_PROFIT,    C_PROFIT,    "마크업률"),
        (C_PRIOR,     C_PRIOR,     "25년 단가표"),
        (C_PRICE,     C_PRICE,     "Price"),
        (C_AMOUNT,    C_AMOUNT,    "Amount"),
        (C_NEGO_UNIT, C_NEGO_UNIT, ""),              # 네고단가 — 헤더 없음
        (C_NEGO_AMT,  C_NEGO_AMT,  ""),              # 네고금액 — 헤더 없음
        (C_REMARK,    C_REMARK,    "Remark"),
    ]
    for start_c, end_c, label in headers:
        _merge_write(ws, 9, start_c, end_c, label,
                     font=F_HEADER, fill=FILL_BLUE,
                     align=_align("center", "center", wrap=True))

    # ── 데이터 행 ─────────────────────────────────────────────────
    img_placeholders: list[tuple[int, str]] = []

    for i, item in enumerate(items):
        row  = DATA_START_ROW + i
        cost = _int_price(item.get("cost_price", 0))
        qty  = max(1, int(item.get("qty", 1)))
        inst = int(item.get("install_rate", 8))
        prof = int(item.get("profit_rate", 30))
        calc = _calc_prices(cost, qty, inst, prof)

        def _dw(col, val, fmt=None, al=None):
            _write(ws, row, col, val,
                   font=F_DATA,
                   border=_border(),
                   align=al or A_CENTER,
                   number_format=fmt)

        _dw(C_SECTION, item.get("section", ""))
        _dw(C_SPACE,   item.get("space",   ""))
        # C_IMAGE (D열): 이미지 — 뒤에서 삽입 / 테두리만 설정
        ws.cell(row=row, column=C_IMAGE).border = _border()
        _dw(C_CODE, item.get("code", ""), al=A_LEFT)

        # Name F:G 병합
        _merge_write(ws, row, C_NAME, C_NAME + 1,
                     item.get("name", ""),
                     font=F_DATA, border=_border(),
                     align=_align("left", "center", wrap=True))

        # Spec H:I 병합 — 비어있으면 Product DB에서 size_full/size_label 폴백
        spec = item.get("spec", "") or ""
        if not spec and db:
            from ..models import QuotePriceItem as _QPI
            _qpi = db.query(_QPI).filter(_QPI.code == item.get("code", "")).first()
            if _qpi:
                spec = _qpi.spec or ""
        _merge_write(ws, row, C_SPEC, C_SPEC + 1,
                     spec,
                     font=F_DATA, border=_border(),
                     align=_align("left", "center", wrap=True))

        _dw(C_UNIT,      item.get("unit", "EA"))
        _dw(C_QTY,       qty,                    fmt=FMT_NUM)
        _dw(C_URL,       item.get("url", "") or "")
        _dw(C_COST,      cost,                   fmt=FMT_NUM)
        _dw(C_COST_AMT,  calc["cost_amt"],       fmt=FMT_NUM)
        _dw(C_INST_RATE, calc["inst_unit"],      fmt=FMT_NUM)
        _dw(C_INST_AMT,  calc["inst_amt"],       fmt=FMT_NUM)
        _dw(C_EFF_UNIT,  calc["eff_unit"],       fmt=FMT_NUM)
        _dw(C_EFF_AMT,   calc["eff_amt"],        fmt=FMT_NUM)
        _dw(C_PROFIT,    calc["profit"],         fmt=FMT_PCT)
        _dw(C_PRIOR,     item.get("prior_price") or "", fmt=FMT_NUM)
        _dw(C_PRICE,     calc["price"],          fmt=FMT_NUM)
        _dw(C_AMOUNT,    calc["amount"],         fmt=FMT_NUM)
        _dw(C_NEGO_UNIT, calc["nego_unit"],      fmt=FMT_NUM)
        _dw(C_NEGO_AMT,  calc["nego_amt"],       fmt=FMT_NUM)
        _dw(C_REMARK,    item.get("remark", ""), al=A_LEFT)

        code = item.get("code", "").strip()
        if code:
            img_placeholders.append((row, code))

    # ── 구분선 ───────────────────────────────────────────────────
    _merge_write(ws, sep_row, 2, 25, "",
                 fill=_fill("BFBFBF"))
    ws.row_dimensions[sep_row].height = 4.0

    # ── 요약 행 ───────────────────────────────────────────────────
    V_col = get_column_letter(C_AMOUNT)    # "V"
    X_col = get_column_letter(C_NEGO_AMT)  # "X"

    def _sum_row(row, label, v_formula, x_formula=None,
                 label_fill=None, val_fill=None, bold=True, font_color=None):
        f  = _font(bold=bold, size=11, color=font_color) if font_color else _font(bold=bold, size=11)
        lf = label_fill or FILL_SUM
        vf = val_fill   or FILL_SUM

        # B:K 레이블
        _merge_write(ws, row, 2, 11, label,
                     font=f, fill=lf, border=_border(), align=A_CENTER)
        # L~T 빈칸 영역
        _merge_write(ws, row, 12, 20, "",
                     fill=lf, border=_border())
        # U Price 빈칸
        ws.cell(row=row, column=C_PRICE).fill   = lf
        ws.cell(row=row, column=C_PRICE).border = _border()
        # V Amount 합계
        c = ws.cell(row=row, column=C_AMOUNT)
        c.value         = v_formula
        c.font          = f
        c.fill          = vf
        c.border        = _border()
        c.alignment     = A_RIGHT
        c.number_format = FMT_NUM
        # W 네고단가 빈칸
        ws.cell(row=row, column=C_NEGO_UNIT).fill   = lf
        ws.cell(row=row, column=C_NEGO_UNIT).border = _border()
        # X 네고금액
        cx = ws.cell(row=row, column=C_NEGO_AMT)
        if x_formula:
            cx.value         = x_formula
            cx.font          = f
            cx.number_format = FMT_NUM
            cx.alignment     = A_RIGHT
        cx.fill   = vf
        cx.border = _border()
        # Y Remark 빈칸
        ws.cell(row=row, column=C_REMARK).fill   = lf
        ws.cell(row=row, column=C_REMARK).border = _border()

    data_r1 = DATA_START_ROW
    data_r2 = data_end

    _sum_row(sum_row,
             "견  적  금  액",
             f"=SUM({V_col}{data_r1}:{V_col}{data_r2})",
             f"=SUM({X_col}{data_r1}:{X_col}{data_r2})",
             label_fill=FILL_BLUE, val_fill=FILL_BLUE)

    _sum_row(vat_row,
             "부  가  세  액",
             f"={V_col}{sum_row}*0.1",
             f"={X_col}{sum_row}*0.1",
             label_fill=FILL_VAT, val_fill=FILL_VAT)

    _sum_row(total_row,
             "합         계",
             f"=SUM({V_col}{sum_row}:{V_col}{vat_row})",
             f"=SUM({X_col}{sum_row}:{X_col}{vat_row})",
             label_fill=FILL_TOTAL, val_fill=FILL_TOTAL,
             font_color="FFFFFF")

    # 합계행 하단 medium border
    for c in range(2, 26):
        from openpyxl.cell.cell import MergedCell
        cell = ws.cell(row=total_row, column=c)
        if not isinstance(cell, MergedCell):
            old = cell.border
            from openpyxl.styles import Border, Side
            cell.border = Border(
                left=old.left, right=old.right, top=old.top,
                bottom=Side(style="medium"),
            )

    # Row 7 합계 공식 연결
    ws.cell(row=7, column=4).value = f"={V_col}{total_row}"

    # ── 특이사항 ─────────────────────────────────────────────────
    t = terms or {}
    terms_lines = [
        f"1. 견적 유효기간 : {t.get('validity_days', 30)}일",
        f"2. 납품설치비 : {t.get('delivery_install', '포함')}",
        f"3. 대금 지급 조건 : {t.get('payment', '현금')}",
        f"4. 납기 : {t.get('delivery_period', '별도 협의')}",
        f"5. 계약금 : {t.get('deposit', '30%')}",
        "6. 비고 : 야간/주말/엘리베이터 사용 유,무/사다리차 사용 등 특수한 상황시 추가 비용 발생",
        "               1천만원 미만의 계약의 경우 별도의 물류 & 시공설치비용 발생",
    ]

    ws.merge_cells(start_row=terms_b, start_column=2,
                   end_row=terms_e,   end_column=2)
    cell = ws.cell(row=terms_b, column=2)
    cell.value     = "특이사항"
    cell.font      = _font(bold=True, size=11)
    cell.alignment = _align("center", "center", wrap=True)
    cell.border    = _border()

    for j, line in enumerate(terms_lines):
        r = terms_b + j
        ws.cell(row=r, column=3).border = _border()
        _merge_write(ws, r, 4, 25, line,
                     font=F_NORMAL, border=_border(), align=A_LEFT)

    # ── 회사 정보 푸터 ────────────────────────────────────────────
    _merge_write(ws, tag_row, 2, 25,
                 " * 우피아는 기업과 고객이 추구하는 가치를 소중히 여기는 라이프스타일 기업입니다.",
                 font=F_BOLD, border=_border(bottom="double"), align=A_LEFT)

    _merge_write(ws, acct_row, 2, 11,
                 "■입금계좌번호 : 하나은행 / 455-910017-92704,  ㈜ 우피아",
                 font=F_NORMAL, border=_border(), align=A_LEFT)
    _merge_write(ws, acct_row, 12, 25,
                 "Call service 02-6711-9331~3 / FAX 02-6711-9349",
                 font=F_NORMAL, border=_border(), align=A_LEFT)

    _merge_write(ws, url_row, 2, 11,
                 project_title,
                 font=F_NORMAL, border=_border(), align=A_LEFT)
    _merge_write(ws, url_row, 12, 25,
                 "url : www.uffia.co.kr",
                 font=F_NORMAL, border=_border(), align=A_LEFT)

    # ── 레퍼런스 양식과 동일하게 내부 계산 컬럼 숨김 ────────────
    for col_letter in ['L', 'M', 'N', 'O', 'P', 'Q', 'R', 'S', 'T', 'W', 'X']:
        ws.column_dimensions[col_letter].hidden = True

    # ── 병합 셀 엣지 테두리 복원 ──────────────────────────────────
    _fix_merged_borders(ws)

    # ── 외곽 테두리 (헤더+데이터 영역) ──────────────────────────
    _apply_thin_border_range(ws, 9, 2, data_end, 25)
    _apply_outer_border(ws, 9, 2, data_end, 25, style="medium")

    # ── 이미지 삽입 ───────────────────────────────────────────────
    if db:
        _insert_images(ws, img_placeholders, db)

    # ── 시트 출력 영역 설정 ───────────────────────────────────────
    ws.print_area = f"B1:Y{url_row}"
    ws.page_setup.fitToPage  = True
    ws.page_setup.fitToWidth = 1

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf.getvalue()


def _insert_images(ws, placeholders: list[tuple[int, str]], db):
    """각 데이터 행 D열(C_IMAGE=4)에 제품 이미지 삽입.
    TwoCellAnchor 방식으로 이미지가 셀을 정확히 채우도록 강제함.
    """
    try:
        from openpyxl.drawing.image import Image as XLImage
        from openpyxl.drawing.spreadsheet_drawing import TwoCellAnchor, AnchorMarker
        from PIL import Image as PILImage
    except ImportError:
        return

    from ..models import Product

    COL_0    = C_IMAGE - 1   # D열(4) → 0-based index = 3
    APPROX_W = 130
    APPROX_H = 116

    for row, code in placeholders:
        product = db.query(Product).filter(Product.code == code).first()
        if not product or not product.image_path:
            continue
        img_path = os.path.join(settings.NAS_BASE, product.image_path)
        if not os.path.exists(img_path):
            continue
        try:
            pil = PILImage.open(img_path).convert('RGBA')
            pil.thumbnail((APPROX_W, APPROX_H), PILImage.LANCZOS)

            bg = PILImage.new('RGBA', (APPROX_W, APPROX_H), (255, 255, 255, 255))
            bg.paste(pil,
                     ((APPROX_W - pil.width)  // 2,
                      (APPROX_H - pil.height) // 2),
                     pil)
            bg = bg.convert('RGB')

            with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as tmp:
                bg.save(tmp.name, "PNG")
                tmp_path = tmp.name

            xl_img = XLImage(tmp_path)

            MARGIN = 3 * 9525   # 3px → EMU
            row_0  = row - 1
            anchor = TwoCellAnchor()
            anchor._from = AnchorMarker(col=COL_0,     colOff=MARGIN,
                                        row=row_0,     rowOff=MARGIN)
            anchor.to    = AnchorMarker(col=COL_0 + 1, colOff=-MARGIN,
                                        row=row_0 + 1, rowOff=-MARGIN)
            xl_img.anchor = anchor
            ws.add_image(xl_img)

        except Exception as e:
            print(f"[quote_excel_service] 이미지 삽입 실패 {code}: {e}")
