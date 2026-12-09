import os
import secrets
from contextlib import asynccontextmanager
from urllib.parse import quote
from datetime import datetime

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
        conn.execute("""CREATE TABLE IF NOT EXISTS stories (
            id BIGSERIAL PRIMARY KEY, title TEXT NOT NULL, description TEXT NOT NULL DEFAULT '',
            cover_url TEXT NOT NULL DEFAULT '', status TEXT NOT NULL DEFAULT 'published',
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(), updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW())""")
        conn.execute("""CREATE TABLE IF NOT EXISTS chapters (
            id BIGSERIAL PRIMARY KEY, story_id BIGINT NOT NULL REFERENCES stories(id) ON DELETE CASCADE,
            title TEXT NOT NULL, content TEXT NOT NULL DEFAULT '', chapter_order INTEGER NOT NULL DEFAULT 1,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(), updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW())""")
        conn.execute("""CREATE TABLE IF NOT EXISTS readers (
            reader_key TEXT PRIMARY KEY, display_name TEXT NOT NULL, avatar_url TEXT NOT NULL DEFAULT '',
            bio TEXT NOT NULL DEFAULT '', favorite_genre TEXT NOT NULL DEFAULT '',
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(), updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW())""")
        conn.execute("""CREATE TABLE IF NOT EXISTS story_likes (
            reader_key TEXT NOT NULL REFERENCES readers(reader_key) ON DELETE CASCADE,
            story_id BIGINT NOT NULL REFERENCES stories(id) ON DELETE CASCADE,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(), PRIMARY KEY(reader_key, story_id))""")
        conn.execute("""CREATE TABLE IF NOT EXISTS bookmarks (
            reader_key TEXT NOT NULL REFERENCES readers(reader_key) ON DELETE CASCADE,
            story_id BIGINT NOT NULL REFERENCES stories(id) ON DELETE CASCADE,
            chapter_id BIGINT REFERENCES chapters(id) ON DELETE CASCADE,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            UNIQUE(reader_key, story_id, chapter_id))""")
        conn.execute("""CREATE TABLE IF NOT EXISTS comments (
            id BIGSERIAL PRIMARY KEY, story_id BIGINT NOT NULL REFERENCES stories(id) ON DELETE CASCADE,
            chapter_id BIGINT REFERENCES chapters(id) ON DELETE CASCADE,
            reader_key TEXT NOT NULL REFERENCES readers(reader_key) ON DELETE CASCADE,
            parent_id BIGINT REFERENCES comments(id) ON DELETE CASCADE,
            content TEXT NOT NULL, created_at TIMESTAMPTZ NOT NULL DEFAULT NOW())""")
        conn.execute("""CREATE TABLE IF NOT EXISTS reading_activity (
            id BIGSERIAL PRIMARY KEY, reader_key TEXT NOT NULL REFERENCES readers(reader_key) ON DELETE CASCADE,
            story_id BIGINT NOT NULL REFERENCES stories(id) ON DELETE CASCADE,
            chapter_id BIGINT REFERENCES chapters(id) ON DELETE SET NULL,
            viewed_at TIMESTAMPTZ NOT NULL DEFAULT NOW())""")
        conn.execute("""CREATE TABLE IF NOT EXISTS admin_notifications (
            id BIGSERIAL PRIMARY KEY, reader_key TEXT REFERENCES readers(reader_key) ON DELETE SET NULL,
            kind TEXT NOT NULL, message TEXT NOT NULL, target_url TEXT NOT NULL DEFAULT '',
            is_read BOOLEAN NOT NULL DEFAULT FALSE, created_at TIMESTAMPTZ NOT NULL DEFAULT NOW())""")
        conn.execute("CREATE INDEX IF NOT EXISTS chapters_story_order_idx ON chapters(story_id, chapter_order, id)")
        conn.execute("CREATE INDEX IF NOT EXISTS activity_viewed_idx ON reading_activity(viewed_at DESC)")
        conn.execute("CREATE INDEX IF NOT EXISTS comments_story_idx ON comments(story_id, created_at DESC)")
        conn.commit()

@asynccontextmanager
async def lifespan(app: FastAPI):
    if DATABASE_URL:
        init_db()
    yield

app = FastAPI(title="Story Library", lifespan=lifespan)
if not SECRET_KEY:
    SECRET_KEY = secrets.token_urlsafe(48)
app.add_middleware(SessionMiddleware, secret_key=SECRET_KEY, same_site="lax", https_only=True, max_age=31536000)
app.mount("/static", StaticFiles(directory="static"), name="static")
templates = Jinja2Templates(directory="templates")

def admin_required(request: Request):
    if not request.session.get("admin"):
        raise HTTPException(status_code=401, detail="Vui lòng đăng nhập quản trị.")

def current_reader(request: Request):
    return request.session.get("reader_key")

def render(request: Request, name: str, **context):
    reader = None
    if current_reader(request):
        with db() as conn:
            reader = conn.execute("SELECT * FROM readers WHERE reader_key=%s", (current_reader(request),)).fetchone()
    context.update({"request": request, "is_admin": bool(request.session.get("admin")),
                    "reader": reader, "reader_name": reader["display_name"] if reader else ""})
    return templates.TemplateResponse(name, context)

def require_reader(request: Request):
    if not current_reader(request):
        return RedirectResponse("/welcome", status_code=303)
    return None

def upload_image(upload: UploadFile, folder: str = "covers") -> str:
    if not SUPABASE_URL or not SUPABASE_SERVICE_ROLE_KEY:
        raise RuntimeError("Chưa cấu hình Supabase Storage.")
    allowed = {"image/jpeg": "jpg", "image/png": "png", "image/webp": "webp"}
    if upload.content_type not in allowed:
        raise ValueError("Ảnh chỉ nhận JPG, PNG hoặc WEBP.")
    data = upload.file.read()
    if not data or len(data) > 5 * 1024 * 1024:
        raise ValueError("Ảnh phải có dung lượng từ 1 byte đến 5 MB.")
    key = f"{folder}/{secrets.token_hex(16)}.{allowed[upload.content_type]}"
    url = f"{SUPABASE_URL}/storage/v1/object/{quote(BUCKET)}/{quote(key)}"
    headers = {"Authorization": f"Bearer {SUPABASE_SERVICE_ROLE_KEY}", "apikey": SUPABASE_SERVICE_ROLE_KEY,
               "Content-Type": upload.content_type, "x-upsert": "false"}
    with httpx.Client(timeout=30) as client:
        response = client.post(url, content=data, headers=headers)
        response.raise_for_status()
    return f"{SUPABASE_URL}/storage/v1/object/public/{quote(BUCKET)}/{quote(key)}"

def log_activity(reader_key, story_id, chapter_id=None):
    with db() as conn:
        conn.execute("INSERT INTO reading_activity(reader_key,story_id,chapter_id) VALUES (%s,%s,%s)",
                     (reader_key, story_id, chapter_id))
        conn.commit()

@app.get("/welcome", response_class=HTMLResponse)
def welcome(request: Request):
    if current_reader(request):
        return RedirectResponse("/", status_code=303)
    return render(request, "welcome.html")

@app.post("/reader/start")
def reader_start(request: Request, display_name: str = Form(...)):
    name = display_name.strip()
    if not name or len(name) > 32:
        return render(request, "welcome.html", error="Tên phải từ 1 đến 32 ký tự.")
    key = secrets.token_urlsafe(24)
    with db() as conn:
        conn.execute("INSERT INTO readers(reader_key,display_name) VALUES (%s,%s)", (key, name))
        conn.execute("INSERT INTO admin_notifications(reader_key,kind,message,target_url) VALUES (%s,'new_reader',%s,'/admin/activity')",
                     (key, f"Độc giả mới tham gia: {name}"))
        conn.commit()
    request.session["reader_key"] = key
    return RedirectResponse("/", status_code=303)

@app.post("/reader/rename")
def reader_rename(request: Request, display_name: str = Form(...)):
    key = current_reader(request)
    if not key: return RedirectResponse("/welcome", status_code=303)
    name = display_name.strip()
    if not name or len(name) > 32: raise HTTPException(400, "Tên phải từ 1 đến 32 ký tự.")
    with db() as conn:
        conn.execute("UPDATE readers SET display_name=%s,updated_at=NOW() WHERE reader_key=%s", (name,key))
        conn.commit()
    return RedirectResponse("/profile", status_code=303)

@app.get("/profile", response_class=HTMLResponse)
def profile(request: Request):
    redir = require_reader(request)
    if redir: return redir
    with db() as conn:
        reader = conn.execute("SELECT * FROM readers WHERE reader_key=%s", (current_reader(request),)).fetchone()
        saved_stories = conn.execute("""SELECT s.id,s.title,s.cover_url FROM bookmarks b JOIN stories s ON s.id=b.story_id
            WHERE b.reader_key=%s AND b.chapter_id IS NULL ORDER BY b.created_at DESC""",(current_reader(request),)).fetchall()
        saved_chapters = conn.execute("""SELECT c.id,c.title,s.title AS story_title FROM bookmarks b
            JOIN chapters c ON c.id=b.chapter_id JOIN stories s ON s.id=c.story_id
            WHERE b.reader_key=%s ORDER BY b.created_at DESC""",(current_reader(request),)).fetchall()
        liked = conn.execute("""SELECT s.id,s.title FROM story_likes l JOIN stories s ON s.id=l.story_id
            WHERE l.reader_key=%s ORDER BY l.created_at DESC""",(current_reader(request),)).fetchall()
    return render(request,"profile.html",reader=reader,saved_stories=saved_stories,saved_chapters=saved_chapters,liked=liked)

@app.post("/profile/update")
def profile_update(request: Request, bio: str = Form(""), favorite_genre: str = Form(""),
                   avatar: UploadFile | None = File(None)):
    redir = require_reader(request)
    if redir: return redir
    key=current_reader(request)
    with db() as conn:
        reader=conn.execute("SELECT * FROM readers WHERE reader_key=%s",(key,)).fetchone()
        avatar_url=reader["avatar_url"]
        try:
            if avatar and avatar.filename: avatar_url=upload_image(avatar,"avatars")
            conn.execute("""UPDATE readers SET bio=%s,favorite_genre=%s,avatar_url=%s,updated_at=NOW()
                WHERE reader_key=%s""",(bio.strip()[:300],favorite_genre.strip()[:60],avatar_url,key))
            conn.commit()
        except Exception as exc:
            raise HTTPException(400, f"Không lưu được hồ sơ: {str(exc)[:180]}")
    return RedirectResponse("/profile",status_code=303)

@app.post("/profile/avatar/default")
def profile_avatar_default(request: Request):
    key = current_reader(request)
    if not key: return RedirectResponse("/welcome", status_code=303)
    with db() as conn:
        conn.execute("UPDATE readers SET avatar_url='',updated_at=NOW() WHERE reader_key=%s", (key,))
        conn.commit()
    return RedirectResponse("/profile", status_code=303)

@app.post("/reader/logout")
def reader_logout(request: Request):
    request.session.pop("reader_key",None)
    return RedirectResponse("/welcome",status_code=303)

@app.get("/", response_class=HTMLResponse)
def home(request: Request, q: str = ""):
    if not request.session.get("admin") and not current_reader(request):
        return RedirectResponse("/welcome", status_code=303)
    with db() as conn:
        rows=conn.execute("""SELECT s.*,COUNT(c.id)::int AS chapter_count,
            (SELECT COUNT(*)::int FROM story_likes l WHERE l.story_id=s.id) AS like_count
            FROM stories s LEFT JOIN chapters c ON c.story_id=s.id
            WHERE (%s= '' OR s.title ILIKE %s) AND (%s OR s.status='published')
            GROUP BY s.id ORDER BY s.updated_at DESC""",(q,f"%{q}%",bool(request.session.get("admin")))).fetchall()
    return render(request,"index.html",stories=rows,q=q)

@app.get("/story/{story_id}", response_class=HTMLResponse)
def story_detail(request: Request, story_id: int):
    if not request.session.get("admin") and not current_reader(request): return RedirectResponse("/welcome",303)
    key=current_reader(request)
    with db() as conn:
        story=conn.execute("""SELECT s.*,(SELECT COUNT(*)::int FROM story_likes WHERE story_id=s.id) AS like_count,
            EXISTS(SELECT 1 FROM story_likes WHERE story_id=s.id AND reader_key=%s) AS liked,
            EXISTS(SELECT 1 FROM bookmarks WHERE story_id=s.id AND reader_key=%s AND chapter_id IS NULL) AS saved
            FROM stories s WHERE s.id=%s""",(key,key,story_id)).fetchone()
        if not story or (story["status"]!="published" and not request.session.get("admin")): raise HTTPException(404,"Không tìm thấy truyện.")
        chapters=conn.execute("""SELECT c.*,
            EXISTS(SELECT 1 FROM bookmarks b WHERE b.chapter_id=c.id AND b.reader_key=%s) AS saved
            FROM chapters c WHERE c.story_id=%s ORDER BY c.chapter_order,c.id""",(key,story_id)).fetchall()
        comments=conn.execute("""SELECT c.*,r.display_name,r.avatar_url FROM comments c JOIN readers r ON r.reader_key=c.reader_key
            WHERE c.story_id=%s AND c.chapter_id IS NULL AND c.parent_id IS NULL ORDER BY c.created_at DESC""",(story_id,)).fetchall()
        for c in comments:
            c["replies"]=conn.execute("""SELECT c.*,r.display_name,r.avatar_url FROM comments c JOIN readers r ON r.reader_key=c.reader_key
                WHERE c.parent_id=%s ORDER BY c.created_at""",(c["id"],)).fetchall()
    if key: log_activity(key,story_id)
    return render(request,"story.html",story=story,chapters=chapters,comments=comments)

@app.get("/read/{chapter_id}", response_class=HTMLResponse)
def read_chapter(request: Request, chapter_id: int):
    if not request.session.get("admin") and not current_reader(request): return RedirectResponse("/welcome",303)
    key=current_reader(request)
    with db() as conn:
        chapter=conn.execute("""SELECT c.*,s.title AS story_title,s.id AS story_id,s.status,
            EXISTS(SELECT 1 FROM bookmarks b WHERE b.chapter_id=c.id AND b.reader_key=%s) AS saved
            FROM chapters c JOIN stories s ON s.id=c.story_id WHERE c.id=%s""",(key,chapter_id)).fetchone()
        if not chapter or (chapter["status"]!="published" and not request.session.get("admin")): raise HTTPException(404,"Không tìm thấy chương.")
        siblings=conn.execute("SELECT id FROM chapters WHERE story_id=%s ORDER BY chapter_order,id",(chapter["story_id"],)).fetchall()
        comments=conn.execute("""SELECT c.*,r.display_name,r.avatar_url FROM comments c JOIN readers r ON r.reader_key=c.reader_key
            WHERE c.chapter_id=%s AND c.parent_id IS NULL ORDER BY c.created_at DESC""",(chapter_id,)).fetchall()
        for c in comments:
            c["replies"]=conn.execute("""SELECT c.*,r.display_name,r.avatar_url FROM comments c JOIN readers r ON r.reader_key=c.reader_key
                WHERE c.parent_id=%s ORDER BY c.created_at""",(c["id"],)).fetchall()
    ids=[x["id"] for x in siblings]; pos=ids.index(chapter_id)
    if key: log_activity(key,chapter["story_id"],chapter_id)
    return render(request,"reader.html",chapter=chapter,prev_id=ids[pos-1] if pos>0 else None,
                  next_id=ids[pos+1] if pos+1<len(ids) else None,comments=comments)

@app.post("/story/{story_id}/like")
def toggle_like(request: Request, story_id: int):
    key=current_reader(request)
    if not key:return RedirectResponse("/welcome",303)
    with db() as conn:
        exists=conn.execute("SELECT 1 FROM story_likes WHERE reader_key=%s AND story_id=%s",(key,story_id)).fetchone()
        if exists: conn.execute("DELETE FROM story_likes WHERE reader_key=%s AND story_id=%s",(key,story_id))
        else:
            conn.execute("INSERT INTO story_likes(reader_key,story_id) VALUES (%s,%s) ON CONFLICT DO NOTHING",(key,story_id))
            r=conn.execute("SELECT display_name FROM readers WHERE reader_key=%s",(key,)).fetchone()
            conn.execute("INSERT INTO admin_notifications(reader_key,kind,message,target_url) VALUES (%s,'like',%s,%s)",
                         (key,f"{r['display_name']} đã thích một truyện.",f"/story/{story_id}"))
        conn.commit()
    return RedirectResponse(f"/story/{story_id}",303)

@app.post("/bookmark/story/{story_id}")
def bookmark_story(request: Request,story_id:int):
    key=current_reader(request)
    if not key:return RedirectResponse("/welcome",303)
    with db() as conn:
        row=conn.execute("SELECT 1 FROM bookmarks WHERE reader_key=%s AND story_id=%s AND chapter_id IS NULL",(key,story_id)).fetchone()
        if row:conn.execute("DELETE FROM bookmarks WHERE reader_key=%s AND story_id=%s AND chapter_id IS NULL",(key,story_id))
        else:conn.execute("INSERT INTO bookmarks(reader_key,story_id,chapter_id) VALUES (%s,%s,NULL) ON CONFLICT DO NOTHING",(key,story_id))
        conn.commit()
    return RedirectResponse(f"/story/{story_id}",303)

@app.post("/bookmark/chapter/{chapter_id}")
def bookmark_chapter(request:Request,chapter_id:int):
    key=current_reader(request)
    if not key:return RedirectResponse("/welcome",303)
    with db() as conn:
        ch=conn.execute("SELECT story_id FROM chapters WHERE id=%s",(chapter_id,)).fetchone()
        if not ch:raise HTTPException(404)
        row=conn.execute("SELECT 1 FROM bookmarks WHERE reader_key=%s AND chapter_id=%s",(key,chapter_id)).fetchone()
        if row:conn.execute("DELETE FROM bookmarks WHERE reader_key=%s AND chapter_id=%s",(key,chapter_id))
        else:conn.execute("INSERT INTO bookmarks(reader_key,story_id,chapter_id) VALUES (%s,%s,%s) ON CONFLICT DO NOTHING",(key,ch["story_id"],chapter_id))
        conn.commit()
    referer = request.headers.get("referer", "")
    target = referer if referer.startswith("/") and not referer.startswith("//") else f"/read/{chapter_id}"
    return RedirectResponse(target,303)

@app.post("/comment/{story_id}")
def add_comment(request:Request,story_id:int,content:str=Form(...),chapter_id:int|None=Form(None),parent_id:int|None=Form(None)):
    key=current_reader(request)
    if not key:return RedirectResponse("/welcome",303)
    body=content.strip()
    if not body or len(body)>2000:raise HTTPException(400,"Bình luận phải từ 1 đến 2.000 ký tự.")
    with db() as conn:
        if parent_id:
            parent=conn.execute("SELECT * FROM comments WHERE id=%s AND story_id=%s",(parent_id,story_id)).fetchone()
            if not parent:raise HTTPException(404,"Không tìm thấy bình luận.")
            chapter_id=parent["chapter_id"]
        reader=conn.execute("SELECT display_name FROM readers WHERE reader_key=%s",(key,)).fetchone()
        conn.execute("INSERT INTO comments(story_id,chapter_id,reader_key,parent_id,content) VALUES (%s,%s,%s,%s,%s)",
                     (story_id,chapter_id,key,parent_id,body))
        conn.execute("INSERT INTO admin_notifications(reader_key,kind,message,target_url) VALUES (%s,'comment',%s,%s)",
                     (key,f"{reader['display_name']} đã gửi bình luận.",f"/story/{story_id}"))
        conn.commit()
    return RedirectResponse(f"/read/{chapter_id}" if chapter_id else f"/story/{story_id}",303)

@app.get("/login",response_class=HTMLResponse)
def login_page(request:Request):return render(request,"login.html",error="")

@app.post("/login")
def login(request:Request,username:str=Form(...),password:str=Form(...)):
    if not ADMIN_PASSWORD:return render(request,"login.html",error="Chưa cấu hình ADMIN_PASSWORD trên hosting.")
    if secrets.compare_digest(username,ADMIN_USERNAME) and secrets.compare_digest(password,ADMIN_PASSWORD):
        request.session.clear();request.session["admin"]=True
        return RedirectResponse("/admin",303)
    return render(request,"login.html",error="Tên đăng nhập hoặc mật khẩu không đúng.")

@app.post("/logout")
def logout(request:Request):
    request.session.clear();return RedirectResponse("/",303)

@app.get("/admin",response_class=HTMLResponse)
def admin(request:Request):
    admin_required(request)
    with db() as conn:
        stories=conn.execute("""SELECT s.*,COUNT(c.id)::int AS chapter_count FROM stories s LEFT JOIN chapters c ON c.story_id=s.id
            GROUP BY s.id ORDER BY s.updated_at DESC""").fetchall()
        unread=conn.execute("SELECT COUNT(*)::int AS n FROM admin_notifications WHERE is_read=FALSE").fetchone()["n"]
    return render(request,"admin.html",stories=stories,unread=unread)

@app.get("/admin/activity",response_class=HTMLResponse)
def admin_activity(request:Request):
    admin_required(request)
    with db() as conn:
        activity=conn.execute("""SELECT a.viewed_at,r.display_name,s.title AS story_title,c.title AS chapter_title
            FROM reading_activity a JOIN readers r ON r.reader_key=a.reader_key JOIN stories s ON s.id=a.story_id
            LEFT JOIN chapters c ON c.id=a.chapter_id ORDER BY a.viewed_at DESC LIMIT 300""").fetchall()
        notifications=conn.execute("SELECT n.*,r.display_name FROM admin_notifications n LEFT JOIN readers r ON r.reader_key=n.reader_key ORDER BY n.created_at DESC LIMIT 100").fetchall()
        conn.execute("UPDATE admin_notifications SET is_read=TRUE WHERE is_read=FALSE");conn.commit()
    return render(request,"activity.html",activity=activity,notifications=notifications)

@app.get("/admin/story/new",response_class=HTMLResponse)
def new_story_page(request:Request):
    admin_required(request);return render(request,"story_form.html",story=None,error="")

@app.post("/admin/story/new")
def create_story(request:Request,title:str=Form(...),description:str=Form(""),cover:UploadFile=File(...),status:str=Form("published")):
    admin_required(request);title=title.strip()
    if not title:return render(request,"story_form.html",story=None,error="Tên truyện không được để trống.")
    try:
        cover_url=upload_image(cover)
        with db() as conn:
            row=conn.execute("INSERT INTO stories(title,description,cover_url,status) VALUES (%s,%s,%s,%s) RETURNING id",
                (title,description.strip(),cover_url,status if status in ("draft","published") else "draft")).fetchone();conn.commit()
        return RedirectResponse(f"/admin/story/{row['id']}/edit",303)
    except Exception as exc:return render(request,"story_form.html",story=None,error=f"Không tạo được truyện: {str(exc)[:250]}")

@app.get("/admin/story/{story_id}/edit",response_class=HTMLResponse)
def edit_story_page(request:Request,story_id:int):
    admin_required(request)
    with db() as conn:
        story=conn.execute("SELECT * FROM stories WHERE id=%s",(story_id,)).fetchone()
        chapters=conn.execute("SELECT * FROM chapters WHERE story_id=%s ORDER BY chapter_order,id",(story_id,)).fetchall()
    if not story:raise HTTPException(404)
    return render(request,"story_form.html",story=story,chapters=chapters,error="")

@app.post("/admin/story/{story_id}/edit")
def edit_story(request:Request,story_id:int,title:str=Form(...),description:str=Form(""),status:str=Form("published"),cover:UploadFile|None=File(None)):
    admin_required(request)
    with db() as conn:
        story=conn.execute("SELECT * FROM stories WHERE id=%s",(story_id,)).fetchone()
        if not story:raise HTTPException(404)
        cover_url=story["cover_url"]
        try:
            if cover and cover.filename:cover_url=upload_image(cover)
            conn.execute("UPDATE stories SET title=%s,description=%s,cover_url=%s,status=%s,updated_at=NOW() WHERE id=%s",
                (title.strip(),description.strip(),cover_url,status if status in ("draft","published") else "draft",story_id));conn.commit()
        except Exception as exc:return render(request,"story_form.html",story=story,error=f"Không lưu được: {str(exc)[:250]}")
    return RedirectResponse("/admin",303)

@app.post("/admin/story/{story_id}/delete")
def delete_story(request:Request,story_id:int):
    admin_required(request)
    with db() as conn:conn.execute("DELETE FROM stories WHERE id=%s",(story_id,));conn.commit()
    return RedirectResponse("/admin",303)

@app.get("/admin/story/{story_id}/chapter/new",response_class=HTMLResponse)
def new_chapter_page(request:Request,story_id:int):
    admin_required(request)
    with db() as conn:story=conn.execute("SELECT * FROM stories WHERE id=%s",(story_id,)).fetchone()
    if not story:raise HTTPException(404)
    return render(request,"chapter_form.html",story=story,chapter=None,error="")

@app.post("/admin/story/{story_id}/chapter/new")
def create_chapter(request:Request,story_id:int,title:str=Form(...),content:str=Form(...),chapter_order:int=Form(1)):
    admin_required(request)
    with db() as conn:
        story=conn.execute("SELECT * FROM stories WHERE id=%s",(story_id,)).fetchone()
        if not story:raise HTTPException(404)
        conn.execute("INSERT INTO chapters(story_id,title,content,chapter_order) VALUES (%s,%s,%s,%s)",(story_id,title.strip(),content,max(1,chapter_order)))
        conn.execute("UPDATE stories SET updated_at=NOW() WHERE id=%s",(story_id,));conn.commit()
    return RedirectResponse(f"/admin/story/{story_id}/edit",303)

@app.get("/admin/chapter/{chapter_id}/edit",response_class=HTMLResponse)
def edit_chapter_page(request:Request,chapter_id:int):
    admin_required(request)
    with db() as conn:
        chapter=conn.execute("SELECT * FROM chapters WHERE id=%s",(chapter_id,)).fetchone()
        if not chapter:raise HTTPException(404)
        story=conn.execute("SELECT * FROM stories WHERE id=%s",(chapter["story_id"],)).fetchone()
    return render(request,"chapter_form.html",story=story,chapter=chapter,error="")

@app.post("/admin/chapter/{chapter_id}/edit")
def edit_chapter(request:Request,chapter_id:int,title:str=Form(...),content:str=Form(...),chapter_order:int=Form(1)):
    admin_required(request)
    with db() as conn:
        chapter=conn.execute("SELECT * FROM chapters WHERE id=%s",(chapter_id,)).fetchone()
        if not chapter:raise HTTPException(404)
        conn.execute("UPDATE chapters SET title=%s,content=%s,chapter_order=%s,updated_at=NOW() WHERE id=%s",(title.strip(),content,max(1,chapter_order),chapter_id))
        conn.execute("UPDATE stories SET updated_at=NOW() WHERE id=%s",(chapter["story_id"],));conn.commit()
    return RedirectResponse(f"/admin/story/{chapter['story_id']}/edit",303)

@app.post("/admin/chapter/{chapter_id}/delete")
def delete_chapter(request:Request,chapter_id:int):
    admin_required(request)
    with db() as conn:
        chapter=conn.execute("SELECT story_id FROM chapters WHERE id=%s",(chapter_id,)).fetchone()
        if chapter:conn.execute("DELETE FROM chapters WHERE id=%s",(chapter_id,));conn.commit();return RedirectResponse(f"/admin/story/{chapter['story_id']}/edit",303)
    return RedirectResponse("/admin",303)

@app.get("/health")
def health():return {"status":"ok","app":"Story Library"}
