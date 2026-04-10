import json
import os
import tempfile
from fastapi import APIRouter, Depends, HTTPException, UploadFile, File, Form
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session
from sqlalchemy import func as sqlfunc
from typing import List, Optional

from ..database import get_db
from ..models import ChatHistory, ChatSession, Department, User, ChatMode
from ..schemas import (ChatRequest, ChatResponse, ChatHistoryResponse,
                       ChatSessionCreate, ChatSessionResponse, ChatSessionRename,
                       ChatModeCreate, ChatModeUpdate, ChatModeResponse,
                       AdminSessionResponse, AdminChatMessageResponse)
from ..auth import get_current_user, check_dept_access, require_admin
from ..services import rag_service, search_service, llm_service, document_service

router = APIRouter(prefix="/api/chat", tags=["chat"])


@router.post("/", response_model=ChatResponse)
def chat(
    req: ChatRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    check_dept_access(req.department_id, current_user)

    dept = db.query(Department).filter(Department.id == req.department_id).first()
    if not dept:
        raise HTTPException(status_code=404, detail="부서를 찾을 수 없습니다.")

    # 세션 처리: 없으면 자동 생성
    session_id = req.session_id
    if session_id:
        session = db.query(ChatSession).filter(
            ChatSession.id == session_id,
            ChatSession.user_id == current_user.id,
        ).first()
        if not session:
            session_id = None

    if not session_id:
        # 첫 메시지 앞 20자로 제목 설정
        title = req.question[:30].strip() or "새 대화"
        new_session = ChatSession(
            user_id=current_user.id,
            department_id=req.department_id,
            title=title,
            service_mode="llm" if req.llm_mode else "desk",
        )
        db.add(new_session)
        db.flush()
        session_id = new_session.id
    else:
        # updated_at 갱신
        db.query(ChatSession).filter(ChatSession.id == session_id).update(
            {"updated_at": sqlfunc.now()}
        )

    # 세션 대화 히스토리 로드 (최근 6턴 → 멀티턴 컨텍스트)
    history = []
    if session_id:
        prev_msgs = (
            db.query(ChatHistory)
            .filter(ChatHistory.session_id == session_id)
            .order_by(ChatHistory.created_at.desc())
            .limit(6)
            .all()
        )
        history = [{"question": h.question, "answer": h.answer} for h in reversed(prev_msgs)]

    # ── LLM 서비스 모드: 내부 문서 없이 웹검색 + 순수 AI 대화 ──────
    if req.llm_mode:
        web_results = search_service.web_search(req.question)
        try:
            answer = llm_service.chat_llm(
                question=req.question,
                web_results=web_results,
                history=history,
            )
        except ValueError as e:
            raise HTTPException(status_code=500, detail=str(e))
        rag_results = []
    else:
        # ── 사내 AI 모드: RAG + 선택적 웹검색 ──────────────────────

        # 0순위: 수정 노트
        note_results = rag_service.search(
            department_id=req.department_id, query=req.question, n_results=3, doc_type="note"
        )
        # 공통 문서 (전 관계사 + 회사 공통)
        shared_results = rag_service.search_shared(
            company_id=dept.company_id, query=req.question, n_results=3
        )
        # 1차: 의미 기반 검색
        manual_results = rag_service.search(
            department_id=req.department_id, query=req.question, n_results=3, doc_type="manual"
        )
        general_results = rag_service.search(
            department_id=req.department_id, query=req.question, n_results=5
        )
        seen = {r["content"] for r in note_results}
        seen |= {r["content"] for r in shared_results}
        seen |= {r["content"] for r in manual_results}
        rag_results = (
            note_results + shared_results + manual_results
            + [r for r in general_results if r["content"] not in seen]
        )
        # 2차: 키워드 폴백
        if len(rag_results) < 2:
            _stop = {"을","를","이","가","은","는","의","에","와","과","로","으로",
                     "에서","에게","한테","부터","까지","보다","처럼","만큼","하고",
                     "그리고","그러나","하지만","때문에","위해","대해","관해","대한"}
            tokens = [t for t in req.question.split() if len(t) >= 2 and t not in _stop]
            if tokens:
                kw_results = rag_service.keyword_search(
                    department_id=req.department_id, keywords=tokens[:5], n_results=4
                )
                seen_content = {r["content"] for r in rag_results}
                rag_results += [r for r in kw_results if r["content"] not in seen_content]

        # 사내 AI 모드: 항상 웹검색 실행 (내부 문서 보완 + 폴백)
        web_results = search_service.web_search(req.question)

        # 채팅 모드 지시사항
        mode_instructions = None
        if req.mode_id:
            mode = db.query(ChatMode).filter(
                ChatMode.id == req.mode_id,
                ChatMode.department_id == req.department_id,
            ).first()
            if mode:
                mode_instructions = mode.instructions

        try:
            answer = llm_service.chat(
                question=req.question,
                department_name=dept.name,
                company_name=dept.company.name,
                rag_results=rag_results,
                web_results=web_results,
                mode_instructions=mode_instructions,
                history=history,
            )
        except ValueError as e:
            raise HTTPException(status_code=500, detail=str(e))

    # 관련성 임계값: L2 distance > 1.0 이면 sources 표시 제외 (cosine 유사도 < 0.5 수준)
    # 키워드 폴백 결과(distance=None)는 sources에 포함하지 않음
    _SOURCE_THRESHOLD = 1.0
    seen_doc_ids: set = set()
    internal_sources = []
    for r in rag_results:
        dist = r.get("distance")
        if dist is None or dist > _SOURCE_THRESHOLD:
            continue
        doc_id = r["metadata"].get("doc_id")
        key = doc_id if doc_id else r["metadata"].get("original_filename", "")
        if key and key not in seen_doc_ids:
            seen_doc_ids.add(key)
            internal_sources.append({
                "type": "internal",
                "filename": r["metadata"].get("original_filename", ""),
                "doc_id": doc_id,
                "doc_type": r["metadata"].get("doc_type", ""),
                "is_shared": r["metadata"].get("is_shared", False),
            })
    sources = internal_sources + [{"type": "web", "title": r["title"], "url": r["url"]} for r in web_results]

    db.add(ChatHistory(
        session_id=session_id,
        user_id=current_user.id,
        department_id=req.department_id,
        question=req.question,
        answer=answer,
        used_websearch=1 if web_results else 0,
        sources=json.dumps(sources, ensure_ascii=False),
    ))
    db.commit()

    return ChatResponse(answer=answer, sources=sources, used_websearch=bool(web_results), session_id=session_id)


@router.post("/stream")
async def chat_stream(
    req: ChatRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """실시간 스트리밍 채팅 — SSE(text/event-stream) 형식으로 응답."""
    check_dept_access(req.department_id, current_user)

    dept = db.query(Department).filter(Department.id == req.department_id).first()
    if not dept:
        raise HTTPException(status_code=404, detail="부서를 찾을 수 없습니다.")

    # 세션 처리
    session_id = req.session_id
    if session_id:
        session = db.query(ChatSession).filter(
            ChatSession.id == session_id,
            ChatSession.user_id == current_user.id,
        ).first()
        if not session:
            session_id = None

    if not session_id:
        title = req.question[:30].strip() or "새 대화"
        new_session = ChatSession(
            user_id=current_user.id,
            department_id=req.department_id,
            title=title,
            service_mode="llm" if req.llm_mode else "desk",
        )
        db.add(new_session)
        db.flush()
        session_id = new_session.id
    else:
        db.query(ChatSession).filter(ChatSession.id == session_id).update(
            {"updated_at": sqlfunc.now()}
        )

    # 세션 히스토리 로드
    history = []
    if session_id:
        prev_msgs = (
            db.query(ChatHistory)
            .filter(ChatHistory.session_id == session_id)
            .order_by(ChatHistory.created_at.desc())
            .limit(6)
            .all()
        )
        history = [{"question": h.question, "answer": h.answer} for h in reversed(prev_msgs)]

    # RAG / 웹검색
    if req.llm_mode:
        web_results = search_service.web_search(req.question)
        rag_results = []
        mode_instructions = None
    else:
        note_results = rag_service.search(
            department_id=req.department_id, query=req.question, n_results=3, doc_type="note"
        )
        shared_results = rag_service.search_shared(
            company_id=dept.company_id, query=req.question, n_results=3
        )
        manual_results = rag_service.search(
            department_id=req.department_id, query=req.question, n_results=3, doc_type="manual"
        )
        general_results = rag_service.search(
            department_id=req.department_id, query=req.question, n_results=5
        )
        seen = {r["content"] for r in note_results}
        seen |= {r["content"] for r in shared_results}
        seen |= {r["content"] for r in manual_results}
        rag_results = (
            note_results + shared_results + manual_results
            + [r for r in general_results if r["content"] not in seen]
        )
        if len(rag_results) < 2:
            _stop = {"을","를","이","가","은","는","의","에","와","과","로","으로",
                     "에서","에게","한테","부터","까지","보다","처럼","만큼","하고",
                     "그리고","그러나","하지만","때문에","위해","대해","관해","대한"}
            tokens = [t for t in req.question.split() if len(t) >= 2 and t not in _stop]
            if tokens:
                kw_results = rag_service.keyword_search(
                    department_id=req.department_id, keywords=tokens[:5], n_results=4
                )
                seen_content = {r["content"] for r in rag_results}
                rag_results += [r for r in kw_results if r["content"] not in seen_content]

        web_results = search_service.web_search(req.question)

        mode_instructions = None
        if req.mode_id:
            mode = db.query(ChatMode).filter(
                ChatMode.id == req.mode_id,
                ChatMode.department_id == req.department_id,
            ).first()
            if mode:
                mode_instructions = mode.instructions

    # sources 구성 — 관련성 임계값 필터 적용
    _SOURCE_THRESHOLD = 1.0
    seen_doc_ids: set = set()
    internal_sources = []
    for r in rag_results:
        dist = r.get("distance")
        if dist is None or dist > _SOURCE_THRESHOLD:
            continue
        doc_id = r["metadata"].get("doc_id")
        key = doc_id if doc_id else r["metadata"].get("original_filename", "")
        if key and key not in seen_doc_ids:
            seen_doc_ids.add(key)
            internal_sources.append({
                "type": "internal",
                "filename": r["metadata"].get("original_filename", ""),
                "doc_id": doc_id,
                "doc_type": r["metadata"].get("doc_type", ""),
                "is_shared": r["metadata"].get("is_shared", False),
            })
    sources = internal_sources + [{"type": "web", "title": r["title"], "url": r["url"]} for r in web_results]

    # 스트리밍에 필요한 값을 클로저로 캡처
    _session_id = session_id
    _user_id = current_user.id
    _dept_id = req.department_id
    _question = req.question
    _used_websearch = bool(web_results)
    _sources_json = json.dumps(sources, ensure_ascii=False)

    async def generate():
        full_answer_parts = []
        try:
            if req.llm_mode:
                gen = llm_service.chat_llm_stream(
                    question=_question,
                    web_results=web_results,
                    history=history,
                )
            else:
                gen = llm_service.chat_stream(
                    question=_question,
                    department_name=dept.name,
                    company_name=dept.company.name,
                    rag_results=rag_results,
                    web_results=web_results,
                    mode_instructions=mode_instructions,
                    history=history,
                )
            async for chunk in gen:
                full_answer_parts.append(chunk)
                yield f"data: {json.dumps({'type': 'delta', 'text': chunk}, ensure_ascii=False)}\n\n"
        except Exception as e:
            yield f"data: {json.dumps({'type': 'error', 'message': str(e)}, ensure_ascii=False)}\n\n"
            return

        answer_text = "".join(full_answer_parts)

        # DB 저장
        db.add(ChatHistory(
            session_id=_session_id,
            user_id=_user_id,
            department_id=_dept_id,
            question=_question,
            answer=answer_text,
            used_websearch=1 if _used_websearch else 0,
            sources=_sources_json,
        ))
        db.commit()

        yield f"data: {json.dumps({'type': 'done', 'session_id': _session_id, 'sources': sources, 'used_websearch': _used_websearch}, ensure_ascii=False)}\n\n"

    return StreamingResponse(
        generate(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
            "Connection": "keep-alive",
        },
    )


@router.post("/analyze-file", response_model=ChatResponse)
async def analyze_file(
    department_id: int = Form(...),
    question: str = Form(""),
    session_id: Optional[int] = Form(None),
    file: UploadFile = File(...),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """파일을 임시로 읽어 AI로 요약·분석·질의응답 (RAG 저장 없음)."""
    check_dept_access(department_id, current_user)
    dept = db.query(Department).filter(Department.id == department_id).first()
    if not dept:
        raise HTTPException(status_code=404, detail="부서를 찾을 수 없습니다.")

    ext = os.path.splitext(file.filename)[1].lower().lstrip(".")
    if ext not in document_service.ALLOWED_EXTENSIONS:
        raise HTTPException(status_code=400, detail=f"지원하지 않는 파일 형식: {ext}")

    content = await file.read()
    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile(suffix=f".{ext}", delete=False) as tmp:
            tmp.write(content)
            tmp_path = tmp.name
        file_text = document_service.extract_text(tmp_path, ext)
    finally:
        if tmp_path and os.path.exists(tmp_path):
            os.unlink(tmp_path)

    if not file_text.strip():
        raise HTTPException(status_code=422, detail="파일에서 텍스트를 추출할 수 없습니다. 이미지 기반 PDF는 지원하지 않습니다.")

    # 세션 처리
    cur_session_id = session_id
    if cur_session_id:
        session = db.query(ChatSession).filter(
            ChatSession.id == cur_session_id,
            ChatSession.user_id == current_user.id,
        ).first()
        if not session:
            cur_session_id = None
    if not cur_session_id:
        label = f"[파일] {file.filename[:25]}"
        new_session = ChatSession(user_id=current_user.id, department_id=department_id, title=label)
        db.add(new_session)
        db.flush()
        cur_session_id = new_session.id
    else:
        db.query(ChatSession).filter(ChatSession.id == cur_session_id).update({"updated_at": sqlfunc.now()})

    # 세션 대화 히스토리 로드
    file_history = []
    if cur_session_id:
        prev_msgs = (
            db.query(ChatHistory)
            .filter(ChatHistory.session_id == cur_session_id)
            .order_by(ChatHistory.created_at.desc())
            .limit(6)
            .all()
        )
        file_history = [{"question": h.question, "answer": h.answer} for h in reversed(prev_msgs)]

    try:
        answer = llm_service.analyze_file(
            question=question,
            filename=file.filename,
            file_text=file_text,
            department_name=dept.name,
            company_name=dept.company.name,
            history=file_history,
        )
    except ValueError as e:
        raise HTTPException(status_code=500, detail=str(e))

    q_display = question.strip() or f"[파일 요약] {file.filename}"
    sources = [{"type": "file", "filename": file.filename}]
    db.add(ChatHistory(
        session_id=cur_session_id,
        user_id=current_user.id,
        department_id=department_id,
        question=q_display,
        answer=answer,
        used_websearch=0,
        sources=json.dumps(sources, ensure_ascii=False),
    ))
    db.commit()
    return ChatResponse(answer=answer, sources=sources, used_websearch=False, session_id=cur_session_id)


@router.get("/history/{department_id}", response_model=List[ChatHistoryResponse])
def get_history(
    department_id: int,
    limit: int = 50,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    check_dept_access(department_id, current_user)
    rows = (
        db.query(ChatHistory)
        .filter(ChatHistory.department_id == department_id)
        .order_by(ChatHistory.created_at.desc())
        .limit(limit)
        .all()
    )
    return [
        ChatHistoryResponse(
            id=h.id, question=h.question, answer=h.answer,
            used_websearch=bool(h.used_websearch), created_at=h.created_at,
        )
        for h in rows
    ]


# ── 세션 API ──────────────────────────────────────────────

@router.get("/sessions", response_model=List[ChatSessionResponse])
def list_sessions(
    department_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    check_dept_access(department_id, current_user)
    sessions = (
        db.query(ChatSession)
        .filter(
            ChatSession.user_id == current_user.id,
            ChatSession.department_id == department_id,
        )
        .order_by(ChatSession.updated_at.desc())
        .limit(100)
        .all()
    )
    return sessions


@router.delete("/sessions/{session_id}")
def delete_session(
    session_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    session = db.query(ChatSession).filter(
        ChatSession.id == session_id,
        ChatSession.user_id == current_user.id,
    ).first()
    if not session:
        raise HTTPException(status_code=404, detail="세션을 찾을 수 없습니다.")
    db.delete(session)
    db.commit()
    return {"ok": True}


@router.patch("/sessions/{session_id}")
def rename_session(
    session_id: int,
    req: ChatSessionRename,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    title = req.title.strip()
    if not title:
        raise HTTPException(status_code=400, detail="제목을 입력해 주세요.")
    session = db.query(ChatSession).filter(
        ChatSession.id == session_id,
        ChatSession.user_id == current_user.id,
    ).first()
    if not session:
        raise HTTPException(status_code=404, detail="세션을 찾을 수 없습니다.")
    session.title = title
    db.commit()
    return {"ok": True}


@router.get("/sessions/{session_id}/messages", response_model=List[ChatHistoryResponse])
def get_session_messages(
    session_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    session = db.query(ChatSession).filter(
        ChatSession.id == session_id,
        ChatSession.user_id == current_user.id,
    ).first()
    if not session:
        raise HTTPException(status_code=404, detail="세션을 찾을 수 없습니다.")
    rows = (
        db.query(ChatHistory)
        .filter(ChatHistory.session_id == session_id)
        .order_by(ChatHistory.created_at.asc())
        .all()
    )
    return [
        ChatHistoryResponse(
            id=h.id, question=h.question, answer=h.answer,
            used_websearch=bool(h.used_websearch), created_at=h.created_at,
        )
        for h in rows
    ]


# ── 채팅 모드 API ──────────────────────────────────────────

@router.get("/modes", response_model=List[ChatModeResponse])
def list_modes(
    department_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    check_dept_access(department_id, current_user)
    modes = (
        db.query(ChatMode)
        .filter(ChatMode.department_id == department_id)
        .order_by(ChatMode.sort_order.asc(), ChatMode.id.asc())
        .all()
    )
    return modes


@router.post("/modes", response_model=ChatModeResponse)
def create_mode(
    req: ChatModeCreate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    check_dept_access(req.department_id, current_user)
    require_admin(current_user)
    mode = ChatMode(
        department_id=req.department_id,
        name=req.name,
        description=req.description,
        instructions=req.instructions,
        icon=req.icon or "🤖",
        sort_order=req.sort_order,
        created_by=current_user.id,
    )
    db.add(mode)
    db.commit()
    db.refresh(mode)
    return mode


@router.put("/modes/{mode_id}", response_model=ChatModeResponse)
def update_mode(
    mode_id: int,
    req: ChatModeUpdate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    mode = db.query(ChatMode).filter(ChatMode.id == mode_id).first()
    if not mode:
        raise HTTPException(status_code=404, detail="모드를 찾을 수 없습니다.")
    check_dept_access(mode.department_id, current_user)
    require_admin(current_user)
    for field, value in req.model_dump(exclude_unset=True).items():
        setattr(mode, field, value)
    db.commit()
    db.refresh(mode)
    return mode


@router.delete("/modes/{mode_id}")
def delete_mode(
    mode_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    mode = db.query(ChatMode).filter(ChatMode.id == mode_id).first()
    if not mode:
        raise HTTPException(status_code=404, detail="모드를 찾을 수 없습니다.")
    check_dept_access(mode.department_id, current_user)
    require_admin(current_user)
    db.delete(mode)
    db.commit()
    return {"ok": True}


# ── 관리자 채팅 로그 조회 ──────────────────────────────────────

@router.get("/admin/sessions", response_model=List[AdminSessionResponse])
def admin_list_sessions(
    department_id: Optional[int] = None,
    user_id: Optional[int] = None,
    page: int = 1,
    limit: int = 30,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """관리자 전용: 모든 직원의 채팅 세션 목록 조회"""
    require_admin(current_user)

    query = db.query(ChatSession)

    if current_user.role == "super_admin":
        # super_admin: 전체 조회, 부서 필터는 선택 사항
        if department_id:
            query = query.filter(ChatSession.department_id == department_id)
    else:
        # dept_admin: 자신이 담당하는 부서만 조회
        allowed = current_user.department_ids  # department_id + extra_dept_ids 합산
        if not allowed:
            return []
        if department_id and department_id in allowed:
            query = query.filter(ChatSession.department_id == department_id)
        else:
            query = query.filter(ChatSession.department_id.in_(allowed))

    if user_id:
        query = query.filter(ChatSession.user_id == user_id)

    sessions = (
        query.order_by(ChatSession.updated_at.desc())
        .offset((page - 1) * limit)
        .limit(limit)
        .all()
    )

    result = []
    for s in sessions:
        user = db.query(User).filter(User.id == s.user_id).first()
        dept = db.query(Department).filter(Department.id == s.department_id).first()
        msg_count = db.query(sqlfunc.count(ChatHistory.id)).filter(
            ChatHistory.session_id == s.id
        ).scalar() or 0
        result.append(AdminSessionResponse(
            id=s.id,
            title=s.title,
            department_id=s.department_id,
            department_name=dept.name if dept else "알수없음",
            user_id=s.user_id,
            user_display_name=user.display_name if user else "알수없음",
            message_count=msg_count,
            created_at=s.created_at,
            updated_at=s.updated_at,
        ))
    return result


@router.get("/admin/sessions/{session_id}/messages", response_model=List[AdminChatMessageResponse])
def admin_get_session_messages(
    session_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """관리자 전용: 특정 세션의 모든 메시지 조회"""
    require_admin(current_user)

    session = db.query(ChatSession).filter(ChatSession.id == session_id).first()
    if not session:
        raise HTTPException(status_code=404, detail="세션을 찾을 수 없습니다.")

    # dept_admin은 자신의 부서 세션만 열람 가능
    if current_user.role != "super_admin":
        allowed = current_user.department_ids
        if session.department_id not in allowed:
            raise HTTPException(status_code=403, detail="접근 권한이 없습니다.")

    rows = (
        db.query(ChatHistory)
        .filter(ChatHistory.session_id == session_id)
        .order_by(ChatHistory.created_at.asc())
        .all()
    )
    return [
        AdminChatMessageResponse(
            id=h.id,
            question=h.question,
            answer=h.answer,
            used_websearch=bool(h.used_websearch),
            created_at=h.created_at,
        )
        for h in rows
    ]
