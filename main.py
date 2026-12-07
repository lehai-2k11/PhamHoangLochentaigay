import os
import secrets
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from urllib.parse import quote

import httpx
import psycopg
from psycopg.rows import dict_row
from fastapi import FastAPI, Request, Form, UploadFile, File, HTTPException
from fastapi.responses import RedirectResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.middleware.sessions import SessionMiddleware

DATABASE_URL = os.getenv("DATABASE_URL", "")
SUPABASE_URL = os.getenv("SUPABASE_URL", "").rstrip("/")
SUPABASE_SERVICE_ROLE_KEY = os.getenv("SUPABASE_SERVICE_ROLE_KEY", "")
BUCKET = os.getenv("SUPABASE_STORAGE_BUCKET", "story-covers")
ADMIN_USERNAME = os.getenv("ADMIN_USERNAME", "admin")
ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD", "")
SECRET_KEY = os.getenv("SECRET_KEY", "")

def db():
    if not DATABASE_URL:
        raise RuntimeError("Chưa cấu hình DATABASE_URL.")
    return psycopg.connect(DATABASE_URL, row_factory=dict_row, connect_timeout=15)

def init_db():
    with db() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS stories (
                id BIGSERIAL PRIMARY KEY,
                title TEXT NOT NULL,
                description TEXT NOT NULL DEFAULT '',
                cover_url TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT 'published',
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS chapters (
                id BIGSERIAL PRIMARY KEY,
                story_id BIGINT NOT NULL REFERENCES stories(id) ON DELETE CASCADE,
                title TEXT NOT NULL,
                content TEXT NOT NULL DEFAULT '',
                chapter_order INTEGER NOT NULL DEFAULT 1,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
        """)
        conn.execute("CREATE INDEX IF NOT EXISTS chapters_story_order_idx ON chapters(story_id, chapter_order, id)")
        conn.commit()

@asynccontextmanager
async def lifespan(app: FastAPI):
    if DATABASE_URL:
        init_db()
    yield

app = FastAPI(title="PhamHoangLochentaigay", lifespan=lifespan)
if not SECRET_KEY:
    # Chỉ để trang chủ có thể khởi động trong môi trường thử; cần cấu hình SECRET_KEY khi deploy.
    SECRET_KEY = secrets.token_urlsafe(48)
app.add_middleware(SessionMiddleware, secret_key=SECRET_KEY, same_site="lax", https_only=True)
app.mount("/static", StaticFiles(directory="static"), name="static")
templates = Jinja2Templates(directory="templates")

def admin_required(request: Request):
    if not request.session.get("admin"):
        raise HTTPException(status_code=401, detail="Vui lòng đăng nhập quản trị.")

def render(request: Request, name: str, **context):
    context.update({"request": request, "is_admin": bool(request.session.get("admin"))})
    return templates.TemplateResponse(name, context)

def upload_cover(upload: UploadFile) -> str:
    if not SUPABASE_URL or not SUPABASE_SERVICE_ROLE_KEY:
        raise RuntimeError("Chưa cấu hình Supabase Storage.")
    allowed = {"image/jpeg": "jpg", "image/png": "png", "image/webp": "webp"}
    if upload.content_type not in allowed:
        raise ValueError("Ảnh bìa chỉ nhận JPG, PNG hoặc WEBP.")
    data = upload.file.read()
    if not data or len(data) > 5 * 1024 * 1024:
        raise ValueError("Ảnh phải có dung lượng từ 1 byte đến 5 MB.")
    ext = allowed[upload.content_type]
    key = f"{secrets.token_hex(16)}.{ext}"
    url = f"{SUPABASE_URL}/storage/v1/object/{quote(BUCKET)}/{quote(key)}"
    headers = {
        "Authorization": f"Bearer {SUPABASE_SERVICE_ROLE_KEY}",
        "apikey": SUPABASE_SERVICE_ROLE_KEY,
        "Content-Type": upload.content_type,
        "x-upsert": "false",
    }
    with httpx.Client(timeout=30) as client:
        response = client.post(url, content=data, headers=headers)
        response.raise_for_status()
    return f"{SUPABASE_URL}/storage/v1/object/public/{quote(BUCKET)}/{quote(key)}"

@app.get("/", response_class=HTMLResponse)
def home(request: Request, q: str = ""):
    with db() as conn:
        if request.session.get("admin"):
            rows = conn.execute("""
                SELECT s.*, COUNT(c.id)::int AS chapter_count
                FROM stories s LEFT JOIN chapters c ON c.story_id=s.id
                WHERE (%s = '' OR s.title ILIKE %s)
                GROUP BY s.id ORDER BY s.updated_at DESC
            """, (q, f"%{q}%")).fetchall()
        else:
            rows = conn.execute("""
                SELECT s.*, COUNT(c.id)::int AS chapter_count
                FROM stories s LEFT JOIN chapters c ON c.story_id=s.id
                WHERE s.status='published' AND (%s = '' OR s.title ILIKE %s)
                GROUP BY s.id ORDER BY s.updated_at DESC
            """, (q, f"%{q}%")).fetchall()
    return render(request, "index.html", stories=rows, q=q)

@app.get("/story/{story_id}", response_class=HTMLResponse)
def story_detail(request: Request, story_id: int):
    with db() as conn:
        story = conn.execute("SELECT * FROM stories WHERE id=%s", (story_id,)).fetchone()
        if not story or (story["status"] != "published" and not request.session.get("admin")):
            raise HTTPException(404, "Không tìm thấy truyện.")
        chapters = conn.execute(
            "SELECT * FROM chapters WHERE story_id=%s ORDER BY chapter_order, id",
            (story_id,)
        ).fetchall()
    return render(request, "story.html", story=story, chapters=chapters)

@app.get("/read/{chapter_id}", response_class=HTMLResponse)
def read_chapter(request: Request, chapter_id: int):
    with db() as conn:
        chapter = conn.execute("""
            SELECT c.*, s.title AS story_title, s.id AS story_id, s.status
            FROM chapters c JOIN stories s ON s.id=c.story_id WHERE c.id=%s
        """, (chapter_id,)).fetchone()
        if not chapter or (chapter["status"] != "published" and not request.session.get("admin")):
            raise HTTPException(404, "Không tìm thấy chương.")
        siblings = conn.execute(
            "SELECT id FROM chapters WHERE story_id=%s ORDER BY chapter_order, id",
            (chapter["story_id"],)
        ).fetchall()
    ids = [x["id"] for x in siblings]
    pos = ids.index(chapter_id)
    prev_id = ids[pos - 1] if pos > 0 else None
    next_id = ids[pos + 1] if pos + 1 < len(ids) else None
    return render(request, "reader.html", chapter=chapter, prev_id=prev_id, next_id=next_id)

@app.get("/login", response_class=HTMLResponse)
def login_page(request: Request):
    return render(request, "login.html", error="")

@app.post("/login")
def login(request: Request, username: str = Form(...), password: str = Form(...)):
    if not ADMIN_PASSWORD:
        return render(request, "login.html", error="Chưa cấu hình ADMIN_PASSWORD trên hosting.")
    valid_user = secrets.compare_digest(username, ADMIN_USERNAME)
    valid_pass = secrets.compare_digest(password, ADMIN_PASSWORD)
    if valid_user and valid_pass:
        request.session.clear()
        request.session["admin"] = True
        return RedirectResponse("/admin", status_code=303)
    return render(request, "login.html", error="Tên đăng nhập hoặc mật khẩu không đúng.")

@app.post("/logout")
def logout(request: Request):
    request.session.clear()
    return RedirectResponse("/", status_code=303)

@app.get("/admin", response_class=HTMLResponse)
def admin(request: Request):
    admin_required(request)
    with db() as conn:
        stories = conn.execute("""
            SELECT s.*, COUNT(c.id)::int AS chapter_count
            FROM stories s LEFT JOIN chapters c ON c.story_id=s.id
            GROUP BY s.id ORDER BY s.updated_at DESC
        """).fetchall()
    return render(request, "admin.html", stories=stories)

@app.get("/admin/story/new", response_class=HTMLResponse)
def new_story_page(request: Request):
    admin_required(request)
    return render(request, "story_form.html", story=None, error="")

@app.post("/admin/story/new")
def create_story(request: Request, title: str = Form(...), description: str = Form(""),
                 cover: UploadFile = File(...), status: str = Form("published")):
    admin_required(request)
    title = title.strip()
    if not title:
        return render(request, "story_form.html", story=None, error="Tên truyện không được để trống.")
    try:
        cover_url = upload_cover(cover)
        status = status if status in ("draft", "published") else "draft"
        with db() as conn:
            row = conn.execute("""
                INSERT INTO stories(title, description, cover_url, status)
                VALUES (%s,%s,%s,%s) RETURNING id
            """, (title, description.strip(), cover_url, status)).fetchone()
            conn.commit()
        return RedirectResponse(f"/admin/story/{row['id']}/edit", status_code=303)
    except Exception as exc:
        return render(request, "story_form.html", story=None, error=f"Không tạo được truyện: {str(exc)[:250]}")

@app.get("/admin/story/{story_id}/edit", response_class=HTMLResponse)
def edit_story_page(request: Request, story_id: int):
    admin_required(request)
    with db() as conn:
        story = conn.execute("SELECT * FROM stories WHERE id=%s", (story_id,)).fetchone()
        chapters = conn.execute("SELECT * FROM chapters WHERE story_id=%s ORDER BY chapter_order, id", (story_id,)).fetchall()
    if not story:
        raise HTTPException(404)
    return render(request, "story_form.html", story=story, chapters=chapters, error="")

@app.post("/admin/story/{story_id}/edit")
def edit_story(request: Request, story_id: int, title: str = Form(...),
               description: str = Form(""), status: str = Form("published"),
               cover: UploadFile | None = File(None)):
    admin_required(request)
    with db() as conn:
        story = conn.execute("SELECT * FROM stories WHERE id=%s", (story_id,)).fetchone()
        if not story:
            raise HTTPException(404)
        cover_url = story["cover_url"]
        try:
            if cover and cover.filename:
                cover_url = upload_cover(cover)
            status = status if status in ("draft", "published") else "draft"
            conn.execute("""
                UPDATE stories SET title=%s, description=%s, cover_url=%s,
                status=%s, updated_at=NOW() WHERE id=%s
            """, (title.strip(), description.strip(), cover_url, status, story_id))
            conn.commit()
        except Exception as exc:
            return render(request, "story_form.html", story=story, error=f"Không lưu được: {str(exc)[:250]}")
    return RedirectResponse("/admin", status_code=303)

@app.post("/admin/story/{story_id}/delete")
def delete_story(request: Request, story_id: int):
    admin_required(request)
    with db() as conn:
        conn.execute("DELETE FROM stories WHERE id=%s", (story_id,))
        conn.commit()
    return RedirectResponse("/admin", status_code=303)

@app.get("/admin/story/{story_id}/chapter/new", response_class=HTMLResponse)
def new_chapter_page(request: Request, story_id: int):
    admin_required(request)
    with db() as conn:
        story = conn.execute("SELECT * FROM stories WHERE id=%s", (story_id,)).fetchone()
    if not story:
        raise HTTPException(404)
    return render(request, "chapter_form.html", story=story, chapter=None, error="")

@app.post("/admin/story/{story_id}/chapter/new")
def create_chapter(request: Request, story_id: int, title: str = Form(...),
                   content: str = Form(...), chapter_order: int = Form(1)):
    admin_required(request)
    with db() as conn:
        story = conn.execute("SELECT * FROM stories WHERE id=%s", (story_id,)).fetchone()
        if not story:
            raise HTTPException(404)
        conn.execute("""
            INSERT INTO chapters(story_id,title,content,chapter_order)
            VALUES (%s,%s,%s,%s)
        """, (story_id, title.strip(), content, max(1, chapter_order)))
        conn.execute("UPDATE stories SET updated_at=NOW() WHERE id=%s", (story_id,))
        conn.commit()
    return RedirectResponse(f"/admin/story/{story_id}/edit", status_code=303)

@app.get("/admin/chapter/{chapter_id}/edit", response_class=HTMLResponse)
def edit_chapter_page(request: Request, chapter_id: int):
    admin_required(request)
    with db() as conn:
        chapter = conn.execute("SELECT * FROM chapters WHERE id=%s", (chapter_id,)).fetchone()
        if not chapter:
            raise HTTPException(404)
        story = conn.execute("SELECT * FROM stories WHERE id=%s", (chapter["story_id"],)).fetchone()
    return render(request, "chapter_form.html", story=story, chapter=chapter, error="")

@app.post("/admin/chapter/{chapter_id}/edit")
def edit_chapter(request: Request, chapter_id: int, title: str = Form(...),
                 content: str = Form(...), chapter_order: int = Form(1)):
    admin_required(request)
    with db() as conn:
        chapter = conn.execute("SELECT * FROM chapters WHERE id=%s", (chapter_id,)).fetchone()
        if not chapter:
            raise HTTPException(404)
        conn.execute("""
            UPDATE chapters SET title=%s, content=%s, chapter_order=%s, updated_at=NOW()
            WHERE id=%s
        """, (title.strip(), content, max(1, chapter_order), chapter_id))
        conn.execute("UPDATE stories SET updated_at=NOW() WHERE id=%s", (chapter["story_id"],))
        conn.commit()
    return RedirectResponse(f"/admin/story/{chapter['story_id']}/edit", status_code=303)

@app.post("/admin/chapter/{chapter_id}/delete")
def delete_chapter(request: Request, chapter_id: int):
    admin_required(request)
    with db() as conn:
        chapter = conn.execute("SELECT story_id FROM chapters WHERE id=%s", (chapter_id,)).fetchone()
        if chapter:
            conn.execute("DELETE FROM chapters WHERE id=%s", (chapter_id,))
            conn.commit()
            return RedirectResponse(f"/admin/story/{chapter['story_id']}/edit", status_code=303)
    return RedirectResponse("/admin", status_code=303)

@app.get("/health")
def health():
    return {"status": "ok", "app": "PhamHoangLochentaigay"}
