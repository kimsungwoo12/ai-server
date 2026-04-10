import math
import re
import copy
from io import BytesIO
from typing import Optional
from pptx import Presentation
from pptx.util import Inches, Pt
from pptx.dml.color import RGBColor
from pptx.enum.text import PP_ALIGN

# ── 기본 색상 팔레트 (양식 없을 때 사용) ─────────────────
C_NAVY    = RGBColor(0x1A, 0x23, 0x32)
C_BLUE    = RGBColor(0x1e, 0x40, 0xaf)
C_ACCENT  = RGBColor(0x3b, 0x82, 0xf6)
C_WHITE   = RGBColor(0xFF, 0xFF, 0xFF)
C_DARK    = RGBColor(0x1e, 0x29, 0x3b)
C_LIGHT   = RGBColor(0xf8, 0xfa, 0xff)
C_TH_BG   = RGBColor(0x1e, 0x40, 0xaf)
C_TR_ODD  = RGBColor(0xf1, 0xf5, 0xf9)
C_TR_EVN  = RGBColor(0xe2, 0xe8, 0xf0)
C_FOOTER  = RGBColor(0x94, 0xa3, 0xb8)
C_IMG_BG  = RGBColor(0xf1, 0xf5, 0xf9)
C_IMG_BD  = RGBColor(0x93, 0xc5, 0xfd)
C_IMG_TXT = RGBColor(0x3b, 0x82, 0xf6)

_NS_A = 'http://schemas.openxmlformats.org/drawingml/2006/main'


# ══════════════════════════════════════════════════════════
#  템플릿 슬라이드 복제 & 내용 채우기
# ══════════════════════════════════════════════════════════

def _find_matching_layout(prs_out, src_slide):
    """src_slide와 같은 이름의 레이아웃을 prs_out에서 반환."""
    name = src_slide.slide_layout.name
    for layout in prs_out.slide_layouts:
        if layout.name == name:
            return layout
    return prs_out.slide_layouts[0]


def _clone_design(prs_out, src_slide):
    """
    src_slide의 시각 디자인(헤더, 배경, 푸터, 장식 요소)을 prs_out에 복제.
    - 이미지(PICTURE) shape: 외부 참조 오류 방지를 위해 제외
    - 본문 영역의 큰 GROUP shape: 이미지 포함 콘텐츠 그룹이므로 제외 → body_rect 반환
    반환: (slide, heading_shape, body_rect)
        body_rect = (left, top, width, height)  ← 제외된 그룹의 빈 자리
    """
    H = prs_out.slide_height
    W = prs_out.slide_width
    layout = _find_matching_layout(prs_out, src_slide)
    slide = prs_out.slides.add_slide(layout)
    spTree = slide.shapes._spTree

    # 기본 placeholder 제거
    for child in list(spTree):
        tag = child.tag.split('}')[-1] if '}' in child.tag else child.tag
        if tag in ('sp', 'graphicFrame', 'pic', 'grpSp'):
            spTree.remove(child)

    # 배경 XML 복사 (<p:bg> 자식만 복사, cSld 전체 교체 금지)
    try:
        _NS_P = 'http://schemas.openxmlformats.org/presentationml/2006/main'
        src_cSld = src_slide._element[0]  # <p:cSld>
        src_bg_el = src_cSld.find(f'{{{_NS_P}}}bg')
        if src_bg_el is not None:
            dst_cSld = slide._element[0]  # <p:cSld>
            for ch in list(dst_cSld):
                if ch.tag == src_bg_el.tag:
                    dst_cSld.remove(ch)
                    break
            dst_cSld.insert(0, copy.deepcopy(src_bg_el))
    except Exception:
        pass

    heading_shape = None
    body_rect     = None   # (left, top, width, height) – 큰 콘텐츠 GROUP 위치
    best_grp_area = 0

    for shape in src_slide.shapes:
        stype = getattr(shape, 'shape_type', None)
        top    = getattr(shape, 'top',    0) or 0
        height = getattr(shape, 'height', 0) or 0
        width  = getattr(shape, 'width',  0) or 0
        left   = getattr(shape, 'left',   0) or 0
        top_ratio  = top / H if H else 0
        area_ratio = (height * width) / (H * W) if H and W else 0

        # PICTURE: 외부 참조 오류 방지
        if stype == 13:
            continue

        # 큰 GROUP(본문 이미지 콘텐츠 그룹): 복사하지 않고 위치만 기록
        if stype == 6 and area_ratio > 0.10 and 0.10 < top_ratio < 0.90:
            if area_ratio > best_grp_area:
                body_rect     = (int(left), int(top), int(width), int(height))
                best_grp_area = area_ratio
            continue

        elm = copy.deepcopy(shape._element)
        spTree.append(elm)

        # 헤더 텍스트 도형 추적
        if shape.has_text_frame and top_ratio < 0.20:
            if heading_shape is None or top < (heading_shape.top or 0):
                heading_shape = slide.shapes[-1]

    # body_rect 기본값 (큰 GROUP이 없는 슬라이드)
    if body_rect is None:
        body_rect = (int(Inches(0.4)), int(H * 0.17),
                     int(W - Inches(0.8)), int(H * 0.76))

    return slide, heading_shape, body_rect


def _set_shape_text(shape, text: str, bold: bool = False, size_pt: int = None):
    """기존 도형의 텍스트를 새 내용으로 교체. 원래 런의 색상·폰트 스타일을 유지."""
    from lxml import etree
    tf   = shape.text_frame
    tf.word_wrap = True
    txBody = tf._txBody
    ns   = _NS_A

    # 기존 첫 런의 rPr(색상·폰트) 보존
    base_rPr = None
    for p_el in txBody.findall(f'{{{ns}}}p'):
        for r_el in p_el.findall(f'{{{ns}}}r'):
            rPr = r_el.find(f'{{{ns}}}rPr')
            if rPr is not None:
                base_rPr = copy.deepcopy(rPr)
                break
        if base_rPr is not None:
            break

    # 모든 단락 제거
    for p_el in list(txBody.findall(f'{{{ns}}}p')):
        txBody.remove(p_el)

    p_new = etree.SubElement(txBody, f'{{{ns}}}p')
    r_new = etree.SubElement(p_new, f'{{{ns}}}r')

    if base_rPr is not None:
        rPr_new = copy.deepcopy(base_rPr)
        if bold:
            rPr_new.set('b', '1')
        if size_pt:
            rPr_new.set('sz', str(size_pt * 100))
        r_new.insert(0, rPr_new)

    t_new = etree.SubElement(r_new, f'{{{ns}}}t')
    t_new.text = text


def _fill_shape_blocks(shape, blocks):
    """기존 도형에 블록 목록을 텍스트 단락으로 채움. 이미지 블록은 무시."""
    from lxml import etree
    tf     = shape.text_frame
    tf.word_wrap = True
    txBody = tf._txBody
    ns     = _NS_A

    # 기존 첫 런의 rPr 보존
    base_rPr = None
    for p_el in txBody.findall(f'{{{ns}}}p'):
        for r_el in p_el.findall(f'{{{ns}}}r'):
            rPr = r_el.find(f'{{{ns}}}rPr')
            if rPr is not None:
                base_rPr = copy.deepcopy(rPr)
                break
        if base_rPr is not None:
            break

    # 모든 단락 제거
    for p_el in list(txBody.findall(f'{{{ns}}}p')):
        txBody.remove(p_el)

    content_blocks = [b for b in blocks if b["type"] != "image"]
    if not content_blocks:
        etree.SubElement(txBody, f'{{{ns}}}p')
        return

    for block in content_blocks:
        btype = block["type"]

        if btype == "blank":
            etree.SubElement(txBody, f'{{{ns}}}p')
            continue

        if btype == "table":
            # 표는 도형 외부에 추가 → 별도 처리 필요, 여기서는 텍스트로 헤더만 표현
            headers = block["data"].get("headers", [])
            if headers:
                p_el = etree.SubElement(txBody, f'{{{ns}}}p')
                r_el = etree.SubElement(p_el, f'{{{ns}}}r')
                if base_rPr is not None:
                    rPr = copy.deepcopy(base_rPr)
                    rPr.set('b', '1')
                    rPr.set('sz', '1100')
                    r_el.insert(0, rPr)
                t_el = etree.SubElement(r_el, f'{{{ns}}}t')
                t_el.text = "  ".join(headers)
            for row in block["data"].get("rows", []):
                p_el = etree.SubElement(txBody, f'{{{ns}}}p')
                r_el = etree.SubElement(p_el, f'{{{ns}}}r')
                if base_rPr is not None:
                    rPr = copy.deepcopy(base_rPr)
                    rPr.set('sz', '1100')
                    r_el.insert(0, rPr)
                t_el = etree.SubElement(r_el, f'{{{ns}}}t')
                t_el.text = "  |  ".join(str(c) for c in row)
            continue

        if btype == "bold":
            text  = block.get("text", "")
            is_bold = True
            sz    = "1300"
        elif btype == "bullet":
            text  = "• " + block.get("text", "")
            is_bold = False
            sz    = "1200"
        elif btype == "spec_row":
            text  = block.get("label", "") + ":  " + block.get("value", "")
            is_bold = False
            sz    = "1200"
        else:  # text
            text  = block.get("text", "")
            is_bold = False
            sz    = "1200"

        if not text.strip():
            continue

        p_el = etree.SubElement(txBody, f'{{{ns}}}p')
        r_el = etree.SubElement(p_el, f'{{{ns}}}r')

        if base_rPr is not None:
            rPr = copy.deepcopy(base_rPr)
            if is_bold:
                rPr.set('b', '1')
            else:
                rPr.attrib.pop('b', None)
            rPr.set('sz', sz)
            r_el.insert(0, rPr)

        t_el = etree.SubElement(r_el, f'{{{ns}}}t')
        t_el.text = text


def _render_img_notes(slide, img_blocks, left, top, width, avail_h):
    """이미지 블록을 '사진 삽입 안내' 박스로 렌더링."""
    n       = len(img_blocks)
    gap     = int(Inches(0.08))
    each_h  = int((avail_h - gap * (n - 1)) / n)
    C_NOTE_BG = RGBColor(0xf0, 0xf4, 0xff)
    C_NOTE_BD = RGBColor(0x93, 0xc5, 0xfd)
    C_NOTE_TX = RGBColor(0x1e, 0x40, 0xaf)

    for i, ib in enumerate(img_blocks):
        t = int(top + i * (each_h + gap))
        _rect(slide, left, t, width, each_h, C_NOTE_BG, C_NOTE_BD, 1.0)
        label = f"📷  사진 삽입\n{ib['text']}"
        _tb(slide, left + int(Inches(0.1)), t + int(Inches(0.1)),
            width - int(Inches(0.2)), each_h - int(Inches(0.2)),
            label, 11, color=C_NOTE_TX, wrap=True)


# ── 템플릿 슬라이드 생성 함수들 ─────────────────────────

def _heading_area(src_slide, prs_out):
    """템플릿 슬라이드에서 제목 위치·크기 추출 (없으면 기본값)."""
    H = prs_out.slide_height
    W = prs_out.slide_width
    candidates = [s for s in src_slide.shapes
                  if s.has_text_frame and (s.top or 0) / H < 0.20]
    if candidates:
        s = min(candidates, key=lambda x: x.top or 0)
        return int(s.left), int(s.top), int(s.width), int(s.height)
    return int(Inches(0.35)), int(Inches(0.1)), int(W - Inches(0.7)), int(Inches(0.9))


def _body_area(src_slide, prs_out):
    """템플릿 슬라이드에서 본문 위치·크기 추출 (없으면 기본값)."""
    H = prs_out.slide_height
    W = prs_out.slide_width
    best, best_area = None, 0
    for shape in src_slide.shapes:
        if not shape.has_text_frame:
            continue
        top   = getattr(shape, 'top', 0) or 0
        h_    = getattr(shape, 'height', 0) or 0
        w_    = getattr(shape, 'width', 0) or 0
        ratio = top / H
        if 0.12 < ratio < 0.88 and h_ > H * 0.04 and w_ * h_ > best_area:
            best, best_area = shape, w_ * h_
    if best:
        return int(best.left), int(best.top), int(best.width), int(best.height)
    return int(Inches(0.4)), int(H * 0.17), int(W - Inches(0.8)), int(H * 0.76)


def _tpl_title(prs, ds, title, company_name, dept_name):
    slide, h_shape, (bl, bt, bw, bh) = _clone_design(prs, ds)

    # 제안서 제목만 설정 — 회사명·부서명은 템플릿 고유 디자인에 이미 포함되어 있으므로
    # 새 텍스트박스를 추가하지 않음 (추가 시 기존 요소와 겹침 발생)
    if h_shape:
        _set_shape_text(h_shape, title, bold=True)
    else:
        hl, ht, hw, hh = _heading_area(ds, prs)
        _tb(slide, hl, ht, hw, hh, title, 28, bold=True)


def _tpl_section(prs, ds, title, items):
    slide, h_shape, (bl, bt, bw, bh) = _clone_design(prs, ds)

    if h_shape:
        _set_shape_text(h_shape, title, bold=True)
    else:
        hl, ht, hw, hh = _heading_area(ds, prs)
        _tb(slide, hl, ht, hw, hh, title, 26, bold=True)

    if items:
        item_blocks = [{"type": "bullet", "text": it} for it in items]
        _render_blocks(slide, item_blocks, bl, bt, bw, bh)


def _find_shape_by_name(slide, name: str):
    """슬라이드에서 이름으로 도형 찾기."""
    for shape in slide.shapes:
        if shape.name == name:
            return shape
    return None


def _group_spec_blocks(blocks) -> list:
    """
    블록 목록에서 이미지를 제외하고 bold 기준으로 제품별 그룹화.
    반환: 제품별 블록 그룹 목록 (최대 4개)
    """
    non_img = [b for b in blocks if b["type"] != "image"]
    if not non_img:
        return []

    # bold 타입이 있으면 bold 기준으로 분리
    if any(b["type"] == "bold" for b in non_img):
        groups, current = [], []
        for block in non_img:
            if block["type"] == "bold":
                if current:
                    groups.append(current)
                current = [block]
            elif block["type"] != "blank":
                current.append(block)
        if current:
            groups.append(current)
        return groups[:4]

    # bold 없으면: blank 기준으로 분리
    groups, current = [], []
    for block in non_img:
        if block["type"] == "blank":
            if current:
                groups.append(current)
                current = []
        else:
            current.append(block)
    if current:
        groups.append(current)
    return groups[:4] if groups else [non_img]


def _tpl_index(prs, ds, parsed_slides):
    """
    INDEX 슬라이드 생성.
    - 기존 양식(A/B/C/D 레이블 등) 유지
    - Index_List 텍스트박스에 실제 목차(섹션·헤딩) 채우기
    """
    from lxml import etree
    slide, _h, _ = _clone_design(prs, ds)

    idx_shape = _find_shape_by_name(slide, 'Index_List')
    if idx_shape is None or not idx_shape.has_text_frame:
        return

    tf = idx_shape.text_frame
    tf.word_wrap = True
    txBody = tf._txBody
    ns = _NS_A

    # 기존 런 스타일 보존
    base_rPr = None
    for p_el in txBody.findall(f'{{{ns}}}p'):
        for r_el in p_el.findall(f'{{{ns}}}r'):
            rPr = r_el.find(f'{{{ns}}}rPr')
            if rPr is not None:
                base_rPr = copy.deepcopy(rPr)
                break
        if base_rPr is not None:
            break

    for p_el in list(txBody.findall(f'{{{ns}}}p')):
        txBody.remove(p_el)

    section_num = 0
    for sd in parsed_slides:
        if sd["type"] == "section":
            section_num += 1
            p_el = etree.SubElement(txBody, f'{{{ns}}}p')
            r_el = etree.SubElement(p_el, f'{{{ns}}}r')
            if base_rPr is not None:
                rPr = copy.deepcopy(base_rPr)
                rPr.set('b', '1')
                rPr.set('sz', '1200')
                r_el.insert(0, rPr)
            t_el = etree.SubElement(r_el, f'{{{ns}}}t')
            # 이미 "A. " 형식 접두사가 있으면 그대로, 없으면 섹션 번호 붙임
            raw_title = sd['title']
            if re.match(r'^[A-Z]\.\s', raw_title):
                t_el.text = raw_title
            else:
                t_el.text = f"{chr(64 + section_num)}. {raw_title}"
        else:
            heading = sd.get("heading", "")
            if heading:
                p_el = etree.SubElement(txBody, f'{{{ns}}}p')
                r_el = etree.SubElement(p_el, f'{{{ns}}}r')
                if base_rPr is not None:
                    rPr = copy.deepcopy(base_rPr)
                    rPr.attrib.pop('b', None)
                    rPr.set('sz', '1000')
                    r_el.insert(0, rPr)
                t_el = etree.SubElement(r_el, f'{{{ns}}}t')
                t_el.text = f"  - {heading}"


def _tpl_product(prs, ds, heading, blocks):
    """
    제품 슬라이드 템플릿 적용 (Image_Placeholder_N + Item_N 구조).
    - Space_Name: 페이지 제목
    - Item_1~4: 제품별 스펙 텍스트박스 (최대 4개 제품)
    - Image_Placeholder_1~4: 이미지 영역 (템플릿 그대로 유지)
    """
    slide, h_shape, (bl, bt, bw, bh) = _clone_design(prs, ds)

    # 제목 채우기
    if h_shape:
        _set_shape_text(h_shape, heading, bold=True)
    else:
        space_shape = _find_shape_by_name(slide, 'Space_Name')
        if space_shape and space_shape.has_text_frame:
            _set_shape_text(space_shape, heading, bold=True)
        else:
            hl, ht, hw, hh = _heading_area(ds, prs)
            _tb(slide, hl, ht, hw, hh, heading, 20, bold=True)

    # 스펙 블록 → 제품별 그룹화 (최대 4개)
    products = _group_spec_blocks(blocks)

    # Item_1~4 채우기
    for i in range(4):
        item_shape = _find_shape_by_name(slide, f'Item_{i + 1}')
        if item_shape and item_shape.has_text_frame:
            if i < len(products):
                _fill_shape_blocks(item_shape, products[i])


def _tpl_content(prs, ds, heading, blocks, company_name):
    if not heading and not blocks:
        return
    slide, h_shape, (bl, bt, bw, bh) = _clone_design(prs, ds)

    # 이미지 블록과 텍스트 블록 분리
    img_blocks     = [b for b in blocks if b["type"] == "image"]
    content_blocks = [b for b in blocks if b["type"] != "image"]

    if heading:
        if h_shape:
            _set_shape_text(h_shape, heading, bold=True)
        else:
            hl, ht, hw, hh = _heading_area(ds, prs)
            _tb(slide, hl, ht, hw, hh, heading, 20, bold=True)

    if img_blocks and content_blocks:
        # 본문 영역을 텍스트(60%)와 이미지 안내(38%)로 분할
        gap    = int(Inches(0.1))
        txt_w  = int(bw * 0.60)
        img_w  = int(bw * 0.38)
        img_l  = bl + txt_w + gap
        _render_blocks(slide, content_blocks, bl, bt, txt_w, bh)
        _render_img_notes(slide, img_blocks, img_l, bt, img_w, bh)
    elif img_blocks:
        # 텍스트 없이 이미지만 있을 경우: 이미지 안내 전체 영역
        _render_img_notes(slide, img_blocks, bl, bt, bw, bh)
    elif content_blocks:
        _render_blocks(slide, content_blocks, bl, bt, bw, bh)


# ══════════════════════════════════════════════════════════
#  기본 도형/텍스트 헬퍼
# ══════════════════════════════════════════════════════════

def _find_blank_layout(prs):
    blank_names = {'blank', '빈 화면', 'blank slide', 'custom layout'}
    for layout in prs.slide_layouts:
        if layout.name.strip().lower() in blank_names:
            return layout
    return prs.slide_layouts[min(6, len(prs.slide_layouts) - 1)]


def _blank(prs):
    return prs.slides.add_slide(_find_blank_layout(prs))


def _rect(slide, l, t, w, h, color: RGBColor,
          border_color: RGBColor = None, border_pt: float = 0):
    from pptx.enum.shapes import MSO_AUTO_SHAPE_TYPE
    s = slide.shapes.add_shape(MSO_AUTO_SHAPE_TYPE.RECTANGLE,
                               int(l), int(t), int(w), int(h))
    s.fill.solid()
    s.fill.fore_color.rgb = color
    if border_color:
        s.line.color.rgb = border_color
        s.line.width = Pt(border_pt)
    else:
        s.line.fill.background()
    return s


def _tb(slide, l, t, w, h, text, size, bold=False, color=None,
        align=None, italic=False, wrap=True):
    tx = slide.shapes.add_textbox(int(l), int(t), int(w), int(h))
    tf = tx.text_frame
    tf.word_wrap = wrap
    p = tf.paragraphs[0]
    if align:
        p.alignment = align
    run = p.add_run()
    run.text = text
    run.font.size = Pt(size)
    run.font.bold = bold
    run.font.italic = italic
    if color is not None:
        run.font.color.rgb = color
    return tx


def _footer(slide, prs, company_name: str):
    W, H = prs.slide_width, prs.slide_height
    _rect(slide, 0, H - Inches(0.32), W, Inches(0.32), C_NAVY)
    _tb(slide, Inches(0.3), H - Inches(0.30), Inches(10), Inches(0.28),
        f"Confidential © 2025 {company_name} Co. All rights reserved.",
        8, color=C_FOOTER)


def _image_placeholder(slide, l, t, w, h, recommendation: str):
    _rect(slide, l, t, w, h, C_IMG_BG, border_color=C_IMG_BD, border_pt=1.2)
    icon_h = Inches(0.55)
    _tb(slide, l, t + Inches(0.12), w, icon_h,
        "📷", 22, align=PP_ALIGN.CENTER, color=C_IMG_TXT)
    txt_top = t + icon_h + Inches(0.1)
    txt_h   = h - icon_h - Inches(0.2)
    tx = slide.shapes.add_textbox(int(l + Inches(0.1)), int(txt_top),
                                  int(w - Inches(0.2)), int(txt_h))
    tf = tx.text_frame
    tf.word_wrap = True
    lines = recommendation.split(" / ") if " / " in recommendation else [recommendation]
    for i, line in enumerate(lines):
        p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
        p.alignment = PP_ALIGN.CENTER
        run = p.add_run()
        run.text = line.strip()
        run.font.size = Pt(10)
        run.font.italic = True
        run.font.color.rgb = C_IMG_TXT
        p.space_before = Pt(2)


# ══════════════════════════════════════════════════════════
#  기본 슬라이드 생성 (양식 없을 때)
# ══════════════════════════════════════════════════════════

def _add_title_slide(prs, title, company_name, dept_name):
    slide = _blank(prs)
    W, H = prs.slide_width, prs.slide_height
    _rect(slide, 0, 0, W, H, C_NAVY)
    _rect(slide, 0, int(H * 0.75), W, int(H * 0.25), C_BLUE)
    _rect(slide, Inches(0.9), Inches(1.8), Inches(0.08), Inches(3.0), C_ACCENT)
    _tb(slide, Inches(1.2), Inches(1.9), Inches(11.0), Inches(1.2),
        "Furniture Proposal", 14, color=RGBColor(0xbf, 0xdb, 0xfe), italic=True)
    _tb(slide, Inches(1.2), Inches(2.7), Inches(11.0), Inches(1.8),
        title, 34, bold=True, color=C_WHITE)
    sub = " | ".join(filter(None, [company_name, dept_name]))
    if sub:
        _tb(slide, Inches(1.2), Inches(4.6), Inches(11.0), Inches(0.6),
            sub, 16, color=RGBColor(0xbf, 0xdb, 0xfe))


def _add_section_divider(prs, title: str, items: list):
    slide = _blank(prs)
    W, H = prs.slide_width, prs.slide_height
    _rect(slide, 0, 0, W, H, C_NAVY)
    _rect(slide, 0, 0, Inches(0.12), H, C_ACCENT)
    _tb(slide, Inches(1.0), Inches(2.4), Inches(11.0), Inches(1.6),
        title, 36, bold=True, color=C_WHITE)
    if items:
        tx = slide.shapes.add_textbox(Inches(1.0), Inches(4.2), Inches(11.0), Inches(2.5))
        tf = tx.text_frame
        tf.word_wrap = True
        for i, item in enumerate(items):
            p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
            run = p.add_run()
            run.text = f"  {item}"
            run.font.size = Pt(15)
            run.font.color.rgb = RGBColor(0xbf, 0xdb, 0xfe)
            p.space_before = Pt(4)


def _add_content_slide(prs, heading: str, blocks: list, company_name: str = ""):
    if not heading and not blocks:
        return
    slide = _blank(prs)
    W, H = prs.slide_width, prs.slide_height
    _rect(slide, 0, 0, W, Inches(1.1), C_BLUE)
    _rect(slide, 0, Inches(1.1), W, H - Inches(1.1) - Inches(0.32), C_LIGHT)
    _rect(slide, 0, Inches(1.1), Inches(0.08), H - Inches(1.1) - Inches(0.32), C_ACCENT)
    if heading:
        _tb(slide, Inches(0.35), Inches(0.12), Inches(12.5), Inches(0.88),
            heading, 22, bold=True, color=C_WHITE)
    _footer(slide, prs, company_name)

    img_blocks     = [b for b in blocks if b["type"] == "image"]
    content_blocks = [b for b in blocks if b["type"] != "image"]
    top_base = Inches(1.18)
    avail_h  = H - top_base - Inches(0.38)

    if img_blocks:
        gap     = Inches(0.15)
        left_w  = W * 0.56
        right_w = W * 0.41
        left_l  = Inches(0.4)
        right_l = left_l + left_w + gap
        _render_blocks(slide, content_blocks, left_l, top_base, left_w, avail_h)
        n_img   = len(img_blocks)
        img_gap = Inches(0.1)
        each_h  = (avail_h - img_gap * (n_img - 1)) / n_img
        for i, ib in enumerate(img_blocks):
            _image_placeholder(slide, right_l,
                               top_base + i * (each_h + img_gap),
                               right_w, each_h, ib["text"])
    else:
        _render_blocks(slide, content_blocks, Inches(0.4), top_base,
                       W - Inches(0.8), avail_h)


# ══════════════════════════════════════════════════════════
#  공통 블록 렌더러
# ══════════════════════════════════════════════════════════

def _est_h(text: str, width_emu: int, font_pt: float) -> int:
    """
    텍스트 길이와 사용 가능한 너비를 기반으로 텍스트박스 높이(EMU)를 추정.
    한글 기준: 1글자 ≈ 1em 폭 (= font_pt pt)
    """
    if not text:
        return int(font_pt * 1.5 * 12700)
    width_in = width_emu / 914400
    # 한 줄에 들어가는 최대 글자 수 (한글 풀-폭 기준으로 보수적 계산)
    chars_per_line = max(5, int(width_in * 72 / font_pt))
    n_lines = max(1, math.ceil(len(text) / chars_per_line))
    # 줄 높이 = 폰트 크기 × 1.4 행간, 단위: EMU (1pt = 12700 EMU)
    line_h_emu = int(font_pt * 1.4 * 12700)
    pad_emu    = int(Inches(0.07))          # 상하 여백
    return n_lines * line_h_emu + pad_emu


def _render_blocks(slide, blocks: list, left, top, width, avail_h):
    cursor = top
    for block in blocks:
        btype = block["type"]

        if btype == "table":
            remaining = (top + avail_h) - cursor
            if remaining < Inches(0.6):
                break
            used = _render_table(slide, block["data"], left, cursor, width,
                                 max_height=remaining)
            cursor += used + Inches(0.14)

        elif btype == "bold":
            h = _est_h(block.get("text", ""), int(width), 14)
            if cursor + h > top + avail_h:
                break
            _tb(slide, left, cursor, width, h,
                block["text"], 14, bold=True, color=C_DARK)
            cursor += h + Pt(2)

        elif btype == "bullet":
            btext = "• " + block.get("text", "")
            eff_w = int(width - Inches(0.1))
            h = _est_h(btext, eff_w, 12)
            if cursor + h > top + avail_h:
                break
            _tb(slide, left + Inches(0.1), cursor, eff_w, h,
                btext, 12, color=C_DARK)
            cursor += h + Pt(1)

        elif btype == "spec_row":
            combined = block.get("label", "") + ":  " + block.get("value", "")
            h = _est_h(combined, int(width - Inches(0.1)), 12)
            if cursor + h > top + avail_h:
                break
            tx = slide.shapes.add_textbox(
                int(left + Inches(0.1)), int(cursor),
                int(width - Inches(0.1)), int(h))
            tf = tx.text_frame
            tf.word_wrap = True
            p = tf.paragraphs[0]
            r1 = p.add_run()
            r1.text = block["label"] + ":  "
            r1.font.bold = True
            r1.font.size = Pt(12)
            r1.font.color.rgb = C_BLUE
            r2 = p.add_run()
            r2.text = block["value"]
            r2.font.size = Pt(12)
            r2.font.color.rgb = C_DARK
            cursor += h

        elif btype == "text":
            h = _est_h(block.get("text", ""), int(width), 12)
            if cursor + h > top + avail_h:
                break
            _tb(slide, left, cursor, width, h, block["text"], 12, color=C_DARK)
            cursor += h + Pt(1)

        elif btype == "blank":
            cursor += Inches(0.10)


def _render_table(slide, data: dict, left, top, width, max_height=None) -> float:
    headers = data["headers"]
    rows    = data["rows"]
    n_cols  = len(headers)
    if n_cols == 0:
        return 0

    # 열 수가 많을수록 폰트·행 높이 축소
    if n_cols >= 6:
        font_size = 8
        row_h = Inches(0.26)
    elif n_cols >= 4:
        font_size = 9
        row_h = Inches(0.30)
    else:
        font_size = 10
        row_h = Inches(0.34)

    # 가용 높이 내에 들어갈 최대 행 수 계산 (헤더 1행 포함)
    if max_height and max_height > row_h * 2:
        max_data_rows = max(1, int((max_height - row_h) / row_h))
        rows = rows[:max_data_rows]

    n_rows    = 1 + len(rows)
    tbl_h     = row_h * n_rows
    tbl_shape = slide.shapes.add_table(n_rows, n_cols,
                                       int(left), int(top),
                                       int(width), int(tbl_h))
    tbl = tbl_shape.table

    # 열 너비 균등 분배
    col_w = width // n_cols
    for col in tbl.columns:
        col.width = int(col_w)

    for j, hdr in enumerate(headers[:n_cols]):
        _set_cell(tbl.cell(0, j), hdr, bold=True, bg=C_TH_BG, fg=C_WHITE, size=font_size)
    for i, row in enumerate(rows):
        bg = C_TR_ODD if i % 2 == 0 else C_TR_EVN
        for j in range(n_cols):
            val = row[j] if j < len(row) else ""
            _set_cell(tbl.cell(i + 1, j), val, bg=bg, fg=C_DARK, size=font_size)
    return float(tbl_h)


def _set_cell(cell, text: str, bold=False, bg=None, fg=C_DARK, size=11):
    if bg:
        cell.fill.solid()
        cell.fill.fore_color.rgb = bg
    tf = cell.text_frame
    tf.word_wrap = True
    tf.auto_size = None  # 자동 크기 조정 해제 (행 높이 고정)
    p = tf.paragraphs[0]
    p.space_before = Pt(1)
    p.space_after  = Pt(1)
    run = p.runs[0] if p.runs else p.add_run()
    run.text = str(text) if text is not None else ""
    run.font.bold = bold
    run.font.size = Pt(size)
    run.font.color.rgb = fg


# ══════════════════════════════════════════════════════════
#  슬라이드 제거 헬퍼 (기존 슬라이드 삭제 후 재활용)
# ══════════════════════════════════════════════════════════

def _clear_slides(prs: Presentation):
    r_ns = '{http://schemas.openxmlformats.org/officeDocument/2006/relationships}'
    sldIdLst = prs.slides._sldIdLst
    for sldId in list(sldIdLst):
        rid = sldId.get(r_ns + 'id')
        sldIdLst.remove(sldId)
        if rid:
            try:
                rels_obj = prs.part._rels
                inner = getattr(rels_obj, '_rels', rels_obj)
                if isinstance(inner, dict):
                    inner.pop(rid, None)
                elif isinstance(inner, list):
                    rels_obj._rels = [r for r in inner
                                      if getattr(r, 'rId', None) != rid]
            except Exception:
                pass


# ══════════════════════════════════════════════════════════
#  슬라이드 빌더
# ══════════════════════════════════════════════════════════

def _build_slides(prs, content, title, company_name, dept_name):
    _add_title_slide(prs, title, company_name, dept_name)
    for sd in _parse_content(content):
        if sd["type"] == "section":
            _add_section_divider(prs, sd["title"], sd.get("items", []))
        else:
            _add_content_slide(prs, sd["heading"], sd["blocks"], company_name)


def _build_slides_with_template(prs, prs_tpl, content, title,
                                 company_name, dept_name):
    n = len(prs_tpl.slides)
    ds = {
        "title":   prs_tpl.slides[0],
        "index":   prs_tpl.slides[min(1, n - 1)],   # 슬라이드 2: INDEX
        "content": prs_tpl.slides[min(2, n - 1)],   # 슬라이드 3: 일반 내용
        "product": prs_tpl.slides[min(3, n - 1)],   # 슬라이드 4: 제품 스펙
    }

    # 1. 표지
    _tpl_title(prs, ds["title"], title, company_name, dept_name)

    # 2. 내용 파싱
    parsed = _parse_content(content)

    # 3. INDEX 슬라이드 (실제 목차로 채움)
    _tpl_index(prs, ds["index"], parsed)

    # 4. 내용 슬라이드
    for sd in parsed:
        if sd["type"] == "section":
            _tpl_section(prs, ds["content"], sd["title"], sd.get("items", []))
        else:
            blocks = sd["blocks"]
            # 헤딩도 없고 실제 내용 블록도 없으면 스킵 (빈 슬라이드 방지)
            real_blocks = [b for b in blocks if b["type"] != "blank"]
            if not sd.get("heading") and not real_blocks:
                continue
            # spec_row 블록이 있으면 제품 슬라이드 템플릿 사용
            has_specs = any(b["type"] == "spec_row" for b in blocks)
            if has_specs and n >= 4:
                _tpl_product(prs, ds["product"], sd["heading"], blocks)
            else:
                _tpl_content(prs, ds["content"], sd["heading"],
                             blocks, company_name)


# ══════════════════════════════════════════════════════════
#  공개 API
# ══════════════════════════════════════════════════════════

def proposal_to_pptx(
    content: str,
    title: str,
    company_name: str = "",
    dept_name: str = "",
    template_bytes: Optional[bytes] = None,
) -> bytes:
    """
    마크다운 제안서 텍스트 → PPTX 바이트.
    template_bytes가 제공되면 해당 PPTX 양식의 슬라이드 디자인을 복제해 사용.
    """
    if template_bytes:
        try:
            prs_tpl = Presentation(BytesIO(template_bytes))
            if len(prs_tpl.slides) == 0:
                raise ValueError("양식 PPTX에 슬라이드가 없습니다.")

            # 출력용 프레젠테이션: 같은 템플릿 기반 (슬라이드 마스터/레이아웃 유지)
            prs = Presentation(BytesIO(template_bytes))
            _clear_slides(prs)

            _build_slides_with_template(prs, prs_tpl, content, title,
                                        company_name, dept_name)
            buf = BytesIO()
            prs.save(buf)
            return buf.getvalue()
        except Exception as e:
            print(f"[pptx_service] 양식 적용 실패 → 기본 디자인으로 생성: {e}")

    # 기본 프레젠테이션 (양식 없음)
    prs = Presentation()
    prs.slide_width  = Inches(13.33)
    prs.slide_height = Inches(7.5)
    _build_slides(prs, content, title, company_name, dept_name)
    buf = BytesIO()
    prs.save(buf)
    return buf.getvalue()


# ══════════════════════════════════════════════════════════
#  마크다운 파싱
# ══════════════════════════════════════════════════════════

def _parse_content(content: str) -> list:
    lines  = content.split("\n")
    slides = []
    cur    = None
    tbl_buf: list = []

    def flush_table():
        if tbl_buf and cur is not None:
            parsed = _parse_md_table(tbl_buf)
            if parsed:
                cur["blocks"].append({"type": "table", "data": parsed})
        tbl_buf.clear()

    def save():
        if cur is not None:
            flush_table()
            slides.append(dict(cur))

    for raw in lines:
        line = raw.rstrip()

        m = re.match(r"^(#{1,4})\s+(.+)$", line)
        if m:
            save()
            level = len(m.group(1))
            title = m.group(2).strip()
            is_toc = bool(re.search(r"(index|목차|INDEX|TOC)", title, re.I))
            if level <= 2 and not is_toc:
                cur = {"type": "section", "title": title, "items": [], "blocks": []}
            else:
                cur = {"type": "content", "heading": title, "blocks": []}
            continue

        if line.startswith("|"):
            tbl_buf.append(line)
            continue
        elif tbl_buf:
            flush_table()

        if cur is None:
            cur = {"type": "content", "heading": "", "blocks": []}

        img_m = re.match(r"^\[이미지:\s*(.+)\]\s*$", line.strip())
        if img_m:
            cur["blocks"].append({"type": "image", "text": img_m.group(1).strip()})
            continue

        if cur.get("type") == "section":
            item_m = re.match(r"^[-•*]\s+(.+)$", line)
            if item_m:
                cur["items"].append(item_m.group(1)); continue
            num_m = re.match(r"^\d+\.\s+(.+)$", line)
            if num_m:
                cur["items"].append(num_m.group(1)); continue
            text = _clean(line)
            if text and not text.startswith("---"):
                old = cur
                cur = {"type": "content", "heading": old["title"], "blocks": [
                    {"type": "bullet", "text": it} for it in old.get("items", [])
                ]}
                cur["blocks"].append({"type": "text", "text": text})
            continue

        bullet_m = re.match(r"^[-•*]\s+(.+)$", line)
        if bullet_m:
            cur["blocks"].append({"type": "bullet", "text": _clean(bullet_m.group(1))})
            continue

        num_m = re.match(r"^\d+\.\s+(.+)$", line)
        if num_m:
            cur["blocks"].append({"type": "bullet", "text": _clean(num_m.group(1))})
            continue

        spec_m = re.match(
            r"^(Item|Size|Material|Option|Fin\.|비고|수량|Spec)\s*[:\uff1a]\s*(.+)$",
            line, re.I)
        if spec_m:
            cur["blocks"].append({
                "type": "spec_row",
                "label": spec_m.group(1),
                "value": _clean(spec_m.group(2)),
            })
            continue

        if re.match(r"^[-=]{3,}$", line.strip()):
            continue

        if not line.strip():
            cur["blocks"].append({"type": "blank"})
            continue

        bold_m = re.match(r"^\*\*(.+)\*\*$", line.strip())
        if bold_m:
            cur["blocks"].append({"type": "bold", "text": bold_m.group(1)})
            continue

        text = _clean(line)
        if text:
            cur["blocks"].append({"type": "text", "text": text})

    save()
    return slides


def _parse_md_table(lines: list) -> Optional[dict]:
    real = [l for l in lines if not re.match(r"^\|\s*[-:]+[\s|-]*\|", l)]
    if not real:
        return None
    rows = []
    for l in real:
        cells = [c.strip() for c in l.strip().strip("|").split("|")]
        if cells:
            rows.append(cells)
    if not rows:
        return None
    max_col = max(len(r) for r in rows)
    rows = [r + [""] * (max_col - len(r)) for r in rows]
    return {"headers": rows[0], "rows": rows[1:]}


def _clean(text: str) -> str:
    text = re.sub(r"\*\*(.+?)\*\*", r"\1", text)
    text = re.sub(r"\*(.+?)\*",     r"\1", text)
    text = re.sub(r"`(.+?)`",       r"\1", text)
    return text.strip()
