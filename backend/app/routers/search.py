from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session
from sqlalchemy import or_

from ..database import get_db
from ..models import Document, ChatHistory, ChatSession, SavedProposal, User
from ..services import rag_service
from ..auth import get_current_user, check_dept_access

router = APIRouter(prefix="/api/search", tags=["search"])


def _extract_snippet(text: str, keyword: str, radius: int = 120) -> str:
    """키워드 주변 텍스트를 추출해서 스니펫 생성"""
    lower = text.lower()
    kw_lower = keyword.lower()
    idx = lower.find(kw_lower)
    if idx < 0:
        return text[: radius * 2]
    start = max(0, idx - radius)
    end = min(len(text), idx + len(keyword) + radius)
    prefix = "..." if start > 0 else ""
    suffix = "..." if end < len(text) else ""
    return prefix + text[start:end] + suffix


@router.get("/")
def search(
    q: str = Query(..., min_length=1, max_length=200),
    department_id: int = Query(...),
    type: str = Query("all"),  # all | doc | chat | proposal
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    check_dept_access(department_id, current_user)

    q = q.strip()
    results: dict = {"docs": [], "chats": [], "proposals": []}

    # ── 문서 검색 (ChromaDB 의미 기반) ──────────────────────────
    if type in ("all", "doc"):
        rag_hits = rag_service.search(department_id=department_id, query=q, n_results=10)
        seen_doc_ids: set = set()
        for hit in rag_hits:
            doc_id = hit["metadata"].get("doc_id")
            if doc_id is None or doc_id in seen_doc_ids:
                continue
            seen_doc_ids.add(doc_id)
            doc = db.query(Document).filter(Document.id == doc_id).first()
            if doc:
                results["docs"].append({
                    "id": doc.id,
                    "filename": doc.original_filename,
                    "doc_type": doc.doc_type,
                    "file_type": doc.file_type,
                    "chunk_count": doc.chunk_count,
                    "created_at": doc.created_at.isoformat(),
                    "snippet": hit["content"][:280],
                })

    # ── 채팅 검색 (SQLite LIKE) ──────────────────────────────────
    if type in ("all", "chat"):
        kw = f"%{q}%"
        rows = (
            db.query(ChatHistory)
            .filter(
                ChatHistory.department_id == department_id,
                or_(
                    ChatHistory.question.ilike(kw),
                    ChatHistory.answer.ilike(kw),
                ),
            )
            .order_by(ChatHistory.created_at.desc())
            .limit(15)
            .all()
        )
        for h in rows:
            # 질문·답변 중 키워드가 있는 쪽 스니펫
            if q.lower() in h.question.lower():
                snippet = _extract_snippet(h.question, q)
            else:
                snippet = _extract_snippet(h.answer, q)

            # 세션 제목 조회
            session_title: str = h.question[:50]
            if h.session_id:
                session = db.query(ChatSession).filter(ChatSession.id == h.session_id).first()
                if session:
                    session_title = session.title

            results["chats"].append({
                "id": h.id,
                "session_id": h.session_id,
                "session_title": session_title,
                "question": h.question[:120],
                "snippet": snippet[:300],
                "created_at": h.created_at.isoformat(),
            })

    # ── 제안서 검색 (SQLite LIKE) ────────────────────────────────
    if type in ("all", "proposal"):
        kw = f"%{q}%"
        rows = (
            db.query(SavedProposal)
            .filter(
                SavedProposal.department_id == department_id,
                or_(
                    SavedProposal.title.ilike(kw),
                    SavedProposal.content.ilike(kw),
                ),
            )
            .order_by(SavedProposal.created_at.desc())
            .limit(10)
            .all()
        )
        for p in rows:
            snippet = _extract_snippet(p.content, q) if p.content else ""
            results["proposals"].append({
                "id": p.id,
                "title": p.title,
                "snippet": snippet[:300],
                "created_at": p.created_at.isoformat(),
            })

    total = len(results["docs"]) + len(results["chats"]) + len(results["proposals"])
    return {"total": total, "query": q, "results": results}
