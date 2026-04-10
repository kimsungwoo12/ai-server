import json
import os
import tempfile
import urllib.parse
from typing import Optional
from fastapi import APIRouter, Depends, HTTPException, UploadFile, File
from fastapi.responses import Response
from sqlalchemy.orm import Session

from ..database import get_db
from ..models import Department, User
from ..schemas import (
    ProposalRequest, ProposalResponse,
    SuggestFieldsRequest, SuggestFieldsResponse,
    PptxRequest,
    ProposalOutlineRequest, ProposalOutlineResponse,
    RegenerateSectionRequest, RegenerateSectionResponse,
    SavedProposalResponse, SaveProposalRequest,
    ParseSectionsRequest, ParseSectionsResponse, ParsedSection,
    GenerateOneSectionRequest, GenerateOneSectionResponse,
)
from ..services import rag_service, llm_service, document_service
from ..services.llm_service import _parse_outline_sections, generate_section_content
from ..models import Document, SavedProposal
from ..services.pptx_service import proposal_to_pptx
from ..auth import get_current_user, check_dept_access
from ..config import settings


def _template_pptx_path(department_id: int) -> str:
    return os.path.join(settings.CHROMA_PATH, "templates", f"dept_{department_id}_template.pptx")


def _load_template_bytes(department_id: int) -> Optional[bytes]:
    path = _template_pptx_path(department_id)
    if os.path.exists(path):
        with open(path, "rb") as f:
            return f.read()
    return None

router = APIRouter(prefix="/api/proposals", tags=["proposals"])


@router.post("/extract-rfp")
async def extract_rfp(
    file: UploadFile = File(...),
    current_user: User = Depends(get_current_user),
):
    """제안요청서 파일에서 텍스트를 추출해서 반환합니다."""
    ext = os.path.splitext(file.filename)[1].lower().lstrip(".")
    if ext not in document_service.ALLOWED_EXTENSIONS:
        raise HTTPException(
            status_code=400,
            detail=f"지원하지 않는 파일 형식입니다. 지원 형식: {', '.join(document_service.ALLOWED_EXTENSIONS)}",
        )

    content = await file.read()

    # 임시 파일에 저장 후 텍스트 추출
    with tempfile.NamedTemporaryFile(suffix=f".{ext}", delete=False) as tmp:
        tmp.write(content)
        tmp_path = tmp.name

    try:
        text = document_service.extract_text(tmp_path, ext)
    finally:
        os.unlink(tmp_path)

    if not text.strip():
        raise HTTPException(status_code=422, detail="파일에서 텍스트를 추출할 수 없습니다.")

    return {"text": text, "filename": file.filename, "length": len(text)}


@router.post("/suggest-fields", response_model=SuggestFieldsResponse)
def suggest_fields(
    req: SuggestFieldsRequest,
    current_user: User = Depends(get_current_user),
):
    """요구사항 텍스트를 분석해서 제안서 제목과 배경정보를 자동 생성합니다."""
    if not req.requirements.strip():
        raise HTTPException(status_code=400, detail="요구사항 내용이 없습니다.")
    try:
        result = llm_service.suggest_proposal_fields(req.requirements)
    except ValueError as e:
        raise HTTPException(status_code=500, detail=str(e))
    return SuggestFieldsResponse(
        title=result.get("title", ""),
        background=result.get("background", ""),
    )


@router.post("/generate", response_model=ProposalResponse)
def generate_proposal(
    req: ProposalRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    check_dept_access(req.department_id, current_user)

    dept = db.query(Department).filter(Department.id == req.department_id).first()
    if not dept:
        raise HTTPException(status_code=404, detail="부서를 찾을 수 없습니다.")

    query_text = f"{req.title} {req.requirements}"

    template_text = ""
    template_filename = ""

    # 제안서 양식(template)이 등록된 경우 → 양식을 구조 템플릿으로 우선 사용
    tpl_doc_id = rag_service.get_template_doc_id(req.department_id)
    if tpl_doc_id:
        template_text = rag_service.get_doc_chunks_ordered(req.department_id, tpl_doc_id)
        doc_row = db.query(Document).filter(Document.id == tpl_doc_id).first()
        if doc_row:
            template_filename = doc_row.original_filename
    else:
        # 양식 없을 경우 → RAG로 가장 유사한 제안서를 구조 템플릿으로 사용
        top_doc_id = rag_service.get_top_proposal_doc_id(req.department_id, query_text)
        if top_doc_id:
            template_text = rag_service.get_doc_chunks_ordered(req.department_id, top_doc_id)
            doc_row = db.query(Document).filter(Document.id == top_doc_id).first()
            if doc_row:
                template_filename = doc_row.original_filename

    # 모든 제안서(proposal) 문서의 내용을 표준 문구 라이브러리로 수집 (template 제외)
    all_doc_ids = rag_service.get_all_proposal_doc_ids(req.department_id)
    standard_library: list[dict] = []
    for did in all_doc_ids:
        doc_row = db.query(Document).filter(Document.id == did).first()
        fname = doc_row.original_filename if doc_row else f"제안서_{did}"
        max_c = 20000
        content_text = rag_service.get_doc_chunks_ordered(req.department_id, did, max_chars=max_c)
        if content_text.strip():
            standard_library.append({"filename": fname, "content": content_text})

    # 구조화 입력을 requirements에 병합
    structured_parts = []
    if req.client_name:   structured_parts.append(f"고객사: {req.client_name}")
    if req.space_type:    structured_parts.append(f"공간 유형: {req.space_type}")
    if req.area_size:     structured_parts.append(f"면적/규모: {req.area_size}")
    if req.budget_range:  structured_parts.append(f"예산: {req.budget_range}")
    full_requirements = req.requirements
    if structured_parts:
        full_requirements = "[프로젝트 기본 정보]\n" + "\n".join(structured_parts) + "\n\n[요구사항]\n" + req.requirements

    try:
        content = llm_service.generate_proposal(
            title=req.title,
            requirements=full_requirements,
            department_name=dept.name,
            company_name=dept.company.name,
            template_text=template_text,
            template_filename=template_filename,
            standard_library=standard_library,
            company_background=req.company_background,
            outline=req.outline,
        )
    except ValueError as e:
        raise HTTPException(status_code=500, detail=str(e))

    based_on = list(dict.fromkeys(filter(None,
        [d["filename"] for d in standard_library]
    )))

    # 생성된 제안서를 DB에 자동 저장 (실패해도 응답에는 영향 없음)
    try:
        saved = SavedProposal(
            department_id=req.department_id,
            user_id=current_user.id,
            title=req.title,
            content=content,
            based_on=json.dumps(based_on, ensure_ascii=False),
        )
        db.add(saved)
        db.commit()
    except Exception:
        db.rollback()

    return ProposalResponse(content=content, based_on=based_on)


@router.post("/generate-outline", response_model=ProposalOutlineResponse)
def generate_outline_endpoint(
    req: ProposalOutlineRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """1단계: 제안서 목차·구성 초안 생성."""
    dept = db.query(Department).filter(Department.id == req.department_id).first()
    if not dept:
        raise HTTPException(status_code=404, detail="부서를 찾을 수 없습니다.")

    check_dept_access(req.department_id, current_user)

    template_text = ""
    tpl_doc_id = rag_service.get_template_doc_id(req.department_id)
    if tpl_doc_id:
        template_text = rag_service.get_doc_chunks_ordered(req.department_id, tpl_doc_id, max_chars=3000)
    else:
        top_doc_id = rag_service.get_top_proposal_doc_id(req.department_id, f"{req.title} {req.requirements}")
        if top_doc_id:
            template_text = rag_service.get_doc_chunks_ordered(req.department_id, top_doc_id, max_chars=3000)

    try:
        outline = llm_service.generate_outline(
            title=req.title,
            requirements=req.requirements,
            department_name=dept.name,
            company_name=dept.company.name,
            template_text=template_text,
            company_background=req.company_background,
        )
    except ValueError as e:
        raise HTTPException(status_code=500, detail=str(e))

    return ProposalOutlineResponse(outline=outline)


@router.post("/regenerate-section", response_model=RegenerateSectionResponse)
def regenerate_section_endpoint(
    req: RegenerateSectionRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """특정 섹션을 재생성."""
    dept = db.query(Department).filter(Department.id == req.department_id).first()
    if not dept:
        raise HTTPException(status_code=404, detail="부서를 찾을 수 없습니다.")

    check_dept_access(req.department_id, current_user)

    # 표준 문구 라이브러리 로드
    all_doc_ids = rag_service.get_all_proposal_doc_ids(req.department_id)
    standard_library: list[dict] = []
    for did in all_doc_ids:
        doc_row = db.query(Document).filter(Document.id == did).first()
        fname = doc_row.original_filename if doc_row else f"제안서_{did}"
        content_text = rag_service.get_doc_chunks_ordered(req.department_id, did, max_chars=8000)
        if content_text.strip():
            standard_library.append({"filename": fname, "content": content_text})

    try:
        content = llm_service.regenerate_section(
            section_title=req.section_title,
            section_content=req.section_content,
            full_requirements=req.full_requirements,
            department_name=dept.name,
            company_name=dept.company.name,
            instruction=req.instruction or "",
            standard_library=standard_library,
        )
    except ValueError as e:
        raise HTTPException(status_code=500, detail=str(e))

    return RegenerateSectionResponse(content=content)


@router.post("/save", response_model=SavedProposalResponse)
def save_proposal_manual(
    req: SaveProposalRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """현재 열려있는 제안서를 수동으로 저장합니다."""
    check_dept_access(req.department_id, current_user)
    saved = SavedProposal(
        department_id=req.department_id,
        user_id=current_user.id,
        title=req.title,
        content=req.content,
        based_on=json.dumps(req.based_on, ensure_ascii=False),
    )
    db.add(saved)
    db.commit()
    db.refresh(saved)
    return saved


@router.get("/saved", response_model=list[SavedProposalResponse])
def list_saved_proposals(
    department_id: int = None,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """저장된 제안서 목록 조회."""
    q = db.query(SavedProposal)
    if current_user.role != "super_admin":
        q = q.filter(SavedProposal.department_id == current_user.department_id)
    elif department_id:
        q = q.filter(SavedProposal.department_id == department_id)
    return q.order_by(SavedProposal.created_at.desc()).all()


@router.delete("/saved/{proposal_id}")
def delete_saved_proposal(
    proposal_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """저장된 제안서 삭제."""
    proposal = db.query(SavedProposal).filter(SavedProposal.id == proposal_id).first()
    if not proposal:
        raise HTTPException(status_code=404, detail="제안서를 찾을 수 없습니다.")
    if current_user.role not in ("super_admin", "dept_admin"):
        raise HTTPException(status_code=403, detail="삭제 권한이 없습니다.")
    db.delete(proposal)
    db.commit()
    return {"message": "삭제되었습니다."}


@router.post("/parse-sections", response_model=ParseSectionsResponse)
def parse_sections(
    req: ParseSectionsRequest,
    current_user: User = Depends(get_current_user),
):
    """목차 텍스트를 섹션 리스트로 파싱합니다 (LLM 호출 없음)."""
    raw = _parse_outline_sections(req.outline)
    return ParseSectionsResponse(sections=[ParsedSection(**s) for s in raw])


@router.post("/generate-section", response_model=GenerateOneSectionResponse)
def generate_one_section(
    req: GenerateOneSectionRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """단일 섹션 내용을 생성합니다 (프론트엔드 진행률 표시용)."""
    check_dept_access(req.department_id, current_user)

    dept = db.query(Department).filter(Department.id == req.department_id).first()
    if not dept:
        raise HTTPException(status_code=404, detail="부서를 찾을 수 없습니다.")

    # 템플릿 로드
    template_text = ""
    template_filename = ""
    tpl_doc_id = rag_service.get_template_doc_id(req.department_id)
    if tpl_doc_id:
        template_text = rag_service.get_doc_chunks_ordered(req.department_id, tpl_doc_id)
        doc_row = db.query(Document).filter(Document.id == tpl_doc_id).first()
        if doc_row:
            template_filename = doc_row.original_filename
    else:
        top_doc_id = rag_service.get_top_proposal_doc_id(req.department_id, f"{req.title} {req.requirements}")
        if top_doc_id:
            template_text = rag_service.get_doc_chunks_ordered(req.department_id, top_doc_id)
            doc_row = db.query(Document).filter(Document.id == top_doc_id).first()
            if doc_row:
                template_filename = doc_row.original_filename

    # 표준 문구 라이브러리
    all_doc_ids = rag_service.get_all_proposal_doc_ids(req.department_id)
    standard_library: list[dict] = []
    for did in all_doc_ids:
        doc_row = db.query(Document).filter(Document.id == did).first()
        fname = doc_row.original_filename if doc_row else f"제안서_{did}"
        content_text = rag_service.get_doc_chunks_ordered(req.department_id, did, max_chars=20000)
        if content_text.strip():
            standard_library.append({"filename": fname, "content": content_text})

    # 구조화 요건 병합
    structured_parts = []
    if req.client_name:   structured_parts.append(f"고객사: {req.client_name}")
    if req.space_type:    structured_parts.append(f"공간 유형: {req.space_type}")
    if req.area_size:     structured_parts.append(f"면적/규모: {req.area_size}")
    if req.budget_range:  structured_parts.append(f"예산: {req.budget_range}")
    full_requirements = req.requirements
    if structured_parts:
        full_requirements = "[프로젝트 기본 정보]\n" + "\n".join(structured_parts) + "\n\n[요구사항]\n" + req.requirements

    try:
        content = generate_section_content(
            section_title=req.section_title,
            section_description=req.section_description,
            full_outline=req.outline,
            title=req.title,
            requirements=full_requirements,
            department_name=dept.name,
            company_name=dept.company.name,
            template_text=template_text,
            template_filename=template_filename,
            standard_library=standard_library,
            company_background=req.company_background,
        )
    except ValueError as e:
        raise HTTPException(status_code=500, detail=str(e))

    return GenerateOneSectionResponse(content=content)


@router.post("/to-pptx")
def generate_pptx(
    req: PptxRequest,
    current_user: User = Depends(get_current_user),
):
    """제안서 텍스트를 PPTX 파일로 변환하여 반환합니다."""
    template_bytes = _load_template_bytes(req.department_id) if req.department_id else None
    try:
        pptx_bytes = proposal_to_pptx(
            content=req.content,
            title=req.title,
            company_name=req.company_name,
            dept_name=req.dept_name,
            template_bytes=template_bytes,
        )
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"PPTX 생성 실패: {str(e)}")

    safe_title = req.title.replace("/", "-").replace("\\", "-")[:50]
    encoded = urllib.parse.quote(safe_title + ".pptx")
    return Response(
        content=pptx_bytes,
        media_type="application/vnd.openxmlformats-officedocument.presentationml.presentation",
        headers={"Content-Disposition": f"attachment; filename=\"proposal.pptx\"; filename*=UTF-8''{encoded}"},
    )
