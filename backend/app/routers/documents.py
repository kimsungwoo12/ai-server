import mimetypes
import os
from fastapi import APIRouter, Depends, HTTPException, Query, UploadFile, File, Form
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session
from typing import List

from ..database import get_db, SessionLocal
from typing import Optional
from ..models import Document, Department, User, ManualNote, SharedDocument
from ..schemas import DocumentResponse, ManualNoteCreate, ManualNoteResponse, SharedDocumentResponse
from ..services import document_service, rag_service
from ..auth import get_current_user, require_admin, check_dept_access, decode_token

# 수정 노트의 ChromaDB doc_id 오프셋 (일반 문서 ID와 충돌 방지)
_NOTE_DOC_ID_OFFSET = 1_000_000
from ..config import settings


def _template_pptx_path(department_id: int) -> str:
    tdir = os.path.join(settings.CHROMA_PATH, "templates")
    os.makedirs(tdir, exist_ok=True)
    return os.path.join(tdir, f"dept_{department_id}_template.pptx")

router = APIRouter(prefix="/api/documents", tags=["documents"])


@router.get("/", response_model=List[DocumentResponse])
def list_documents(
    department_id: int = None,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    q = db.query(Document)
    if current_user.role != "super_admin":
        # 자신의 부서 문서만
        q = q.filter(Document.department_id == current_user.department_id)
    elif department_id:
        q = q.filter(Document.department_id == department_id)
    return q.order_by(Document.created_at.desc()).all()


@router.post("/upload", response_model=DocumentResponse)
async def upload_document(
    department_id: int = Form(...),
    doc_type: str = Form("other"),
    file: UploadFile = File(...),
    current_user: User = Depends(require_admin),
):
    check_dept_access(department_id, current_user)

    ext = os.path.splitext(file.filename)[1].lower().lstrip(".")
    if ext not in document_service.ALLOWED_EXTENSIONS:
        raise HTTPException(
            status_code=400,
            detail=f"지원하지 않는 파일 형식: {', '.join(document_service.ALLOWED_EXTENSIONS)}",
        )

    db = SessionLocal()
    try:
        if not db.query(Department).filter(Department.id == department_id).first():
            raise HTTPException(status_code=404, detail="부서를 찾을 수 없습니다.")

        content = await file.read()

        # 제안서 양식(template) PPTX는 별도 파일로 저장 (PPTX 생성 시 베이스로 사용)
        if doc_type == "template" and ext == "pptx":
            tpath = _template_pptx_path(department_id)
            with open(tpath, "wb") as tf:
                tf.write(content)

        file_path, file_type = document_service.save_file(content, file.filename, department_id)
        text = document_service.extract_text(file_path, file_type)
        chunks = document_service.chunk_text(text)

        db_doc = Document(
            department_id=department_id,
            filename=os.path.basename(file_path),
            original_filename=file.filename,
            file_type=file_type,
            doc_type=doc_type,
            file_path=file_path,
            chunk_count=len(chunks),
        )
        db.add(db_doc)
        db.commit()
        db.refresh(db_doc)

        if chunks:
            rag_service.add_document(
                department_id=department_id,
                doc_id=db_doc.id,
                chunks=chunks,
                metadata={
                    "doc_id": db_doc.id,
                    "doc_type": doc_type,
                    "original_filename": file.filename,
                    "department_id": department_id,
                },
            )
        return db_doc
    finally:
        db.close()


@router.post("/{document_id}/reprocess", response_model=DocumentResponse)
def reprocess_document(
    document_id: int,
    current_user: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    doc = db.query(Document).filter(Document.id == document_id).first()
    if not doc:
        raise HTTPException(status_code=404, detail="문서를 찾을 수 없습니다.")
    check_dept_access(doc.department_id, current_user)

    text = document_service.extract_text(doc.file_path, doc.file_type)
    chunks = document_service.chunk_text(text)

    rag_service.delete_document(doc.department_id, doc.id)
    if chunks:
        rag_service.add_document(
            department_id=doc.department_id,
            doc_id=doc.id,
            chunks=chunks,
            metadata={
                "doc_id": doc.id,
                "doc_type": doc.doc_type,
                "original_filename": doc.original_filename,
                "department_id": doc.department_id,
            },
        )

    doc.chunk_count = len(chunks)
    db.commit()
    db.refresh(doc)
    return doc


@router.post("/reprocess-all")
def reprocess_all_documents(
    department_id: int = Form(...),
    current_user: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    """부서 내 모든 문서를 재추출·재색인 (임베딩 모델 변경 후 필수 실행)"""
    check_dept_access(department_id, current_user)

    # 기존 벡터 컬렉션 전체 삭제 (새 모델로 새로 만들기 위해)
    rag_service.clear_department_collection(department_id)

    docs = db.query(Document).filter(Document.department_id == department_id).all()
    success, failed = 0, 0
    for doc in docs:
        try:
            text = document_service.extract_text(doc.file_path, doc.file_type)
            chunks = document_service.chunk_text(text)
            if chunks:
                rag_service.add_document(
                    department_id=department_id,
                    doc_id=doc.id,
                    chunks=chunks,
                    metadata={
                        "doc_id": doc.id,
                        "doc_type": doc.doc_type,
                        "original_filename": doc.original_filename,
                        "department_id": department_id,
                    },
                )
            doc.chunk_count = len(chunks)
            db.commit()
            success += 1
            print(f"[reprocess-all] {doc.original_filename}: {len(chunks)}청크")
        except Exception as e:
            failed += 1
            print(f"[reprocess-all] 실패 {doc.original_filename}: {e}")

    return {"success": success, "failed": failed, "total": len(docs)}


# ── 공통 문서 API ─────────────────────────────────────────

@router.get("/shared", response_model=List[SharedDocumentResponse])
def list_shared_documents(
    company_id: Optional[int] = None,   # None = 전 관계사 공통만
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    q = db.query(SharedDocument)
    if company_id is not None:
        q = q.filter(SharedDocument.company_id == company_id)
    else:
        q = q.filter(SharedDocument.company_id == None)  # noqa: E711
    return q.order_by(SharedDocument.created_at.desc()).all()


@router.post("/shared/upload", response_model=SharedDocumentResponse)
async def upload_shared_document(
    company_id: Optional[int] = Form(None),   # None = 전 관계사 공통
    doc_type: str = Form("manual"),
    file: UploadFile = File(...),
    current_user: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    # 회사 공통: dept_admin은 자신의 회사만
    if current_user.role != "super_admin":
        dept = db.query(Department).filter(Department.id == current_user.department_id).first()
        co_id = dept.company_id if dept else None
        if company_id is None or (co_id is not None and company_id != co_id):
            raise HTTPException(status_code=403, detail="권한이 없습니다.")

    ext = os.path.splitext(file.filename)[1].lower().lstrip(".")
    if ext not in document_service.ALLOWED_EXTENSIONS:
        raise HTTPException(status_code=400, detail=f"지원하지 않는 파일 형식")

    content = await file.read()
    # shared 파일은 별도 폴더에 저장
    shared_dir = os.path.join(settings.UPLOAD_PATH, "shared")
    os.makedirs(shared_dir, exist_ok=True)
    import uuid
    unique_name = f"shared_{uuid.uuid4().hex}.{ext}"
    file_path = os.path.join(shared_dir, unique_name)
    with open(file_path, "wb") as f_out:
        f_out.write(content)

    text = document_service.extract_text(file_path, ext)
    chunks = document_service.chunk_text(text)

    shared_doc = SharedDocument(
        company_id=company_id,
        filename=unique_name,
        original_filename=file.filename,
        file_type=ext,
        doc_type=doc_type,
        file_path=file_path,
        chunk_count=len(chunks),
    )
    db.add(shared_doc)
    db.commit()
    db.refresh(shared_doc)

    if chunks:
        rag_service.add_shared_document(
            company_id=company_id,
            doc_id=shared_doc.id,
            chunks=chunks,
            metadata={
                "doc_id": shared_doc.id,
                "doc_type": doc_type,
                "original_filename": file.filename,
                "company_id": company_id if company_id is not None else -1,
                "shared": True,
            },
        )
    return shared_doc


@router.post("/shared/{doc_id}/reprocess", response_model=SharedDocumentResponse)
def reprocess_shared_document(
    doc_id: int,
    current_user: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    doc = db.query(SharedDocument).filter(SharedDocument.id == doc_id).first()
    if not doc:
        raise HTTPException(status_code=404, detail="공통 문서를 찾을 수 없습니다.")
    if current_user.role != "super_admin":
        dept = db.query(Department).filter(Department.id == current_user.department_id).first()
        if not dept or doc.company_id != dept.company_id:
            raise HTTPException(status_code=403, detail="권한이 없습니다.")

    text = document_service.extract_text(doc.file_path, doc.file_type)
    chunks = document_service.chunk_text(text)
    rag_service.delete_shared_document(doc.company_id, doc.id)
    if chunks:
        rag_service.add_shared_document(
            company_id=doc.company_id,
            doc_id=doc.id,
            chunks=chunks,
            metadata={
                "doc_id": doc.id,
                "doc_type": doc.doc_type,
                "original_filename": doc.original_filename,
                "company_id": doc.company_id if doc.company_id is not None else -1,
                "shared": True,
            },
        )
    doc.chunk_count = len(chunks)
    db.commit()
    db.refresh(doc)
    return doc


@router.get("/shared/{doc_id}/content")
def get_shared_document_content(
    doc_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    doc = db.query(SharedDocument).filter(SharedDocument.id == doc_id).first()
    if not doc:
        raise HTTPException(status_code=404, detail="공통 문서를 찾을 수 없습니다.")
    text = rag_service.get_shared_doc_chunks_ordered(doc.company_id, doc.id)
    return {
        "content": text or "(추출된 텍스트가 없습니다. 재처리를 시도해 보세요.)",
        "filename": doc.original_filename,
        "chunk_count": doc.chunk_count,
    }


@router.get("/shared/{doc_id}/file")
def download_shared_document_file(
    doc_id: int,
    token: str = Query(...),
    db: Session = Depends(get_db),
):
    """공통 문서 원본 파일 직접 서빙 (브라우저에서 바로 열기). token은 쿼리 파라미터로 전달."""
    payload = decode_token(token)
    if not payload:
        raise HTTPException(status_code=401, detail="유효하지 않은 토큰입니다.")
    from ..models import User as _User
    user = db.query(_User).filter(_User.id == int(payload.get("sub", 0))).first()
    if not user or not user.is_active:
        raise HTTPException(status_code=401, detail="유효하지 않은 계정입니다.")

    doc = db.query(SharedDocument).filter(SharedDocument.id == doc_id).first()
    if not doc:
        raise HTTPException(status_code=404, detail="공통 문서를 찾을 수 없습니다.")

    if not os.path.exists(doc.file_path):
        raise HTTPException(status_code=404, detail="파일이 서버에 존재하지 않습니다.")

    mime_type, _ = mimetypes.guess_type(doc.original_filename)
    return FileResponse(
        path=doc.file_path,
        filename=doc.original_filename,
        media_type=mime_type or "application/octet-stream",
    )


@router.delete("/shared/{doc_id}")
def delete_shared_document(
    doc_id: int,
    current_user: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    doc = db.query(SharedDocument).filter(SharedDocument.id == doc_id).first()
    if not doc:
        raise HTTPException(status_code=404, detail="공통 문서를 찾을 수 없습니다.")
    if current_user.role != "super_admin":
        dept = db.query(Department).filter(Department.id == current_user.department_id).first()
        if not dept or doc.company_id != dept.company_id:
            raise HTTPException(status_code=403, detail="권한이 없습니다.")
    rag_service.delete_shared_document(doc.company_id, doc.id)
    if os.path.exists(doc.file_path):
        os.remove(doc.file_path)
    db.delete(doc)
    db.commit()
    return {"ok": True}


@router.get("/{document_id}/content")
def get_document_content(
    document_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """문서의 추출된 텍스트 미리보기 (ChromaDB 청크 순서대로 반환)"""
    doc = db.query(Document).filter(Document.id == document_id).first()
    if not doc:
        raise HTTPException(status_code=404, detail="문서를 찾을 수 없습니다.")
    check_dept_access(doc.department_id, current_user)
    text = rag_service.get_doc_chunks_ordered(doc.department_id, doc.id, max_chars=60000)
    return {
        "content": text or "(추출된 텍스트가 없습니다. 재처리를 시도해 보세요.)",
        "filename": doc.original_filename,
        "chunk_count": doc.chunk_count,
    }


@router.get("/{document_id}/file")
def download_document_file(
    document_id: int,
    token: str = Query(...),
    db: Session = Depends(get_db),
):
    """원본 파일 직접 서빙 (브라우저에서 바로 열기). token은 쿼리 파라미터로 전달."""
    # 쿼리 파라미터 토큰 수동 검증
    payload = decode_token(token)
    if not payload:
        raise HTTPException(status_code=401, detail="유효하지 않은 토큰입니다.")
    from ..models import User as _User
    user = db.query(_User).filter(_User.id == int(payload.get("sub", 0))).first()
    if not user or not user.is_active:
        raise HTTPException(status_code=401, detail="유효하지 않은 계정입니다.")

    doc = db.query(Document).filter(Document.id == document_id).first()
    if not doc:
        raise HTTPException(status_code=404, detail="문서를 찾을 수 없습니다.")
    check_dept_access(doc.department_id, user)

    if not os.path.exists(doc.file_path):
        raise HTTPException(status_code=404, detail="파일이 서버에 존재하지 않습니다.")

    mime_type, _ = mimetypes.guess_type(doc.original_filename)
    return FileResponse(
        path=doc.file_path,
        filename=doc.original_filename,
        media_type=mime_type or "application/octet-stream",
    )


# ── 수정 노트 API ─────────────────────────────────────────

@router.get("/notes", response_model=List[ManualNoteResponse])
def list_notes(
    department_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    check_dept_access(department_id, current_user)
    return (
        db.query(ManualNote)
        .filter(ManualNote.department_id == department_id)
        .order_by(ManualNote.created_at.desc())
        .all()
    )


@router.post("/notes", response_model=ManualNoteResponse)
def create_note(
    body: ManualNoteCreate,
    current_user: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    check_dept_access(body.department_id, current_user)
    note = ManualNote(
        department_id=body.department_id,
        topic=body.topic,
        content=body.content,
        created_by=current_user.id,
    )
    db.add(note)
    db.commit()
    db.refresh(note)

    # ChromaDB에 색인 (doc_type="note", 오프셋 적용)
    chroma_id = note.id + _NOTE_DOC_ID_OFFSET
    chunk_text = f"[수정 노트] {note.topic}\n{note.content}"
    rag_service.add_document(
        department_id=body.department_id,
        doc_id=chroma_id,
        chunks=[chunk_text],
        metadata={
            "doc_id": chroma_id,
            "doc_type": "note",
            "original_filename": f"수정노트: {note.topic}",
            "department_id": body.department_id,
            "note_id": note.id,
        },
    )
    return note


@router.delete("/notes/{note_id}")
def delete_note(
    note_id: int,
    current_user: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    note = db.query(ManualNote).filter(ManualNote.id == note_id).first()
    if not note:
        raise HTTPException(status_code=404, detail="노트를 찾을 수 없습니다.")
    check_dept_access(note.department_id, current_user)
    rag_service.delete_document(note.department_id, note.id + _NOTE_DOC_ID_OFFSET)
    db.delete(note)
    db.commit()
    return {"ok": True}


@router.delete("/{document_id}")
def delete_document(
    document_id: int,
    current_user: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    doc = db.query(Document).filter(Document.id == document_id).first()
    if not doc:
        raise HTTPException(status_code=404, detail="문서를 찾을 수 없습니다.")

    check_dept_access(doc.department_id, current_user)
    rag_service.delete_document(doc.department_id, doc.id)
    if os.path.exists(doc.file_path):
        os.remove(doc.file_path)
    # 제안서 양식 파일도 함께 삭제
    if doc.doc_type == "template":
        tpath = _template_pptx_path(doc.department_id)
        if os.path.exists(tpath):
            os.remove(tpath)
    db.delete(doc)
    db.commit()
    return {"message": "삭제되었습니다."}
