import json as _json

from sqlalchemy import Column, Integer, String, DateTime, ForeignKey, Text, Boolean
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func
from .database import Base


class Company(Base):
    __tablename__ = "companies"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String(100), unique=True, nullable=False)
    description = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    departments = relationship("Department", back_populates="company", cascade="all, delete-orphan")


class Department(Base):
    __tablename__ = "departments"

    id = Column(Integer, primary_key=True, index=True)
    company_id = Column(Integer, ForeignKey("companies.id"), nullable=False)
    name = Column(String(100), nullable=False)
    description = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    company = relationship("Company", back_populates="departments")
    documents = relationship("Document", back_populates="department", cascade="all, delete-orphan")
    chat_histories = relationship("ChatHistory", back_populates="department", cascade="all, delete-orphan")
    users = relationship("User", back_populates="department")


class Document(Base):
    __tablename__ = "documents"

    id = Column(Integer, primary_key=True, index=True)
    department_id = Column(Integer, ForeignKey("departments.id"), nullable=False)
    filename = Column(String(255), nullable=False)
    original_filename = Column(String(255), nullable=False)
    file_type = Column(String(20), nullable=False)
    doc_type = Column(String(20), nullable=False, default="other")
    file_path = Column(String(500), nullable=False)
    chunk_count = Column(Integer, default=0)
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    department = relationship("Department", back_populates="documents")


class ChatSession(Base):
    __tablename__ = "chat_sessions"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    department_id = Column(Integer, ForeignKey("departments.id"), nullable=False)
    title = Column(String(200), nullable=False, default="새 대화")
    service_mode = Column(String(10), nullable=False, default="desk")  # 'desk' | 'llm'
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    messages = relationship("ChatHistory", back_populates="session", cascade="all, delete-orphan")


class ChatHistory(Base):
    __tablename__ = "chat_histories"

    id = Column(Integer, primary_key=True, index=True)
    session_id = Column(Integer, ForeignKey("chat_sessions.id"), nullable=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    department_id = Column(Integer, ForeignKey("departments.id"), nullable=False)
    question = Column(Text, nullable=False)
    answer = Column(Text, nullable=False)
    used_websearch = Column(Integer, default=0)
    sources = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    department = relationship("Department", back_populates="chat_histories")
    session = relationship("ChatSession", back_populates="messages")


class User(Base):
    __tablename__ = "users"

    id = Column(Integer, primary_key=True, index=True)
    username = Column(String(50), unique=True, nullable=False)
    hashed_password = Column(String(255), nullable=False)
    display_name = Column(String(100), nullable=True)
    # role: super_admin | dept_admin | user
    role = Column(String(20), nullable=False, default="user")
    department_id = Column(Integer, ForeignKey("departments.id"), nullable=True)  # null = super_admin
    extra_dept_ids = Column(Text, nullable=True, default="[]")  # JSON 배열: 추가 부서 ID 목록
    is_active = Column(Boolean, default=True)
    must_change_password = Column(Boolean, default=False)  # 최초 로그인 or 관리자 비번 재설정 시 True
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    created_by_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    allowed_tabs = Column(Text, nullable=True)  # null=전체, 예: "chat,docs,proposal,catalog"

    department = relationship("Department", back_populates="users")

    @property
    def department_ids(self) -> list:
        """기본 부서 + 추가 부서 ID 목록"""
        ids = []
        if self.department_id:
            ids.append(self.department_id)
        try:
            extra = _json.loads(self.extra_dept_ids or "[]")
            for i in extra:
                if isinstance(i, int) and i not in ids:
                    ids.append(i)
        except Exception:
            pass
        return ids


class Product(Base):
    """가구 카탈로그 제품 (NAS 스캔으로 자동 등록, 수동 보완 가능)"""
    __tablename__ = "products"

    id = Column(Integer, primary_key=True, index=True)
    code = Column(String(50), unique=True, index=True, nullable=False)   # DKAR12WH001
    name = Column(String(300), nullable=False)                           # ARON 데스크 직각기본형 1200
    series = Column(String(100), nullable=True)                          # ARON
    category = Column(String(100), nullable=True)                        # 워크스테이션
    subcategory = Column(String(100), nullable=True)                     # 데스크시스템
    product_type = Column(String(100), nullable=True)                    # 데스크, 체어
    size_label = Column(String(50), nullable=True)                       # 1200
    color_code = Column(String(10), nullable=True)                       # WH, BK
    image_path = Column(String(500), nullable=False)                     # NAS 상대경로
    # 수동 보완 필드
    size_full = Column(String(100), nullable=True)                       # W1200×D700×H740mm
    material = Column(String(200), nullable=True)
    description = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class CatalogSavedProposal(Base):
    """카탈로그 제안서 PPTX 저장 목록"""
    __tablename__ = "catalog_saved_proposals"

    id = Column(Integer, primary_key=True, index=True)
    project_title = Column(String(200), nullable=False)
    client_name = Column(String(200), default='')
    date_str = Column(String(50), default='')
    filename = Column(String(300), nullable=False)      # 다운로드용 표시 파일명
    file_path = Column(String(500), nullable=False)     # 서버 저장 경로
    created_by = Column(Integer, ForeignKey("users.id"), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())


class ChatMode(Base):
    """부서별 채팅 모드 — 관리자가 AI 지시사항/양식을 정의하면 사용자가 선택해서 사용"""
    __tablename__ = "chat_modes"

    id = Column(Integer, primary_key=True, index=True)
    department_id = Column(Integer, ForeignKey("departments.id"), nullable=False)
    name = Column(String(100), nullable=False)          # 표시명 (예: 회의록 작성)
    description = Column(String(300), nullable=True)    # 간단 설명
    instructions = Column(Text, nullable=False)         # AI에게 전달할 지시사항 + 양식
    icon = Column(String(10), nullable=True, default="🤖")  # 이모지 아이콘
    sort_order = Column(Integer, default=0)
    created_by = Column(Integer, ForeignKey("users.id"), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    department = relationship("Department")


class SharedDocument(Base):
    """공통 문서: company_id=None → 전 관계사 공통, company_id=X → 해당 회사 공통"""
    __tablename__ = "shared_documents"

    id = Column(Integer, primary_key=True, index=True)
    company_id = Column(Integer, ForeignKey("companies.id"), nullable=True)
    filename = Column(String(255), nullable=False)
    original_filename = Column(String(255), nullable=False)
    file_type = Column(String(20), nullable=False)
    doc_type = Column(String(20), nullable=False, default="manual")
    file_path = Column(String(500), nullable=False)
    chunk_count = Column(Integer, default=0)
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    company = relationship("Company")


class ManualNote(Base):
    """관리자가 채팅/UI로 등록한 메뉴얼 수정 노트. 원본 문서보다 우선 적용."""
    __tablename__ = "manual_notes"

    id = Column(Integer, primary_key=True, index=True)
    department_id = Column(Integer, ForeignKey("departments.id"), nullable=False)
    topic = Column(String(200), nullable=False)   # 주제/키워드 (예: "여름휴가 일수")
    content = Column(Text, nullable=False)         # 수정 내용
    created_by = Column(Integer, ForeignKey("users.id"), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())


class QuotePriceItem(Base):
    """견적 단가표 — NAS 카다로그 단가표 Excel에서 스캔"""
    __tablename__ = "quote_price_items"

    id = Column(Integer, primary_key=True, index=True)
    category = Column(String(100), nullable=True)      # 폴더명 기반 대분류
    subcategory = Column(String(100), nullable=True)   # 하위 폴더명
    code = Column(String(50), unique=True, index=True, nullable=False)
    name = Column(String(300), nullable=False)
    spec = Column(String(200), nullable=True)           # 규격
    unit = Column(String(20), default='EA')
    cost_price = Column(Integer, default=0)             # 원가 (단가)
    install_rate = Column(Integer, default=10)          # 시공비율 % (기본 10)
    profit_rate = Column(Integer, default=20)           # 이익율 % (기본 20)
    list_price = Column(Integer, default=0)             # 제출가 / 정가
    source_file = Column(String(300), nullable=True)    # 출처 Excel 파일명
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class QuoteSavedProposal(Base):
    """저장된 견적서 Excel 파일"""
    __tablename__ = "quote_saved_proposals"

    id = Column(Integer, primary_key=True, index=True)
    project_title = Column(String(200), nullable=False)
    client_name = Column(String(200), default='')
    manager_name = Column(String(100), default='')
    date_str = Column(String(50), default='')
    filename = Column(String(300), nullable=False)      # 다운로드 표시명
    file_path = Column(String(500), nullable=False)     # 서버 실제 경로
    created_by = Column(Integer, ForeignKey("users.id"), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())


class SavedProposal(Base):
    __tablename__ = "saved_proposals"

    id = Column(Integer, primary_key=True, index=True)
    department_id = Column(Integer, ForeignKey("departments.id"), nullable=False)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    title = Column(String(200), nullable=False)
    content = Column(Text, nullable=False)
    based_on = Column(Text, nullable=True, default="[]")  # JSON list
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    department = relationship("Department")
