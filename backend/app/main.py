from pathlib import Path
from contextlib import asynccontextmanager
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse

from .database import engine, Base, SessionLocal
from .routers import companies, departments, documents, chat, proposals, catalog, quote as quote_router
from .routers import auth as auth_router
from .routers import users as users_router
from .routers import search as search_router
from .routers import hotel_quote as hotel_quote_router
from .routers import layout as layout_router


def _seed_admin():
    """앱 최초 실행 시 기본 super_admin 계정 생성"""
    from .models import User
    from .auth import hash_password

    db = SessionLocal()
    try:
        if not db.query(User).filter(User.username == "admin").first():
            admin = User(
                username="admin",
                hashed_password=hash_password("admin123"),
                display_name="최고 관리자",
                role="super_admin",
                is_active=True,
            )
            db.add(admin)
            db.commit()
            print("=" * 50)
            print(" Default admin account created")
            print(" Username: admin")
            print(" Password: admin123")
            print(" Please change the password after first login!")
            print("=" * 50)
    finally:
        db.close()


def _migrate_db():
    """기존 DB에 누락된 컬럼/테이블을 추가 (SQLite ALTER TABLE)"""
    from sqlalchemy import text
    with engine.connect() as conn:
        # chat_sessions 테이블 생성 (없으면)
        conn.execute(text("""
            CREATE TABLE IF NOT EXISTS chat_sessions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL REFERENCES users(id),
                department_id INTEGER NOT NULL REFERENCES departments(id),
                title VARCHAR(200) NOT NULL DEFAULT '새 대화',
                created_at DATETIME DEFAULT (datetime('now')),
                updated_at DATETIME DEFAULT (datetime('now'))
            )
        """))
        # chat_histories에 session_id, user_id 컬럼 추가 (없으면)
        try:
            conn.execute(text("ALTER TABLE chat_histories ADD COLUMN session_id INTEGER REFERENCES chat_sessions(id)"))
        except Exception:
            pass
        try:
            conn.execute(text("ALTER TABLE chat_histories ADD COLUMN user_id INTEGER REFERENCES users(id)"))
        except Exception:
            pass
        try:
            conn.execute(text("ALTER TABLE chat_sessions ADD COLUMN service_mode VARCHAR(10) DEFAULT 'desk'"))
        except Exception:
            pass
        try:
            conn.execute(text("ALTER TABLE users ADD COLUMN allowed_tabs TEXT DEFAULT NULL"))
        except Exception:
            pass
        try:
            conn.execute(text("ALTER TABLE users ADD COLUMN must_change_password INTEGER DEFAULT 0"))
        except Exception:
            pass
        try:
            conn.execute(text("ALTER TABLE users ADD COLUMN extra_dept_ids TEXT DEFAULT '[]'"))
        except Exception:
            pass
        try:
            conn.execute(text("ALTER TABLE hotel_quote_saves ADD COLUMN form_data TEXT"))
        except Exception:
            pass
        try:
            conn.execute(text("ALTER TABLE hotel_quote_saves ADD COLUMN contract_status TEXT DEFAULT 'quote'"))
        except Exception:
            pass
        try:
            conn.execute(text("ALTER TABLE hotel_quote_saves ADD COLUMN approved_by VARCHAR(100) DEFAULT ''"))
        except Exception:
            pass
        conn.execute(text("""
            CREATE TABLE IF NOT EXISTS catalog_saved_proposals (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                project_title VARCHAR(200) NOT NULL,
                client_name VARCHAR(200) DEFAULT '',
                date_str VARCHAR(50) DEFAULT '',
                filename VARCHAR(300) NOT NULL,
                file_path VARCHAR(500) NOT NULL,
                created_by INTEGER REFERENCES users(id),
                created_at DATETIME DEFAULT (datetime('now'))
            )
        """))
        conn.execute(text("""
            CREATE TABLE IF NOT EXISTS quote_price_items (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                category VARCHAR(100),
                subcategory VARCHAR(100),
                code VARCHAR(50) NOT NULL UNIQUE,
                name VARCHAR(300) NOT NULL,
                spec VARCHAR(200),
                unit VARCHAR(20) DEFAULT 'EA',
                cost_price INTEGER DEFAULT 0,
                install_rate INTEGER DEFAULT 10,
                profit_rate INTEGER DEFAULT 20,
                list_price INTEGER DEFAULT 0,
                source_file VARCHAR(300),
                created_at DATETIME DEFAULT (datetime('now')),
                updated_at DATETIME DEFAULT (datetime('now'))
            )
        """))
        conn.execute(text("""
            CREATE TABLE IF NOT EXISTS quote_saved_proposals (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                project_title VARCHAR(200) NOT NULL,
                client_name VARCHAR(200) DEFAULT '',
                manager_name VARCHAR(100) DEFAULT '',
                date_str VARCHAR(50) DEFAULT '',
                filename VARCHAR(300) NOT NULL,
                file_path VARCHAR(500) NOT NULL,
                created_by INTEGER REFERENCES users(id),
                created_at DATETIME DEFAULT (datetime('now'))
            )
        """))
        conn.execute(text("""
            CREATE TABLE IF NOT EXISTS hotel_quote_saves (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                event_name VARCHAR(200) NOT NULL DEFAULT '',
                organizer VARCHAR(200) DEFAULT '',
                date_str VARCHAR(50) DEFAULT '',
                room_type VARCHAR(50) DEFAULT 'conf7',
                filename VARCHAR(300) NOT NULL,
                file_path VARCHAR(500) NOT NULL,
                created_by INTEGER REFERENCES users(id),
                created_at DATETIME DEFAULT (datetime('now'))
            )
        """))
        conn.execute(text("""
            CREATE TABLE IF NOT EXISTS layout_saves (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                project_name VARCHAR(200) NOT NULL DEFAULT '프로젝트',
                project_data TEXT NOT NULL,
                created_by INTEGER REFERENCES users(id),
                created_at DATETIME DEFAULT (datetime('now')),
                updated_at DATETIME DEFAULT (datetime('now'))
            )
        """))
        conn.execute(text("""
            CREATE TABLE IF NOT EXISTS hotel_fb_items (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                sort_order INTEGER DEFAULT 0,
                label VARCHAR(300) NOT NULL,
                price INTEGER DEFAULT 0,
                note VARCHAR(100) DEFAULT '수량 입력',
                updated_at DATETIME DEFAULT (datetime('now'))
            )
        """))
        conn.commit()


@asynccontextmanager
async def lifespan(app: FastAPI):
    Base.metadata.create_all(bind=engine)
    _migrate_db()
    _seed_admin()
    yield


app = FastAPI(title="AI 업무 어시스턴트", version="2.0.0", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(auth_router.router)
app.include_router(users_router.router)
app.include_router(companies.router)
app.include_router(departments.router)
app.include_router(documents.router)
app.include_router(chat.router)
app.include_router(proposals.router)
app.include_router(catalog.router)
app.include_router(quote_router.router)
app.include_router(search_router.router)
app.include_router(hotel_quote_router.router)
app.include_router(layout_router.router)

FRONTEND_DIR = Path(__file__).parent.parent.parent / "frontend"

if FRONTEND_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(FRONTEND_DIR)), name="static")

    @app.get("/")
    def serve_index():
        return FileResponse(str(FRONTEND_DIR / "index.html"))
