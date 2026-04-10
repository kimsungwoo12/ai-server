import os
import uuid
import base64
from pathlib import Path
from typing import List, Tuple

import pypdf
from docx import Document as DocxDocument
import openpyxl
from pptx import Presentation as PptxPresentation

from ..config import settings

# 페이지당 글자 수가 이 값 미만이면 해당 페이지를 이미지 기반으로 판단 → 페이지별 OCR 시도
_PDF_OCR_PAGE_THRESHOLD = 80

os.makedirs(settings.UPLOAD_PATH, exist_ok=True)

ALLOWED_EXTENSIONS = {"pdf", "docx", "doc", "xlsx", "xls", "txt", "md", "csv", "pptx", "ppt"}


def save_file(file_content: bytes, original_filename: str, department_id: int) -> Tuple[str, str]:
    ext = Path(original_filename).suffix.lower().lstrip(".")
    unique_name = f"{department_id}_{uuid.uuid4().hex}.{ext}"
    dept_dir = os.path.join(settings.UPLOAD_PATH, str(department_id))
    os.makedirs(dept_dir, exist_ok=True)
    file_path = os.path.join(dept_dir, unique_name)
    with open(file_path, "wb") as f:
        f.write(file_content)
    return file_path, ext


def extract_text(file_path: str, file_type: str) -> str:
    try:
        if file_type == "pdf":
            return _from_pdf(file_path)
        elif file_type in ("docx", "doc"):
            return _from_docx(file_path)
        elif file_type in ("xlsx", "xls"):
            return _from_excel(file_path)
        elif file_type in ("pptx", "ppt"):
            return _from_pptx(file_path)
        else:
            with open(file_path, "r", encoding="utf-8", errors="ignore") as f:
                return f.read()
    except Exception as e:
        print(f"[document_service] 텍스트 추출 실패 {file_path}: {e}")
        return ""


def _from_pdf(path: str) -> str:
    """PDF 텍스트 추출.
    - pypdf로 페이지별 텍스트 추출
    - 글자 수가 _PDF_OCR_PAGE_THRESHOLD 미만인 '빈 페이지'는 해당 페이지만 OCR 처리
    - 이미지 기반 PDF(전체 빈 페이지)면 전체 OCR
    """
    pages = []
    with open(path, "rb") as f:
        reader = pypdf.PdfReader(f)
        for page in reader.pages:
            pages.append(page.extract_text() or "")

    n_pages = len(pages)
    if n_pages == 0:
        return ""

    sparse_indices = [i for i, p in enumerate(pages) if len(p.strip()) < _PDF_OCR_PAGE_THRESHOLD]

    # 전체 페이지가 빈 경우 → 통째로 OCR
    if len(sparse_indices) == n_pages:
        ocr_text = _pdf_ocr_with_claude(path)
        if ocr_text.strip():
            return ocr_text
        return "\n".join(pages)

    # 일부 페이지만 텍스트 부족 → 해당 페이지만 선택적 OCR
    if sparse_indices:
        ocr_results = _pdf_ocr_pages(path, sparse_indices)
        for idx, ocr_text in ocr_results.items():
            if ocr_text.strip():
                pages[idx] = ocr_text

    return "\n".join(pages)


def _pdf_ocr_pages(path: str, page_indices: list) -> dict:
    """지정한 페이지 번호(0-based)만 선택적으로 OCR 처리. {페이지idx: 텍스트} 반환"""
    result: dict = {}
    try:
        import fitz
        from anthropic import Anthropic
        from ..config import settings
        if not settings.ANTHROPIC_API_KEY:
            return result

        doc = fitz.open(path)
        client = Anthropic(api_key=settings.ANTHROPIC_API_KEY)

        # 최대 4페이지씩 배치 처리
        BATCH = 4
        indices_list = list(page_indices)
        for batch_start in range(0, len(indices_list), BATCH):
            batch = indices_list[batch_start: batch_start + BATCH]
            content = []
            for page_idx in batch:
                if page_idx >= len(doc):
                    continue
                page = doc[page_idx]
                pix = page.get_pixmap(matrix=fitz.Matrix(1.5, 1.5), colorspace=fitz.csRGB)
                img_b64 = base64.standard_b64encode(pix.tobytes("png")).decode("utf-8")
                content.append({"type": "text", "text": f"[페이지 {page_idx + 1}]"})
                content.append({
                    "type": "image",
                    "source": {"type": "base64", "media_type": "image/png", "data": img_b64},
                })
            if not content:
                continue
            content.append({
                "type": "text",
                "text": (
                    "위 페이지 이미지들의 텍스트를 빠짐없이 추출해주세요. "
                    "표·목록·제목·흐름도 설명 포함 모든 텍스트를 원문 그대로 출력하세요. "
                    "각 페이지 텍스트는 [페이지 N] 구분자로 시작해서 출력하세요."
                ),
            })
            msg = client.messages.create(
                model="claude-haiku-4-5-20251001",
                max_tokens=4096,
                messages=[{"role": "user", "content": content}],
            )
            # 응답을 페이지별로 분리
            raw = msg.content[0].text
            for page_idx in batch:
                marker = f"[페이지 {page_idx + 1}]"
                idx_in_raw = raw.find(marker)
                if idx_in_raw >= 0:
                    # 다음 페이지 마커 전까지 추출
                    next_markers = [raw.find(f"[페이지 {j + 1}]", idx_in_raw + 1) for j in batch if j != page_idx]
                    next_pos = min((p for p in next_markers if p > 0), default=len(raw))
                    result[page_idx] = raw[idx_in_raw + len(marker): next_pos].strip()
                else:
                    result[page_idx] = raw.strip()
            print(f"[document_service] 선택 OCR 완료: 페이지 {[p+1 for p in batch]}")
    except ImportError:
        pass  # PyMuPDF 없으면 스킵
    except Exception as e:
        print(f"[document_service] 선택 OCR 실패: {e}")
    return result


def _pdf_ocr_with_claude(path: str) -> str:
    """
    이미지 기반 PDF를 Claude Vision API로 OCR 처리.
    PyMuPDF로 페이지를 이미지로 렌더링 후 4페이지씩 묶어서 전송.
    (max_tokens 한계로 인한 잘림 방지)
    """
    try:
        from anthropic import Anthropic
        from ..config import settings

        if not settings.ANTHROPIC_API_KEY:
            return ""

        try:
            import fitz  # PyMuPDF
        except ImportError:
            # PyMuPDF 없으면 기존 방식(전체 PDF 전송)으로 폴백
            with open(path, "rb") as f:
                pdf_b64 = base64.standard_b64encode(f.read()).decode("utf-8")
            client = Anthropic(api_key=settings.ANTHROPIC_API_KEY)
            msg = client.messages.create(
                model="claude-haiku-4-5-20251001",
                max_tokens=8192,
                messages=[{"role": "user", "content": [
                    {"type": "document", "source": {"type": "base64", "media_type": "application/pdf", "data": pdf_b64}},
                    {"type": "text", "text": "이 PDF의 모든 텍스트를 페이지 구분([페이지 N])과 함께 추출해주세요."},
                ]}],
            )
            return msg.content[0].text

        doc = fitz.open(path)
        n_pages = len(doc)
        client = Anthropic(api_key=settings.ANTHROPIC_API_KEY)
        all_text = []

        BATCH_SIZE = 4  # 한 번에 처리할 페이지 수 (토큰 한도 고려)

        for batch_start in range(0, n_pages, BATCH_SIZE):
            batch_end = min(batch_start + BATCH_SIZE, n_pages)
            content = []

            for page_num in range(batch_start, batch_end):
                page = doc[page_num]
                # 1.5배 해상도로 렌더링
                pix = page.get_pixmap(matrix=fitz.Matrix(1.5, 1.5), colorspace=fitz.csRGB)
                img_b64 = base64.standard_b64encode(pix.tobytes("png")).decode("utf-8")
                content.append({"type": "text", "text": f"[페이지 {page_num + 1}]"})
                content.append({
                    "type": "image",
                    "source": {"type": "base64", "media_type": "image/png", "data": img_b64},
                })

            content.append({
                "type": "text",
                "text": (
                    "위 페이지 이미지들의 텍스트를 빠짐없이 추출해주세요. "
                    "표·목록·제목 포함 모든 텍스트를 원문 그대로 출력하세요. "
                    "설명·주석 없이 문서 내용만 출력하세요."
                ),
            })

            msg = client.messages.create(
                model="claude-haiku-4-5-20251001",
                max_tokens=4096,
                messages=[{"role": "user", "content": content}],
            )
            all_text.append(msg.content[0].text)
            print(f"[document_service] OCR 완료 p{batch_start+1}~{batch_end}/{n_pages}")

        return "\n\n".join(all_text)

    except Exception as e:
        print(f"[document_service] PDF OCR 실패 {path}: {e}")
        return ""


def _from_docx(path: str) -> str:
    doc = DocxDocument(path)
    return "\n".join(p.text for p in doc.paragraphs)


def _extract_shapes_text(shapes, lines):
    """도형 목록에서 텍스트를 재귀적으로 추출 (GROUP 내부 포함)."""
    for shape in shapes:
        # GROUP 도형: 하위 도형들을 재귀 탐색
        if hasattr(shape, 'shapes'):
            _extract_shapes_text(shape.shapes, lines)
            continue
        if hasattr(shape, 'text') and shape.text.strip():
            lines.append(shape.text.strip())
        # 표(Table) 도형
        if shape.shape_type == 19:  # TABLE
            try:
                for row in shape.table.rows:
                    cells = [c.text.strip() for c in row.cells if c.text.strip()]
                    if cells:
                        lines.append(" | ".join(cells))
            except Exception:
                pass


def _from_pptx(path: str) -> str:
    prs = PptxPresentation(path)
    lines = []
    for i, slide in enumerate(prs.slides, 1):
        lines.append(f"[슬라이드 {i}]")
        _extract_shapes_text(slide.shapes, lines)
    return "\n".join(lines)


def _from_excel(path: str) -> str:
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    lines = []
    for sheet in wb.worksheets:
        lines.append(f"[시트: {sheet.title}]")
        for row in sheet.iter_rows(values_only=True):
            row_text = "\t".join(str(c) if c is not None else "" for c in row)
            if row_text.strip():
                lines.append(row_text)
    return "\n".join(lines)


def chunk_text(text: str, chunk_size: int = 800, overlap: int = 150) -> List[str]:
    if not text.strip():
        return []
    chunks = []
    start = 0
    while start < len(text):
        end = min(start + chunk_size, len(text))
        chunk = text[start:end].strip()
        if chunk:
            chunks.append(chunk)
        if end == len(text):
            break
        start = end - overlap
    return chunks
