import json
import re
from typing import AsyncGenerator, List, Dict, Optional
from anthropic import Anthropic, AsyncAnthropic
from ..config import settings


def _get_client() -> Anthropic:
    if not settings.ANTHROPIC_API_KEY:
        raise ValueError("ANTHROPIC_API_KEY가 설정되지 않았습니다. backend/.env 파일을 확인하세요.")
    return Anthropic(api_key=settings.ANTHROPIC_API_KEY)


def _get_async_client() -> AsyncAnthropic:
    if not settings.ANTHROPIC_API_KEY:
        raise ValueError("ANTHROPIC_API_KEY가 설정되지 않았습니다. backend/.env 파일을 확인하세요.")
    return AsyncAnthropic(api_key=settings.ANTHROPIC_API_KEY)


def chat(
    question: str,
    department_name: str,
    company_name: str,
    rag_results: List[Dict],
    web_results: List[Dict],
    mode_instructions: Optional[str] = None,
    history: Optional[List[Dict]] = None,   # [{"question": str, "answer": str}, ...]
) -> str:
    context_parts = []

    if rag_results:
        context_parts.append("## 내부 문서 참고 자료")
        for i, r in enumerate(rag_results, 1):
            fname = r["metadata"].get("original_filename", "문서")
            doc_type = r["metadata"].get("doc_type", "")
            type_label = {"manual": "메뉴얼", "proposal": "제안서", "note": "수정노트"}.get(doc_type, "문서")
            context_parts.append(f"\n[{type_label} {i}: {fname}]\n{r['content']}")

    if web_results:
        context_parts.append("\n\n## 웹 검색 최신 자료")
        for i, r in enumerate(web_results, 1):
            context_parts.append(f"\n[웹 {i}: {r['title']}]\n{r['content']}")

    context = "\n".join(context_parts) if context_parts else "참고 자료 없음"

    if mode_instructions:
        system_prompt = (
            f"당신은 {company_name} {department_name} 부서의 전문 AI 어시스턴트입니다.\n"
            f"{mode_instructions}\n\n"
            "이전 대화 내용을 기억하고 문맥을 유지하며 답변하세요. "
            "사용자가 '위 내용', '앞서 말한', '그 파일' 등으로 언급하면 이전 대화를 참조하세요.\n"
            "아래 [참고 자료]에는 이미 관련 내부 문서 내용이 첨부되어 있습니다. "
            "별도 시스템·탭·도구에 접근할 필요 없이 주어진 자료만으로 답변하세요.\n"
            "[수정노트]로 표시된 항목은 관리자가 등록한 최신 수정 사항입니다. "
            "동일 주제에 대해 메뉴얼 내용과 수정노트가 모두 있을 경우, 반드시 수정노트를 우선 적용하세요."
        )
    else:
        system_prompt = (
            f"당신은 {company_name} {department_name} 부서의 전문 AI 어시스턴트입니다.\n"
            "아래 [참고 자료]에는 내부 문서와 최신 웹 검색 결과가 함께 제공됩니다.\n"
            "답변 우선순위: ① [수정노트] → ② 내부 문서(메뉴얼·제안서 등) → ③ 웹 검색 결과 → ④ 일반 지식 순으로 활용하세요.\n"
            "내부 문서가 없거나 질문과 관련이 없으면 웹 검색 결과를 기반으로 답변하세요.\n"
            "이전 대화 내용을 기억하고 문맥을 유지하며 답변하세요. "
            "사용자가 '위 내용', '앞서 말한', '그 파일', '위 제안요청서' 등으로 언급하면 반드시 이전 대화를 참조하세요.\n"
            "[수정노트]로 표시된 항목은 관리자가 등록한 최신 수정 사항이며, 메뉴얼과 충돌 시 수정노트를 우선 적용하세요.\n"
            "답변 시 출처를 표시하세요: 내부 문서 → [내부 문서], 수정노트 → [수정노트], 웹 자료 → [웹 자료], 일반 지식 → [일반 지식]."
        )

    # 이전 대화 → 멀티턴 메시지 구성 (각 답변은 컨텍스트 절약을 위해 2000자 제한)
    _MAX_HIST_ANSWER = 2000
    messages: List[Dict] = []
    for h in (history or []):
        messages.append({"role": "user", "content": h["question"]})
        answer_text = h["answer"]
        if len(answer_text) > _MAX_HIST_ANSWER:
            answer_text = answer_text[:_MAX_HIST_ANSWER] + "\n...(이하 생략)"
        messages.append({"role": "assistant", "content": answer_text})

    # 현재 질문 (RAG·웹 참고 자료 포함)
    messages.append({"role": "user", "content": f"참고 자료:\n{context}\n\n---\n질문: {question}"})

    client = _get_client()
    message = client.messages.create(
        model="claude-sonnet-4-6",
        max_tokens=4096,
        system=system_prompt,
        messages=messages,
    )
    return message.content[0].text


def chat_llm(
    question: str,
    web_results: List[Dict],
    history: Optional[List[Dict]] = None,
) -> str:
    """LLM 서비스 모드: 내부 문서 없이 ChatGPT처럼 대화 + 실시간 웹 검색 반영."""
    system_prompt = (
        "당신은 유능하고 친절한 AI 어시스턴트입니다. "
        "사용자의 질문에 자연스럽고 명확하게 한국어로 답변하세요.\n"
        "이전 대화 내용을 기억하고 문맥에 맞게 이어서 대화하세요.\n"
        "웹 검색 자료가 제공된 경우 이를 반드시 참고하여 최신 정보를 답변에 반영하세요. "
        "웹 자료 출처는 자연스럽게 언급하되, 목록 나열보다 내용 중심으로 통합해서 설명하세요.\n"
        "웹 자료가 없으면 보유한 지식으로 성실하게 답변하세요."
    )

    context = ""
    if web_results:
        lines = ["## 웹 검색 최신 자료"]
        for i, r in enumerate(web_results, 1):
            lines.append(f"\n[웹 {i}: {r['title']}]\n{r['content']}")
        context = "\n".join(lines)

    _MAX_HIST_ANSWER = 2000
    messages: List[Dict] = []
    for h in (history or []):
        messages.append({"role": "user", "content": h["question"]})
        answer_text = h["answer"]
        if len(answer_text) > _MAX_HIST_ANSWER:
            answer_text = answer_text[:_MAX_HIST_ANSWER] + "\n...(이하 생략)"
        messages.append({"role": "assistant", "content": answer_text})

    user_content = f"{context}\n\n---\n{question}" if context else question
    messages.append({"role": "user", "content": user_content})

    client = _get_client()
    message = client.messages.create(
        model="claude-sonnet-4-6",
        max_tokens=4096,
        system=system_prompt,
        messages=messages,
    )
    return message.content[0].text


async def chat_stream(
    question: str,
    department_name: str,
    company_name: str,
    rag_results: List[Dict],
    web_results: List[Dict],
    mode_instructions: Optional[str] = None,
    history: Optional[List[Dict]] = None,
) -> AsyncGenerator[str, None]:
    """chat()와 동일한 로직, 비동기 스트리밍 버전 — 텍스트 청크를 yield한다."""
    context_parts = []

    if rag_results:
        context_parts.append("## 내부 문서 참고 자료")
        for i, r in enumerate(rag_results, 1):
            fname = r["metadata"].get("original_filename", "문서")
            doc_type = r["metadata"].get("doc_type", "")
            type_label = {"manual": "메뉴얼", "proposal": "제안서", "note": "수정노트"}.get(doc_type, "문서")
            context_parts.append(f"\n[{type_label} {i}: {fname}]\n{r['content']}")

    if web_results:
        context_parts.append("\n\n## 웹 검색 최신 자료")
        for i, r in enumerate(web_results, 1):
            context_parts.append(f"\n[웹 {i}: {r['title']}]\n{r['content']}")

    context = "\n".join(context_parts) if context_parts else "참고 자료 없음"

    if mode_instructions:
        system_prompt = (
            f"당신은 {company_name} {department_name} 부서의 전문 AI 어시스턴트입니다.\n"
            f"{mode_instructions}\n\n"
            "이전 대화 내용을 기억하고 문맥을 유지하며 답변하세요. "
            "사용자가 '위 내용', '앞서 말한', '그 파일' 등으로 언급하면 이전 대화를 참조하세요.\n"
            "아래 [참고 자료]에는 이미 관련 내부 문서 내용이 첨부되어 있습니다. "
            "별도 시스템·탭·도구에 접근할 필요 없이 주어진 자료만으로 답변하세요.\n"
            "[수정노트]로 표시된 항목은 관리자가 등록한 최신 수정 사항입니다. "
            "동일 주제에 대해 메뉴얼 내용과 수정노트가 모두 있을 경우, 반드시 수정노트를 우선 적용하세요."
        )
    else:
        system_prompt = (
            f"당신은 {company_name} {department_name} 부서의 전문 AI 어시스턴트입니다.\n"
            "아래 [참고 자료]에는 내부 문서와 최신 웹 검색 결과가 함께 제공됩니다.\n"
            "답변 우선순위: ① [수정노트] → ② 내부 문서(메뉴얼·제안서 등) → ③ 웹 검색 결과 → ④ 일반 지식 순으로 활용하세요.\n"
            "내부 문서가 없거나 질문과 관련이 없으면 웹 검색 결과를 기반으로 답변하세요.\n"
            "이전 대화 내용을 기억하고 문맥을 유지하며 답변하세요. "
            "사용자가 '위 내용', '앞서 말한', '그 파일', '위 제안요청서' 등으로 언급하면 반드시 이전 대화를 참조하세요.\n"
            "[수정노트]로 표시된 항목은 관리자가 등록한 최신 수정 사항이며, 메뉴얼과 충돌 시 수정노트를 우선 적용하세요.\n"
            "답변 시 출처를 표시하세요: 내부 문서 → [내부 문서], 수정노트 → [수정노트], 웹 자료 → [웹 자료], 일반 지식 → [일반 지식]."
        )

    _MAX_HIST_ANSWER = 2000
    messages: List[Dict] = []
    for h in (history or []):
        messages.append({"role": "user", "content": h["question"]})
        answer_text = h["answer"]
        if len(answer_text) > _MAX_HIST_ANSWER:
            answer_text = answer_text[:_MAX_HIST_ANSWER] + "\n...(이하 생략)"
        messages.append({"role": "assistant", "content": answer_text})

    messages.append({"role": "user", "content": f"참고 자료:\n{context}\n\n---\n질문: {question}"})

    client = _get_async_client()
    async with client.messages.stream(
        model="claude-sonnet-4-6",
        max_tokens=4096,
        system=system_prompt,
        messages=messages,
    ) as stream:
        async for text in stream.text_stream:
            yield text


async def chat_llm_stream(
    question: str,
    web_results: List[Dict],
    history: Optional[List[Dict]] = None,
) -> AsyncGenerator[str, None]:
    """chat_llm()과 동일한 로직, 비동기 스트리밍 버전."""
    system_prompt = (
        "당신은 유능하고 친절한 AI 어시스턴트입니다. "
        "사용자의 질문에 자연스럽고 명확하게 한국어로 답변하세요.\n"
        "이전 대화 내용을 기억하고 문맥에 맞게 이어서 대화하세요.\n"
        "웹 검색 자료가 제공된 경우 이를 반드시 참고하여 최신 정보를 답변에 반영하세요. "
        "웹 자료 출처는 자연스럽게 언급하되, 목록 나열보다 내용 중심으로 통합해서 설명하세요.\n"
        "웹 자료가 없으면 보유한 지식으로 성실하게 답변하세요."
    )

    context = ""
    if web_results:
        lines = ["## 웹 검색 최신 자료"]
        for i, r in enumerate(web_results, 1):
            lines.append(f"\n[웹 {i}: {r['title']}]\n{r['content']}")
        context = "\n".join(lines)

    _MAX_HIST_ANSWER = 2000
    messages: List[Dict] = []
    for h in (history or []):
        messages.append({"role": "user", "content": h["question"]})
        answer_text = h["answer"]
        if len(answer_text) > _MAX_HIST_ANSWER:
            answer_text = answer_text[:_MAX_HIST_ANSWER] + "\n...(이하 생략)"
        messages.append({"role": "assistant", "content": answer_text})

    user_content = f"{context}\n\n---\n{question}" if context else question
    messages.append({"role": "user", "content": user_content})

    client = _get_async_client()
    async with client.messages.stream(
        model="claude-sonnet-4-6",
        max_tokens=4096,
        system=system_prompt,
        messages=messages,
    ) as stream:
        async for text in stream.text_stream:
            yield text


def analyze_file(
    question: str,
    filename: str,
    file_text: str,
    department_name: str,
    company_name: str,
    history: Optional[List[Dict]] = None,   # [{"question": str, "answer": str}, ...]
) -> str:
    """업로드된 파일 텍스트를 바탕으로 요약·분석·질의응답."""
    _MAX_CHARS = 60_000
    truncated = file_text[:_MAX_CHARS]
    truncation_note = (
        f"\n\n[파일이 길어 앞부분 {_MAX_CHARS:,}자만 분석합니다. 전체 내용이 필요하면 분할 업로드해 주세요.]"
        if len(file_text) > _MAX_CHARS else ""
    )

    system_prompt = (
        f"당신은 {company_name} {department_name} 부서의 전문 AI 어시스턴트입니다.\n"
        "업로드된 파일의 내용을 꼼꼼히 읽고, 사용자 요청에 맞게 한국어로 정확하고 유용한 답변을 제공하세요.\n"
        "이전 대화 내용을 기억하고 문맥을 유지하며 답변하세요.\n"
        "요약 요청 시: 핵심 내용·주요 결정사항·액션아이템 중심으로 구조화하세요.\n"
        "질문 요청 시: 파일 내용 근거를 명시하여 답하세요.\n"
        "정리 요청 시: 표·목록·단계 등 읽기 쉬운 형식으로 출력하세요."
    )

    current_user_msg = (
        f"[첨부 파일: {filename}]\n\n"
        f"=== 파일 내용 ===\n{truncated}{truncation_note}\n=== 파일 내용 끝 ===\n\n"
        f"요청: {question.strip() or '위 파일의 내용을 핵심 위주로 요약해 주세요.'}"
    )

    _MAX_HIST_ANSWER = 2000
    messages: List[Dict] = []
    for h in (history or []):
        messages.append({"role": "user", "content": h["question"]})
        answer_text = h["answer"]
        if len(answer_text) > _MAX_HIST_ANSWER:
            answer_text = answer_text[:_MAX_HIST_ANSWER] + "\n...(이하 생략)"
        messages.append({"role": "assistant", "content": answer_text})

    messages.append({"role": "user", "content": current_user_msg})

    client = _get_client()
    message = client.messages.create(
        model="claude-sonnet-4-6",
        max_tokens=4096,
        system=system_prompt,
        messages=messages,
    )
    return message.content[0].text


# 제안서에 포함하면 안 되는 제안요청서(RFP) 행정·법적·배경 섹션 키워드
_RFP_ADMIN_KEYWORDS = {
    # ── 행정/법적 조항 ──
    '효력', '무효', '청렴', '유의사항',
    '제출서류', '제출 서류',
    '입찰', '평가기준', '평가 기준', '선정기준', '선정 기준',
    '계약조건', '계약 조건', '비밀유지', '비밀 유지',
    '지적재산', '하자보증', '보안서약',
    '준수사항', '참가자격', '참가 자격', '결격사유',
    '과업지시', '발주기관', '문의처', '담당자',
    '제안서 작성', '제안서 제출', '제안서 평가',
    # ── RFP 배경/현황/목적 (발주처 시각의 내용) ──
    '사업 배경', '사업배경', '추진 배경', '추진배경',
    '사업의 목적', '사업 목적', '사업목적',
    '사업 개요', '사업개요',
    '이용 대상', '이용대상', '주요 이용',
    '시설 구성', '시설구성', '서비스 구성', '서비스구성',
    '주요 시설', '시설 현황', '시설현황',
    '과업 내용', '과업내용', '과업 범위', '과업범위',
    '사업의 필요', '사업 필요', '추진 필요',
    '설치 개요', '설치개요',
    '발주 개요', '발주개요',
}


def _parse_outline_sections(outline: str) -> list:
    """목차 텍스트에서 섹션별 {title, description} 리스트를 추출합니다.
    RFP 행정·법적 섹션은 자동으로 제외합니다."""
    sections = []

    # '각 섹션 구성 요약' 블록이 있으면 그 이후만 파싱
    summary_match = re.search(r'##\s*각\s*섹션\s*구성\s*요약', outline)
    if summary_match:
        parse_text = outline[summary_match.end():]
    else:
        # INDEX 섹션은 건너뛰고 그 다음 ## 섹션부터 파싱
        idx_match = re.search(r'^##\s*INDEX', outline, re.MULTILINE)
        if idx_match:
            rest = outline[idx_match.end():]
            next_sec = re.search(r'^##\s+(?!INDEX)', rest, re.MULTILINE)
            parse_text = rest[next_sec.start():] if next_sec else rest
        else:
            parse_text = outline

    pattern = re.compile(r'^#{2,3}\s+(.+)$', re.MULTILINE)
    matches = list(pattern.finditer(parse_text))
    skip_kw = {'INDEX', '목차', '구성 요약', '각 섹션'}

    for i, m in enumerate(matches):
        title_text = m.group(1).strip()
        # 메타 섹션 스킵
        if any(kw in title_text for kw in skip_kw):
            continue
        # RFP 행정/법적 섹션 스킵
        if any(kw in title_text for kw in _RFP_ADMIN_KEYWORDS):
            continue
        start = m.end()
        end = matches[i + 1].start() if i + 1 < len(matches) else len(parse_text)
        description = parse_text[start:end].strip()
        sections.append({"title": title_text, "description": description})

    return sections


def generate_section_content(
    section_title: str,
    section_description: str,
    full_outline: str,
    title: str,
    requirements: str,
    department_name: str,
    company_name: str,
    template_text: str = "",
    template_filename: str = "",
    standard_library: Optional[List[Dict]] = None,
    company_background: Optional[str] = None,
) -> str:
    """단일 섹션 내용을 생성합니다 (섹션별 순차 생성용)."""
    background_section = f"\n\n배경/회사 정보:\n{company_background}" if company_background else ""

    lib_parts = []
    if standard_library:
        for doc in standard_library:
            if doc["filename"] != template_filename:
                lib_parts.append(f"[{doc['filename']}]\n{doc['content']}")
    library_section = ""
    if lib_parts:
        library_section = "\n===== 표준 문구 라이브러리 (원문 그대로 재사용) =====\n" + "\n\n".join(lib_parts) + "\n=====\n"

    if template_text:
        system_prompt = (
            f"당신은 {company_name} {department_name} 부서의 전문 가구 제안서 작성 AI입니다.\n"
            "주어진 섹션 하나만 완성도 있게 작성하세요.\n"
            "기존 제안서 양식의 포맷·Spec 표 형식·이미지 마커 방식을 따르세요.\n"
            "표준 문구 라이브러리의 제품 특징·기능 설명은 원문 그대로 재사용하세요.\n"
            "마크다운 형식으로 출력하세요. 섹션 제목(## 또는 ###)부터 시작하세요."
        )
        fname_label = f" ({template_filename})" if template_filename else ""
        user_message = f"""제안서 제목: {title}
요구사항: {requirements}{background_section}

===== 전체 목차 (참고용 — 이 섹션이 전체 구조 어디에 속하는지 파악) =====
{full_outline}
=====

===== 지금 작성할 섹션 =====
섹션명: {section_title}
섹션 구성 요약: {section_description}
=====

===== 기존 제안서 양식{fname_label} (포맷·Spec 표 형식 참고) =====
{template_text[:3000]}
====={library_section}
위 섹션만 완성도 있게 작성하세요.
- 섹션 제목(## 또는 ###)부터 시작하세요.
- Spec 표는 마크다운 표(Item/Size/Material/Option 열)로 작성하세요.
- 이미지가 들어갈 자리마다 [이미지: 추천 설명] 마커를 삽입하세요.
- 이미지 마커가 있는 섹션에는 반드시 한국어 설명 텍스트를 함께 작성하세요.
- 표준 문구 라이브러리의 제품 특징 설명은 원문 그대로 복사하세요."""
    else:
        system_prompt = (
            f"당신은 {company_name} {department_name} 부서의 전문 가구 제안서 작성 AI입니다.\n"
            "주어진 섹션 하나만 완성도 있게 작성하세요.\n"
            "마크다운 형식으로 출력하세요. 섹션 제목(## 또는 ###)부터 시작하세요."
        )
        user_message = f"""제안서 제목: {title}
요구사항: {requirements}{background_section}

===== 전체 목차 (참고용) =====
{full_outline}
=====

===== 지금 작성할 섹션 =====
섹션명: {section_title}
섹션 구성 요약: {section_description}
====={library_section}
위 섹션만 완성도 있게 작성하세요.
- 섹션 제목(## 또는 ###)부터 시작하세요.
- Spec 표는 마크다운 표(Item/Size/Material/Option 열)로 작성하세요.
- 이미지가 들어갈 자리마다 [이미지: 추천 설명] 마커를 삽입하세요.
- 이미지 마커가 있는 섹션에는 반드시 한국어 설명 텍스트를 함께 작성하세요."""

    client = _get_client()
    message = client.messages.create(
        model="claude-sonnet-4-6",
        max_tokens=4096,
        system=system_prompt,
        messages=[{"role": "user", "content": user_message}],
    )
    return message.content[0].text


def generate_proposal(
    title: str,
    requirements: str,
    department_name: str,
    company_name: str,
    template_text: str = "",
    template_filename: str = "",
    standard_library: Optional[List[Dict]] = None,
    company_background: Optional[str] = None,
    outline: Optional[str] = None,
) -> str:
    background_section = f"\n\n## 배경/회사 정보\n{company_background}" if company_background else ""

    # 표준 문구 라이브러리 구성 (템플릿 제외 나머지 제안서)
    lib_parts = []
    if standard_library:
        for doc in standard_library:
            if doc["filename"] != template_filename:
                lib_parts.append(f"[{doc['filename']}]\n{doc['content']}")
    library_context = "\n\n".join(lib_parts)

    # 목차가 있으면 섹션별 순차 생성 (토큰 한계 우회 — 모든 섹션 완전 생성 보장)
    if outline and outline.strip():
        sections = _parse_outline_sections(outline)
        if sections:
            results = []
            for sec in sections:
                sec_content = generate_section_content(
                    section_title=sec["title"],
                    section_description=sec["description"],
                    full_outline=outline,
                    title=title,
                    requirements=requirements,
                    department_name=department_name,
                    company_name=company_name,
                    template_text=template_text,
                    template_filename=template_filename,
                    standard_library=standard_library,
                    company_background=company_background,
                )
                results.append(sec_content)
            return "\n\n".join(results)

    if template_text:
        system_prompt = (
            f"당신은 {company_name} {department_name} 부서의 전문 가구 제안서 작성 AI입니다.\n"
            "아래에 제공되는 [기존 제안서]는 우리 회사의 실제 양식이며, 이 양식을 완벽하게 따라야 합니다.\n\n"
            "반드시 지켜야 할 규칙:\n"
            "1. 섹션 제목, 목차 구조, 순서를 기존 제안서와 동일하게 사용하세요.\n"
            "2. Spec 표는 반드시 마크다운 표로 작성하고, 열 구성(Item/Size/Material/Option 등)을 기존과 동일하게 유지하세요.\n"
            "3. Alt.1 / Alt.2 형식으로 복수 대안을 제시하는 구조가 있으면 그대로 유지하세요.\n"
            "4. 제품명, 치수(W×D×H mm), 마감재(LPM, HPM, PB, MDF 등) 표기 방식을 기존과 동일하게 작성하세요.\n"
            "5. 영문 섹션명(WORKSTATION, Executive RM 등)이 있으면 영문을 그대로 사용하세요.\n"
            "6. 제품 특징 설명은 '**특징명**\\n설명문' 형식을 유지하세요.\n"
            "7. 기존 제안서에 없는 섹션(회사 소개, 재무 현황, 실적 등)을 임의로 추가하지 마세요.\n"
            "8. 마크다운 형식으로 출력하세요. 이미지 제외한 텍스트/표 구조는 완벽하게 재현하세요.\n"
            "9. 이미지가 들어가야 할 위치마다 반드시 [이미지: 추천 이미지 설명] 마커를 삽입하세요.\n"
            "   - 형식: [이미지: 짧은 설명 (권장 촬영 방향이나 내용 포함)]\n"
            "   - 예시: [이미지: 모션 데스크 전체 모습 - 앉은·선 자세 비교 / 높낮이 조절 시연 사진 권장]\n"
            "   - 기존 제안서에서 이미지가 있던 모든 위치에 마커를 넣으세요.\n"
            "10. 이미지 마커가 있는 섹션에는 반드시 한국어 설명 텍스트도 함께 작성하세요.\n"
            "    - 제품 특징, 소재, 치수, 적용 공간, 선정 이유 등 실무 담당자가 바로 활용 가능한 내용을 포함하세요.\n"
            "    - 이미지 마커만 단독으로 있는 섹션은 절대 허용되지 않습니다."
        )

        fname_label = f" ({template_filename})" if template_filename else ""
        library_section = f"""
===== 표준 문구 라이브러리 (기존 제안서들의 실제 내용 — 동일 문구는 원문 그대로 복사할 것) =====
{library_context}
====================================================
""" if library_context else ""

        outline_block = ""
        if outline:
            outline_block = f"""===== 확정된 목차 (반드시 이 구조·섹션명·순서를 그대로 따를 것) =====
{outline}
====================================================

"""
        if outline:
            user_message = f"""{outline_block}위 [확정된 목차]의 구조를 정확히 따르고, [기존 제안서 양식]의 포맷·Spec 표 형식·이미지 마커 위치·표현 방식을 참고하여 새 제안서 전체를 작성하세요.

===== 기존 제안서 양식{fname_label} (포맷·스타일·표 형식 참고용) =====
{template_text}
====================================================
{library_section}
===== 새 제안서 작성 요건 =====
제목: {title}
요구사항: {requirements}{background_section}
====================================================

작성 지침:
- [확정된 목차]의 섹션 순서와 이름을 그대로 사용하세요. 임의로 섹션을 추가하거나 삭제하지 마세요.
- [기존 제안서 양식]의 Spec 표 열 구성(Item/Size/Material/Option 등), Alt.1/Alt.2 구조, 제품 치수 표기(W×D×H mm), 마감재 표기를 그대로 따르세요.
- [표준 문구 라이브러리]의 제품 특징·기능·소재 설명은 원문 그대로 복사하세요.
- 이미지가 들어갈 자리마다 [이미지: 추천 설명] 마커를 별도 줄로 삽입하세요.
- 이미지 마커가 있는 섹션에는 반드시 한국어 설명 텍스트를 함께 작성하세요.
- 출력은 마크다운 형식으로만 작성하세요."""
        else:
            user_message = f"""아래 [기존 제안서 양식]의 구조·목차·표 형식·표현 방식·이미지 위치를 완벽하게 분석한 뒤,
정확히 동일한 양식으로 새 제안서를 작성하세요.

===== 기존 제안서 양식{fname_label} (이 구조를 그대로 따를 것) =====
{template_text}
====================================================
{library_section}
===== 새 제안서 작성 요건 =====
제목: {title}
요구사항: {requirements}{background_section}
====================================================

작성 지침:
- 기존 제안서에 있는 모든 섹션과 하위 항목을 동일하게 구성하세요.
- Spec 표의 열 헤더(Item, Size, Material, Option 등)를 그대로 사용하세요.
- Alt.1 / Alt.2 구분이 있으면 그대로 유지하세요.
- 제품 치수는 W×D×H mm 형식으로 표기하세요.
- 마감재(PB, MDF, LPM, HPM 등), 옵션 사항을 기존 양식대로 기재하세요.
- 기존에 없는 섹션(회사소개, 실적, 일정표 등)은 추가하지 마세요.

【핵심 규칙 — 표준 문구 원문 재사용】
- [표준 문구 라이브러리]에 있는 제품 특징 설명, 마감재 설명, 기능 설명은 반드시 원문 그대로 복사하세요.
- 예: "수직 전선 커버 / 전선을 다리 내부로 수납해 노출 배선을 줄이고, 간편 탈착으로 유지보수·배선 변경이 용이한 전선 커버" → 이 문장을 다르게 쓰지 마세요.
- 같은 제품·기능·소재가 새 제안서에도 등장하면, 라이브러리의 표현을 그대로 가져오세요.
- 절대로 같은 내용을 요약하거나 다르게 표현하지 마세요.

【이미지 마커 규칙】
- 기존 제안서에서 이미지가 있던 모든 자리에 [이미지: 추천 설명] 마커를 반드시 삽입하세요.
  예: [이미지: 해당 층 평면도 - 가구 배치 구역 표시 권장]
  예: [이미지: 데스크 Alt.1 전체컷 - 스크린·이동서랍 포함 구성 사진 권장]
- 이미지 마커는 별도 줄로 삽입하세요.
- 출력은 마크다운 형식으로만 작성하세요.

【반드시 지켜야 할 텍스트 규칙】
- 이미지 마커가 있는 섹션에는 반드시 한국어 설명 텍스트를 함께 작성하세요.
- 제품 특징, 적용 공간, 선정 이유, 소재·치수 설명 등 실무 내용을 포함하세요.
- 이미지 마커만 있고 설명이 없는 섹션은 허용되지 않습니다."""

    else:
        # 등록된 제안서 없을 경우 가구 제안서 기본 양식 사용
        system_prompt = (
            f"당신은 {company_name} {department_name} 부서를 위한 전문 가구 제안서 작성 AI입니다.\n"
            "전문적인 가구 제안서를 마크다운 형식으로 작성하세요.\n"
            "이미지가 들어갈 자리마다 [이미지: 추천 설명] 마커를 반드시 삽입하세요."
        )
        if outline:
            user_message = f"""===== 확정된 목차 (반드시 이 구조를 따를 것) =====
{outline}
====================================================

위 목차 구조를 그대로 따라 아래 요건으로 제안서를 작성하세요.

제목: {title}
요구사항: {requirements}{background_section}

작성 지침:
- 확정된 목차의 섹션 순서와 이름을 그대로 사용하세요.
- Spec 표는 마크다운 표(Item/Size/Material/Option 열)로 작성하세요.
- 이미지가 들어갈 자리마다 [이미지: 추천 설명] 마커를 삽입하세요.
- 이미지 마커가 있는 섹션에는 반드시 한국어 설명 텍스트를 함께 작성하세요.
- 출력은 마크다운 형식으로만 작성하세요."""
        else:
            user_message = f"""제목: {title}
요구사항: {requirements}{background_section}


아래 양식으로 작성하세요:

## INDEX
- A. Key map
- B. Design Proposal

## A. Key map
### A-1. Key plan
[이미지: 해당 공간 평면도 - 가구 배치 구역 및 동선 표시 권장]

## B. Design Proposal

### B-1. [주요 공간명]

#### Alt.1. [제품명 Alt.1]
**[공간/카테고리]**

| Item | Size | Material | Option |
|------|------|----------|--------|
| [제품명] | W×D×Hmm | PB(E0) 위 LPM 마감 | [옵션] |

**[특징 1명]**
[특징 설명]

**[특징 2명]**
[특징 설명]

[이미지: Alt.1 제품 전체컷 - 정면·측면 구성 사진 / 실제 시공 레퍼런스 이미지 권장]

#### Alt.2. [제품명 Alt.2]
**[공간/카테고리]**

| Item | Size | Material | Option |
|------|------|----------|--------|
| [제품명] | W×D×Hmm | PB(E0) 위 LPM 마감 | [옵션] |

[이미지: Alt.2 제품 전체컷 - 정면·측면 구성 사진 / 실제 시공 레퍼런스 이미지 권장]"""

    client = _get_client()
    message = client.messages.create(
        model="claude-sonnet-4-6",
        max_tokens=16000,
        system=system_prompt,
        messages=[{"role": "user", "content": user_message}],
    )
    return message.content[0].text


def suggest_proposal_fields(requirements: str) -> dict:
    """제안요청서 내용을 분석해서 제안서 제목과 배경정보를 자동 생성"""
    client = _get_client()

    # 너무 긴 경우 앞 3000자만 사용
    snippet = requirements[:3000]

    message = client.messages.create(
        model="claude-sonnet-4-6",
        max_tokens=512,
        system="당신은 제안서 작성 전문가입니다. 제안요청서 내용을 분석하여 적절한 제안서 제목과 배경 정보를 한국어로 작성합니다.",
        messages=[{
            "role": "user",
            "content": f"""다음 제안요청서 내용을 분석하고 아래 JSON 형식으로만 응답하세요. 다른 설명은 절대 포함하지 마세요.

제안요청서:
{snippet}

응답 형식:
{{
  "title": "제안서 제목 (간결하고 명확하게, 20자 이내)",
  "background": "배경 정보 (발주 기관·사업 목적·현황을 2~3문장으로 요약)"
}}"""
        }],
    )

    raw = message.content[0].text.strip()
    try:
        start, end = raw.find("{"), raw.rfind("}") + 1
        return json.loads(raw[start:end])
    except Exception:
        return {"title": "", "background": ""}


def generate_outline(
    title: str,
    requirements: str,
    department_name: str,
    company_name: str,
    template_text: str = "",
    company_background: Optional[str] = None,
) -> str:
    """제안서 목차·구성 초안을 빠르게 생성 (1단계)."""
    background_section = f"\n\n배경/회사 정보:\n{company_background}" if company_background else ""
    template_hint = f"\n\n참고 양식 구조:\n{template_text[:2000]}" if template_text else ""

    system_prompt = (
        f"당신은 {company_name} {department_name} 부서의 전문 가구 제안서 작성 AI입니다.\n\n"
        "【역할】 입력된 내용은 고객이 작성한 제안요청서(RFP)입니다. "
        "당신의 역할은 RFP에서 고객의 니즈(필요한 공간·가구·수량·특이사항)만 파악한 뒤, "
        "우리 회사가 고객에게 제출하는 '가구 제안서'의 목차를 새로 구성하는 것입니다.\n\n"
        "【절대 금지 — 목차에 넣으면 안 되는 것】\n"
        "RFP의 구조를 그대로 복사하지 마세요. 아래 유형은 전부 제외입니다:\n"
        "- 사업 배경, 추진 배경, 사업의 목적, 필요성 (발주처가 설명하는 이유)\n"
        "- 주요 이용 대상, 주요 시설 및 서비스 구성, 시설 현황 (발주처의 현황 설명)\n"
        "- 가구 설계·제작·설치 사업의 목적/개요 (RFP에서 정의한 발주 배경)\n"
        "- 과업 내용, 과업 범위 (발주처가 정한 작업 범위 설명)\n"
        "- 제안서의 효력, 무효 기준, 청렴계약, 평가기준, 제출서류, 계약조건 (행정/법적 조항)\n"
        "- 문의처, 담당자, 일정 안내 등 RFP 운영 안내 내용\n\n"
        "【포함해야 하는 것 — 우리가 제안하는 내용】\n"
        "- Key Plan: 공간 배치도, 가구 배치 계획\n"
        "- 공간별 가구 제안: 각 공간(임원실·회의실·일반사무·로비 등)에 맞는 제품 제안\n"
        "- 제품 사양(Spec 표): Item/Size/Material/Option 형식\n"
        "- Alt.1 / Alt.2: 복수 대안 제시\n"
        "- 제품 특징·기능·소재 소개\n"
        "- 레퍼런스·납품 실적·포트폴리오\n"
        "- 회사 소개\n"
        "- 납품·설치 일정 (우리의 진행 계획)\n"
        "- AS·유지보수 계획\n\n"
        "본문은 작성하지 마세요. 목차와 섹션별 1~2줄 요약만 출력하세요.\n"
        "마크다운 형식으로 출력하세요."
    )

    user_message = f"""아래 제안요청서(RFP) 내용을 읽고, 고객이 원하는 공간·가구·요구사항을 파악하세요.
그런 다음, RFP의 구조를 무시하고 우리 회사의 가구 제안서에 맞는 목차를 새로 작성하세요.

제목: {title}
[제안요청서 내용]
{requirements}{background_section}{template_hint}

목차 작성 시 체크리스트:
✓ 위 내용 중 '고객이 원하는 것'(공간, 가구 종류, 수량, 특이사항)만 추출해서 섹션에 반영
✗ RFP의 섹션명을 그대로 가져오지 말 것
✗ 발주처 시각의 내용(배경, 목적, 현황, 이용 대상 등)을 섹션으로 만들지 말 것

출력 형식:

## INDEX
- A. [섹션명]
- B. [섹션명]
(필요한 만큼 추가)

## 각 섹션 구성 요약
### A. [섹션명]
- [이 섹션에 들어갈 핵심 내용 1~2줄]

### B. [섹션명]
- [이 섹션에 들어갈 핵심 내용 1~2줄]
(각 섹션마다 동일하게)"""

    client = _get_client()
    message = client.messages.create(
        model="claude-sonnet-4-6",
        max_tokens=2000,
        system=system_prompt,
        messages=[{"role": "user", "content": user_message}],
    )
    return message.content[0].text


def regenerate_section(
    section_title: str,
    section_content: str,
    full_requirements: str,
    department_name: str,
    company_name: str,
    instruction: str = "",
    standard_library: Optional[List[Dict]] = None,
) -> str:
    """제안서의 특정 섹션을 재작성."""
    lib_text = ""
    if standard_library:
        lib_parts = [f"[{d['filename']}]\n{d['content']}" for d in standard_library]
        lib_text = "\n\n===== 표준 문구 라이브러리 (원문 그대로 재사용) =====\n" + "\n\n".join(lib_parts) + "\n====="

    instruction_text = f"\n\n추가 수정 지시: {instruction}" if instruction else ""

    system_prompt = (
        f"당신은 {company_name} {department_name} 부서의 전문 가구 제안서 작성 AI입니다.\n"
        "주어진 섹션을 더 높은 품질로 재작성하세요.\n"
        "표준 문구 라이브러리의 제품 특징·기능 설명은 원문 그대로 재사용하세요.\n"
        "마크다운 형식으로 출력하세요. 섹션 제목(## 또는 ###)부터 시작하세요."
    )

    user_message = f"""아래 제안서 섹션을 개선하여 재작성하세요.

===== 섹션명 =====
{section_title}

===== 현재 내용 =====
{section_content}

===== 전체 요구사항 =====
{full_requirements}{instruction_text}{lib_text}

위 정보를 바탕으로 해당 섹션만 완성도 있게 재작성하세요.
- Spec 표가 있다면 마크다운 표로 유지하세요.
- 이미지 마커([이미지: ...])는 적절한 위치에 유지하거나 추가하세요.
- 이미지 마커가 있는 곳에는 반드시 한국어 설명 텍스트도 작성하세요."""

    client = _get_client()
    message = client.messages.create(
        model="claude-sonnet-4-6",
        max_tokens=4096,
        system=system_prompt,
        messages=[{"role": "user", "content": user_message}],
    )
    return message.content[0].text
