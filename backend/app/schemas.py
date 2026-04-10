from pydantic import BaseModel
from datetime import datetime
from typing import Optional, List


# ── Company ──────────────────────────────────────
class CompanyCreate(BaseModel):
    name: str
    description: Optional[str] = None


class CompanyResponse(BaseModel):
    id: int
    name: str
    description: Optional[str] = None
    created_at: datetime
    model_config = {"from_attributes": True}


# ── Department ───────────────────────────────────
class DepartmentCreate(BaseModel):
    company_id: int
    name: str
    description: Optional[str] = None


class DepartmentResponse(BaseModel):
    id: int
    company_id: int
    name: str
    description: Optional[str] = None
    created_at: datetime
    model_config = {"from_attributes": True}


# ── Document ─────────────────────────────────────
class DocumentResponse(BaseModel):
    id: int
    department_id: int
    original_filename: str
    file_type: str
    doc_type: str
    chunk_count: int
    created_at: datetime
    model_config = {"from_attributes": True}


# ── Chat ─────────────────────────────────────────
class ChatRequest(BaseModel):
    department_id: int
    question: str
    use_websearch: bool = True
    session_id: Optional[int] = None
    mode_id: Optional[int] = None   # 채팅 모드 ID (없으면 일반 채팅)
    llm_mode: bool = False          # True = ChatGPT 방식 (내부자료 없이 웹검색+AI만)


class ChatResponse(BaseModel):
    answer: str
    sources: List[dict] = []
    used_websearch: bool = False
    session_id: int = 0


class ChatHistoryResponse(BaseModel):
    id: int
    question: str
    answer: str
    used_websearch: bool
    created_at: datetime
    model_config = {"from_attributes": True}


class ChatSessionCreate(BaseModel):
    department_id: int
    title: str = "새 대화"


class ChatSessionRename(BaseModel):
    title: str


class ChatSessionResponse(BaseModel):
    id: int
    department_id: int
    title: str
    service_mode: str = "desk"
    created_at: datetime
    updated_at: datetime
    model_config = {"from_attributes": True}


class AdminSessionResponse(BaseModel):
    """관리자용: 사용자 정보 포함된 세션 목록"""
    id: int
    title: str
    department_id: int
    department_name: str
    user_id: int
    user_display_name: str
    message_count: int
    created_at: datetime
    updated_at: datetime


class AdminChatMessageResponse(BaseModel):
    """관리자용: 특정 세션의 메시지 상세"""
    id: int
    question: str
    answer: str
    used_websearch: bool
    created_at: datetime


# ── Proposal ─────────────────────────────────────
class ProposalRequest(BaseModel):
    department_id: int
    title: str
    requirements: str
    company_background: Optional[str] = None
    outline: Optional[str] = None          # 2단계 생성용 확정 목차
    client_name: Optional[str] = None      # 고객사명
    space_type: Optional[str] = None       # 공간 유형
    area_size: Optional[str] = None        # 면적/규모
    budget_range: Optional[str] = None     # 예산 범위


class ProposalResponse(BaseModel):
    content: str
    based_on: List[str] = []


# ── Auth / User ───────────────────────────────────
class LoginRequest(BaseModel):
    username: str
    password: str


class UserResponse(BaseModel):
    id: int
    username: str
    display_name: Optional[str] = None
    role: str
    department_id: Optional[int] = None
    department_ids: List[int] = []
    is_active: bool
    must_change_password: bool = False
    allowed_tabs: Optional[str] = None
    created_at: datetime
    model_config = {"from_attributes": True}


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user: UserResponse


class SuggestFieldsRequest(BaseModel):
    requirements: str


class SuggestFieldsResponse(BaseModel):
    title: str
    background: str


class ProposalOutlineRequest(BaseModel):
    department_id: int
    title: str
    requirements: str
    company_background: Optional[str] = None

class ProposalOutlineResponse(BaseModel):
    outline: str

class RegenerateSectionRequest(BaseModel):
    department_id: int
    section_title: str
    section_content: str
    full_requirements: str
    instruction: Optional[str] = None

class RegenerateSectionResponse(BaseModel):
    content: str


class SavedProposalResponse(BaseModel):
    id: int
    department_id: int
    user_id: Optional[int] = None
    title: str
    content: str
    based_on: str = "[]"
    created_at: datetime
    model_config = {"from_attributes": True}


class SaveProposalRequest(BaseModel):
    department_id: int
    title: str
    content: str
    based_on: List[str] = []


class PptxRequest(BaseModel):
    content: str
    title: str
    company_name: str = ""
    dept_name: str = ""
    department_id: Optional[int] = None


class ParseSectionsRequest(BaseModel):
    outline: str

class ParsedSection(BaseModel):
    title: str
    description: str

class ParseSectionsResponse(BaseModel):
    sections: List[ParsedSection]

class GenerateOneSectionRequest(BaseModel):
    department_id: int
    title: str
    requirements: str
    outline: str
    section_title: str
    section_description: str
    company_background: Optional[str] = None
    client_name: Optional[str] = None
    space_type: Optional[str] = None
    area_size: Optional[str] = None
    budget_range: Optional[str] = None

class GenerateOneSectionResponse(BaseModel):
    content: str


# ── 가구 카탈로그 ─────────────────────────────────
class ProductResponse(BaseModel):
    id: int
    code: str
    name: str
    series: Optional[str] = None
    category: Optional[str] = None
    subcategory: Optional[str] = None
    product_type: Optional[str] = None
    size_label: Optional[str] = None
    color_code: Optional[str] = None
    size_full: Optional[str] = None
    material: Optional[str] = None
    description: Optional[str] = None
    image_path: str
    model_config = {"from_attributes": True}

class ProductUpdate(BaseModel):
    name: Optional[str] = None
    size_full: Optional[str] = None
    material: Optional[str] = None
    description: Optional[str] = None

class ScanResultResponse(BaseModel):
    added: int
    updated: int
    total: int

class CatalogSpaceItem(BaseModel):
    code: str
    qty: int = 1
    name: Optional[str] = None       # 프론트에서 전달 (없으면 Excel/DB 폴백)
    size_full: Optional[str] = None  # 프론트에서 전달 (없으면 Excel/DB 폴백)

class CatalogSpace(BaseModel):
    space_name: str
    items: List[CatalogSpaceItem]

class CatalogPptxRequest(BaseModel):
    project_title: str
    client_name: str = ""
    date_str: str = ""


    spaces: List[CatalogSpace]


class CatalogSavedProposalResponse(BaseModel):
    id: int
    project_title: str
    client_name: str
    date_str: str
    filename: str
    created_at: datetime
    model_config = {"from_attributes": True}


class ChatModeCreate(BaseModel):
    department_id: int
    name: str
    description: Optional[str] = None
    instructions: str
    icon: Optional[str] = "🤖"
    sort_order: int = 0


class ChatModeUpdate(BaseModel):
    name: Optional[str] = None
    description: Optional[str] = None
    instructions: Optional[str] = None
    icon: Optional[str] = None
    sort_order: Optional[int] = None


class ChatModeResponse(BaseModel):
    id: int
    department_id: int
    name: str
    description: Optional[str] = None
    instructions: str
    icon: Optional[str] = None
    sort_order: int = 0
    created_at: datetime
    model_config = {"from_attributes": True}


class SharedDocumentResponse(BaseModel):
    id: int
    company_id: Optional[int] = None   # None = 전 관계사 공통
    original_filename: str
    file_type: str
    doc_type: str
    chunk_count: int
    created_at: datetime
    model_config = {"from_attributes": True}


class ManualNoteCreate(BaseModel):
    department_id: int
    topic: str
    content: str


class ManualNoteResponse(BaseModel):
    id: int
    department_id: int
    topic: str
    content: str
    created_by: Optional[int] = None
    created_at: datetime
    model_config = {"from_attributes": True}


# ── 견적서 ─────────────────────────────────────────
class QuotePriceItemResponse(BaseModel):
    id: int
    category: Optional[str] = None
    subcategory: Optional[str] = None
    code: str
    name: str
    spec: Optional[str] = None
    unit: str = "EA"
    cost_price: int = 0
    install_rate: int = 10
    profit_rate: int = 20
    list_price: int = 0
    model_config = {"from_attributes": True}


class QuotePriceItemUpdate(BaseModel):
    name: Optional[str] = None
    spec: Optional[str] = None
    unit: Optional[str] = None
    cost_price: Optional[int] = None
    install_rate: Optional[int] = None
    profit_rate: Optional[int] = None
    list_price: Optional[int] = None


class QuoteLineItem(BaseModel):
    section: str = "기본"
    space: Optional[str] = None      # 공간명 (C열)
    code: str
    name: Optional[str] = None
    spec: Optional[str] = None
    unit: str = "EA"
    qty: int = 1
    cost_price: int = 0
    install_rate: int = 8     # %  (기본 8%)
    profit_rate: int = 30     # %  (기본 30% → /0.7)
    prior_price: Optional[int] = None
    url: Optional[str] = None        # URL (L열)
    remark: Optional[str] = None


class QuoteTerms(BaseModel):
    validity_days: int = 30          # 15 | 30 | 45
    delivery_install: str = "포함"   # "포함" | "미포함"
    payment: str = "현금"            # "현금" | "카드"
    delivery_period: str = "별도 협의"  # "별도 협의" | "발주 후 4주"
    deposit: str = "30%"             # "30%" | "50%" | "100%"


class QuoteRequest(BaseModel):
    project_title: str
    client_name: str = ""
    manager_name: str = ""
    date_str: str = ""
    items: List[QuoteLineItem]
    terms: Optional[QuoteTerms] = None


class QuoteSavedResponse(BaseModel):
    id: int
    project_title: str
    client_name: str
    manager_name: str
    date_str: str
    filename: str
    created_at: datetime
    model_config = {"from_attributes": True}


class QuoteScanResult(BaseModel):
    added: int
    updated: int
    total: int
    skipped_sheets: int = 0
    files_found: int = 0
    warning: str = ""
    error: str = ""


class UserCreate(BaseModel):
    username: str
    password: str
    display_name: Optional[str] = None
    role: str = "user"           # user | dept_admin | super_admin
    department_id: Optional[int] = None      # 단일 호환용 (department_ids 없을 때 사용)
    department_ids: Optional[List[int]] = None  # 다중 부서 (우선 적용)
    allowed_tabs: Optional[str] = None       # 탭 접근 설정 (예: "chat,docs")


class UserPasswordChange(BaseModel):
    new_password: str


class UserUpdate(BaseModel):
    display_name: Optional[str] = None
    is_active: Optional[bool] = None
    allowed_tabs: Optional[str] = None
    department_ids: Optional[List[int]] = None  # 부서 목록 수정
