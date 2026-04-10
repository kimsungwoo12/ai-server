"""
가구 카탈로그 제안서 PPTX 생성 서비스.

템플릿 슬라이드 구조 (proposal_template_furniture.pptx):
  0: Cover  (TEXTURE)
  1: INDEX
  2: KEYMAP
  3: item list(4EA)  ← 제품 슬라이드 마스터
  4: End page (TEXTURE)

Slide 3 shapes:
  Space_Name            (l=0.16", t=0.50")
  Image_Placeholder_1~4 (각 ~3.32"×1.75", t=4.03")
  Item_1~4              (각 ~3.03"×1.12", t=5.78")
"""
import copy
import io
import os
from datetime import date

from pptx import Presentation
from pptx.util import Inches, Pt, Emu
from pptx.oxml.ns import qn
from pptx.dml.color import RGBColor

from ..config import settings
from ..models import Product
from sqlalchemy.orm import Session

# ── Excel 제품 정보 캐시 ────────────────────────────────────────────
# {코드: {'name': str, 'spec': str, 'series': str, 'category': str}}
_excel_cache: dict | None = None


def _load_excel_lookup() -> dict:
    """
    우피아_제품카탈로그_정리.xlsx 에서 코드→제품명·규격 조회 딕셔너리 반환.
    파일이 없거나 읽기 실패 시 빈 딕셔너리 반환.
    모듈 수준에서 1회 로드 후 캐시.
    """
    global _excel_cache
    if _excel_cache is not None:
        return _excel_cache

    _excel_cache = {}
    excel_path = settings.CATALOG_EXCEL_PATH
    if not os.path.exists(excel_path):
        return _excel_cache

    try:
        import openpyxl
        wb = openpyxl.load_workbook(excel_path, read_only=True, data_only=True)
        ws = wb.active
        # 헤더: 페이지(A) 카테고리(B) 시리즈(C) 제품명(D) 제품코드(E) 규격(F)
        for row in ws.iter_rows(min_row=2, values_only=True):
            if not row or len(row) < 6:
                continue
            _, category, series, item_name, code, spec = row[0], row[1], row[2], row[3], row[4], row[5]
            if not code:
                continue
            code_str = str(code).strip().upper()
            _excel_cache[code_str] = {
                'name': str(item_name).strip() if item_name else '',
                'spec': str(spec).strip() if spec else '',
                'series': str(series).strip() if series else '',
                'category': str(category).strip() if category else '',
            }
        wb.close()
    except Exception as e:
        print(f"[pptx_catalog_service] Excel 로드 실패 ({excel_path}): {e}")

    return _excel_cache


def reload_excel_cache():
    """Excel 파일이 갱신됐을 때 캐시를 강제 리로드."""
    global _excel_cache
    _excel_cache = None
    return _load_excel_lookup()

_MONTH_EN = {
    1: 'JAN', 2: 'FEB', 3: 'MAR', 4: 'APR',
    5: 'MAY', 6: 'JUN', 7: 'JUL', 8: 'AUG',
    9: 'SEP', 10: 'OCT', 11: 'NOV', 12: 'DEC',
}


def _format_date(date_str: str) -> str:
    """
    '2026.03' 또는 '2026.03.30' → 'MAR. 2026'
    변환 불가 시 원본 반환.
    """
    import re
    m = re.match(r'(\d{4})[.\-/](\d{1,2})', date_str or '')
    if m:
        year, month = int(m.group(1)), int(m.group(2))
        mon_str = _MONTH_EN.get(month, f'{month:02d}')
        return f"{mon_str}. {year}"
    return date_str or str(date.today().year)


# ── 내부 유틸 ──────────────────────────────────────────────────

def _find_shape(slide, name: str):
    for s in slide.shapes:
        if s.name == name:
            return s
    return None


def _set_text(slide, shape_name: str, text: str, font_size: int = None, bold: bool = None, color: RGBColor = None):
    shape = _find_shape(slide, shape_name)
    if shape is None or not shape.has_text_frame:
        return
    tf = shape.text_frame
    tf.word_wrap = True
    if tf.paragraphs:
        p = tf.paragraphs[0]
        for r in p.runs:
            r.text = ""
        run = p.runs[0] if p.runs else p.add_run()
        run.text = text
        if font_size:
            run.font.size = Pt(font_size)
        if bold is not None:
            run.font.bold = bold
        if color:
            run.font.color.rgb = color
        while len(tf.paragraphs) > 1:
            tf.paragraphs[-1]._p.getparent().remove(tf.paragraphs[-1]._p)


def _set_multiline_text(slide, shape_name: str, lines: list, font_size: int = 9):
    """여러 줄 텍스트를 Item 도형에 채우기. 굴림체·왼쪽 정렬·indent 제거."""
    from pptx.enum.text import PP_ALIGN
    shape = _find_shape(slide, shape_name)
    if shape is None or not shape.has_text_frame:
        return
    tf = shape.text_frame
    tf.word_wrap = True
    tf.clear()  # 기존 내용 제거 (빈 단락 1개 남음)
    for idx, line in enumerate(lines):
        p = tf.paragraphs[0] if idx == 0 else tf.add_paragraph()
        # 단락 왼쪽 정렬 + 들여쓰기(marL·indent) 제거
        p.alignment = PP_ALIGN.LEFT
        pPr = p._p.get_or_add_pPr()
        for attr in ('marL', 'indent'):
            pPr.attrib.pop(attr, None)
        run = p.add_run()
        run.text = line
        run.font.size = Pt(font_size)
        run.font.name = '굴림'


def _replace_shape_with_image(slide, shape, image_bytes: bytes):
    """이미지를 shape 위치에 삽입. shape(테두리 사각형)는 제거하지 않고 이미지 위에 유지."""
    left, top, width, height = shape.left, shape.top, shape.width, shape.height
    img_stream = io.BytesIO(image_bytes)
    # add_picture 는 spTree 맨 끝에 추가 → placeholder 바로 앞으로 이동해서
    # placeholder 테두리가 이미지 위에 렌더링되도록 z-order 조정
    pic = slide.shapes.add_picture(img_stream, left, top, width, height)
    shape._element.addprevious(pic._element)


def _remove_shape(slide, shape_name: str):
    """shape을 슬라이드에서 완전히 제거 (Text/Image 구분 없이)."""
    shape = _find_shape(slide, shape_name)
    if shape is None:
        return
    shape._element.getparent().remove(shape._element)


def _clear_item_text(slide, shape_name: str):
    """Item 텍스트박스를 빈 단락으로 초기화."""
    shape = _find_shape(slide, shape_name)
    if shape is None or not shape.has_text_frame:
        return
    shape.text_frame.clear()


def _duplicate_slide(prs: Presentation, source_idx: int) -> object:
    """슬라이드를 복제해서 프레젠테이션 맨 뒤에 추가."""
    source = prs.slides[source_idx]
    new_slide = prs.slides.add_slide(source.slide_layout)
    # spTree 전체 교체 (모든 shape 복사)
    spTree = new_slide.shapes._spTree
    src_spTree = source.shapes._spTree
    for child in list(spTree):
        spTree.remove(child)
    for child in src_spTree:
        spTree.append(copy.deepcopy(child))
    return new_slide


def _move_slide(prs: Presentation, from_idx: int, to_idx: int):
    """슬라이드를 from_idx에서 to_idx로 이동."""
    sldIdLst = prs.slides._sldIdLst
    elem = sldIdLst[from_idx]
    sldIdLst.remove(elem)
    if to_idx >= len(sldIdLst):
        sldIdLst.append(elem)
    else:
        sldIdLst.insert(to_idx, elem)


def _delete_slide(prs: Presentation, idx: int):
    """슬라이드 삭제."""
    sldIdLst = prs.slides._sldIdLst
    sldId = sldIdLst[idx]
    rId = sldId.get(qn('r:id'))
    prs.part.drop_rel(rId)
    sldIdLst.remove(sldId)


# ── 4번째 슬라이드 레이아웃 상수 (EMU) ───────────────────────────
# 슬라이드 너비 12192000 EMU(13.333") ÷ 4 = 3048000 EMU(3.333") 동일 컬럼
_SLIDE_W  = 12192000   # 슬라이드 너비
_COL_W    = _SLIDE_W // 4   # 3048000 — 컬럼 너비
_IMG_TOP  = 3682538    # 이미지 행 상단
_IMG_H    = 1602552    # 이미지 행 높이
_ITEM_TOP = _IMG_TOP + _IMG_H   # 텍스트 행 상단 = 5285090
_ITEM_H   = 1023635    # 텍스트 행 높이


# ── 슬라이드별 내용 채우기 ──────────────────────────────────────

def _fill_cover(slide, project_title: str, client_name: str, date_str: str):
    # 'Furniture System Proposal', 'Corporate' 도형은 템플릿 문구 유지 (수정 안 함)
    _set_text(slide, 'Cover_Date', _format_date(date_str))


def _fill_index(slide, space_names: list):
    """INDEX 슬라이드의 Index_List 도형에 공간명 목록 채우기."""
    shape = _find_shape(slide, 'Index_List')
    if shape is None or not shape.has_text_frame:
        return
    tf = shape.text_frame
    tf.word_wrap = True
    tf.clear()
    for idx, name in enumerate(space_names, 1):
        p = tf.paragraphs[0] if idx == 1 else tf.add_paragraph()
        run = p.add_run()
        run.text = f"{idx}. {name}"
        run.font.size = Pt(11)
        run.font.name = '굴림'


def _fill_product_slide(slide, space_name: str, items: list):
    """
    items: [{code, qty, name, size_label, size_full, color_code, image_bytes}]
    최대 4개. 4컬럼을 동일 너비(_COL_W)로 정규화해서 여백 없이 채움.
    """
    _set_text(slide, 'Space_Name', space_name, font_size=16, bold=True)

    for i in range(1, 5):
        col_left = (i - 1) * _COL_W  # 0 / 3048000 / 6096000 / 9144000

        # ── Image_Placeholder: 동일 컬럼 크기로 정규화 ──────────
        img_shape = _find_shape(slide, f'Image_Placeholder_{i}')
        if img_shape:
            img_shape.left   = col_left
            img_shape.top    = _IMG_TOP
            img_shape.width  = _COL_W
            img_shape.height = _IMG_H

        # ── Item 텍스트박스: 컬럼 전체 너비(여백 없이) ───────────
        item_shape = _find_shape(slide, f'Item_{i}')
        if item_shape:
            item_shape.left   = col_left
            item_shape.top    = _ITEM_TOP
            item_shape.width  = _COL_W
            item_shape.height = _ITEM_H

        if i <= len(items):
            item = items[i - 1]
            # 이미지 삽입 (placeholder 테두리는 이미지 위에 유지됨)
            img_shape = _find_shape(slide, f'Image_Placeholder_{i}')
            if img_shape and item.get('image_bytes'):
                _replace_shape_with_image(slide, img_shape, item['image_bytes'])
            # 이미지 없으면 placeholder(빈 박스 테두리) 그대로 유지

            # 텍스트 구성: Excel 스펙, Fin·비고는 공백
            size_val = item.get('size_full') or ''
            lines = [
                f"Item : {item['name']}",
                f"size : {size_val}",
                "Fin : ",
                "비고 : ",
                f"수량 : {item['qty']}EA",
            ]
            _set_multiline_text(slide, f'Item_{i}', lines, font_size=9)
        else:
            # 미사용 슬롯: placeholder·텍스트박스 모두 제거
            _remove_shape(slide, f'Image_Placeholder_{i}')
            _remove_shape(slide, f'Item_{i}')


# ── 메인 생성 함수 ─────────────────────────────────────────────

def generate_catalog_pptx(
    project_title: str,
    client_name: str,
    date_str: str,
    spaces: list,   # [{space_name, items:[{code, qty}]}]
    db: Session,
) -> bytes:
    """
    카탈로그 PPTX를 생성해서 바이트로 반환.
    spaces 각 항목의 items는 최대 4개씩 슬라이드로 분할.
    """
    template_path = settings.CATALOG_TEMPLATE_PPTX
    # 템플릿이 없으면 NAS에서 읽기
    if not os.path.exists(template_path):
        nas_tpl = os.path.join(settings.NAS_BASE, 'proposal_template_furniture_ver.1.pptx')
        if os.path.exists(nas_tpl):
            template_path = nas_tpl
        else:
            raise FileNotFoundError("PPTX 템플릿을 찾을 수 없습니다.")

    prs = Presentation(template_path)

    # 슬라이드 인덱스:
    # 0=Cover, 1=INDEX, 2=KEYMAP, 3=item list(template), 4=End

    # 1. Cover 슬라이드 채우기
    _fill_cover(prs.slides[0], project_title, client_name, date_str)

    # 2. INDEX 슬라이드에 공간명 목록 채우기
    space_names = [sp['space_name'] for sp in spaces if sp.get('space_name')]
    _fill_index(prs.slides[1], space_names)

    # 3. 제품 슬라이드 생성 (템플릿 슬라이드 3번 기준)
    #    End 슬라이드(4번) 앞에 삽입
    TEMPLATE_SLIDE_IDX = 3
    END_SLIDE_IDX = 4

    product_slides_added = 0
    # Excel 조회 딕셔너리 (코드 → 제품명·규격) — 루프 전 1회 로드
    excel_lookup = _load_excel_lookup()

    for space in spaces:
        space_name = space['space_name']
        items_input = space['items']  # [{code, qty}]

        # 제품 정보 + 이미지 로드
        items_data = []
        for it in items_input:
            code = it['code'].upper().strip()
            qty = it.get('qty', 1)

            # 이미지: DB에서 경로 조회 → NAS pb팀 로드
            product = db.query(Product).filter(Product.code == code).first()
            img_bytes = None
            if product:
                img_path = os.path.join(settings.NAS_BASE, product.image_path)
                if os.path.exists(img_path):
                    with open(img_path, 'rb') as f:
                        img_bytes = f.read()

            # 제품명·규격 우선순위: ① 프론트 전달값 → ② Excel → ③ DB
            excel_info = excel_lookup.get(code, {})
            name = (
                it.get('name') or
                excel_info.get('name', '') or
                (product.name if product else '')
            )
            spec = (
                it.get('size_full') or
                excel_info.get('spec', '') or
                (product.size_full or product.size_label or '' if product else '')
            )

            items_data.append({
                'code': code,
                'qty': qty,
                'name': name,
                'size_full': spec,
                'image_bytes': img_bytes,
            })

        if not items_data:
            continue

        # 4개씩 분할해서 슬라이드 생성
        for chunk_start in range(0, len(items_data), 4):
            chunk = items_data[chunk_start:chunk_start + 4]

            # 템플릿 슬라이드 복제 (항상 현재 TEMPLATE_SLIDE_IDX 복제)
            new_slide = _duplicate_slide(prs, TEMPLATE_SLIDE_IDX)
            product_slides_added += 1

            # 내용 채우기
            _fill_product_slide(new_slide, space_name, chunk)

            # 새 슬라이드가 맨 끝에 추가됐으므로
            # End 슬라이드 앞으로 이동
            current_last = len(prs.slides) - 1
            end_pos = END_SLIDE_IDX + product_slides_added - 1
            _move_slide(prs, current_last, end_pos)

    # 원본 템플릿 제품 슬라이드 삭제
    _delete_slide(prs, TEMPLATE_SLIDE_IDX)

    # 바이트로 저장
    output = io.BytesIO()
    prs.save(output)
    return output.getvalue()
