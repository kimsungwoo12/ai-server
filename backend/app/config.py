from pydantic_settings import BaseSettings
from pathlib import Path

PROJECT_ROOT = Path(__file__).parent.parent.parent


class Settings(BaseSettings):
    ANTHROPIC_API_KEY: str = ""
    TAVILY_API_KEY: str = ""
    DATABASE_URL: str = f"sqlite:///{PROJECT_ROOT}/data/ai_server.db"
    CHROMA_PATH: str = str(PROJECT_ROOT / "data" / "chroma_db")
    UPLOAD_PATH: str = str(PROJECT_ROOT / "data" / "uploads")

    SECRET_KEY: str = "change-this-to-a-very-long-random-secret-key-in-production"
    ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 0  # 미사용 — 토큰 무기한 (계정 삭제 시 자동 무효화)

    # 가구 카탈로그 설정
    NAS_BASE: str = "//150.4.1.147/pb팀"
    NAS_IMAGE_DIR: str = "5)카탈로그/이미지"  # NAS_BASE 하위 이미지 루트
    CATALOG_TEMPLATE_PPTX: str = str(PROJECT_ROOT / "data" / "templates" / "proposal_template_furniture.pptx")
    CATALOG_PROPOSALS_DIR: str = str(PROJECT_ROOT / "data" / "catalog_proposals")
    CATALOG_EXCEL_PATH: str = "//150.4.1.147/ad팀/04 우피아 자료/03 카탈로그/★E-카탈로그/1111(최종_인쇄)/우피아_제품카탈로그_정리.xlsx"

    # 견적서 설정
    QUOTE_TEMPLATE_XLSX: str = str(PROJECT_ROOT / "data" / "templates" / "quote_template.xlsx")
    QUOTE_PROPOSALS_DIR: str = str(PROJECT_ROOT / "data" / "quote_proposals")
    QUOTE_PRICE_DIR: str = "5)카탈로그/카다로그 단가표"  # NAS_BASE 하위 단가표 폴더

    model_config = {"env_file": str(PROJECT_ROOT / "backend" / ".env")}


settings = Settings()
