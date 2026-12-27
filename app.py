import hashlib
import hmac
import logging
import os
import secrets
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path

from dotenv import load_dotenv
from flask import (
    Flask,
    abort,
    jsonify,
    make_response,
    redirect,
    render_template,
    request,
    send_from_directory,
    session,
    url_for,
)
from werkzeug.middleware.proxy_fix import ProxyFix
from werkzeug.security import check_password_hash

from image_utils import InvalidImageError, ensure_thumbnail_for_existing, process_and_save_image

load_dotenv()

BASE_DIR = Path(__file__).resolve().parent
UPLOAD_FOLDER = os.environ.get("UPLOAD_FOLDER", str(BASE_DIR / "static" / "uploads"))
THUMBNAIL_FOLDER = os.environ.get("THUMBNAIL_FOLDER", str(BASE_DIR / "static" / "thumbnails"))
DATABASE_PATH = os.environ.get("DATABASE_PATH", str(BASE_DIR / "database.db"))

ALLOWED_EXTENSIONS = {"png", "jpg", "jpeg", "gif", "webp"}
MAX_UPLOAD_BYTES = 12 * 1024 * 1024  # 12 MB
IMAGES_PER_PAGE = 18

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger(__name__)


def _env_bool(name: str, default: bool = False) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


app = Flask(__name__)

# Load secret key from environment; fall back to an ephemeral key for local dev only.
_secret_key = os.environ.get("SECRET_KEY", "").strip()
if not _secret_key:
    _secret_key = secrets.token_hex(32)
    logger.warning(
        "SECRET_KEY is not set. Using a temporary random key (sessions reset on restart). "
        "Set SECRET_KEY in your .env file for production."
    )

app.config["SECRET_KEY"] = _secret_key
app.config["UPLOAD_FOLDER"] = UPLOAD_FOLDER
app.config["THUMBNAIL_FOLDER"] = THUMBNAIL_FOLDER
app.config["MAX_CONTENT_LENGTH"] = MAX_UPLOAD_BYTES
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
app.config["SESSION_COOKIE_SECURE"] = _env_bool("COOKIE_SECURE", default=False)
app.config["ENABLE_LIVE2D"] = _env_bool("ENABLE_LIVE2D", default=False)
app.config["ADMIN_PASSWORD_HASH"] = os.environ.get("ADMIN_PASSWORD_HASH", "").strip()

if _env_bool("TRUST_PROXY", default=True):
    # Support reverse proxy headers (Nginx / Cloudflare) so request.remote_addr is accurate.
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1, x_prefix=1)


# ------------------ 数据库工具与初始化 ------------------
@contextmanager
def get_db():
    Path(DATABASE_PATH).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DATABASE_PATH, timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _ensure_column(conn: sqlite3.Connection, table: str, column: str, col_type: str) -> None:
    cols = {row["name"] for row in conn.execute(f"PRAGMA table_info({table})").fetchall()}
    if column not in cols:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {col_type}")


def init_db() -> None:
    os.makedirs(UPLOAD_FOLDER, exist_ok=True)
    os.makedirs(THUMBNAIL_FOLDER, exist_ok=True)

    with get_db() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS users (
                user_ip TEXT NOT NULL,
                device_id TEXT NOT NULL,
                username TEXT,
                PRIMARY KEY (user_ip, device_id)
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS images (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                filename TEXT NOT NULL,
                uploader_ip TEXT,
                uploader_device TEXT,
                upload_time TEXT NOT NULL,
                likes INTEGER DEFAULT 0,
                uploader_name TEXT,
                thumbnail_filename TEXT,
                camera_model TEXT,
                focal_length TEXT,
                aperture TEXT,
                shutter_speed TEXT,
                iso TEXT
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS likes (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                image_id INTEGER NOT NULL,
                user_ip TEXT,
                user_device TEXT,
                username TEXT
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS comments (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                image_id INTEGER NOT NULL,
                user_ip TEXT,
                user_device TEXT,
                username TEXT,
                comment TEXT NOT NULL,
                comment_time TEXT NOT NULL,
                parent_id INTEGER,
                likes INTEGER DEFAULT 0
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS comment_likes (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                comment_id INTEGER NOT NULL,
                user_ip TEXT NOT NULL,
                user_device TEXT NOT NULL,
                UNIQUE(comment_id, user_ip, user_device)
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS upload_log (
                device_id TEXT,
                user_ip TEXT,
                upload_time TEXT
            )
            """
        )

        # Backward-compatible migrations for pre-existing database.db files.
        _ensure_column(conn, "images", "uploader_name", "TEXT")
        _ensure_column(conn, "images", "thumbnail_filename", "TEXT")
        _ensure_column(conn, "images", "camera_model", "TEXT")
        _ensure_column(conn, "images", "focal_length", "TEXT")
        _ensure_column(conn, "images", "aperture", "TEXT")
        _ensure_column(conn, "images", "shutter_speed", "TEXT")
        _ensure_column(conn, "images", "iso", "TEXT")

        # Helpful indexes.
        conn.execute("CREATE INDEX IF NOT EXISTS idx_images_upload_time ON images(upload_time DESC)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_comments_image_id ON comments(image_id)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_comments_parent_id ON comments(parent_id)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_likes_image_id ON likes(image_id)")
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_upload_log_lookup ON upload_log(device_id, user_ip, upload_time)"
        )


def _get_or_create_csrf_token() -> str:
    token = session.get("csrf_token")
    if not token:
        token = secrets.token_urlsafe(32)
        session["csrf_token"] = token
    return token


def _validate_csrf() -> None:
    expected = session.get("csrf_token")
    provided = request.headers.get("X-CSRF-Token") or request.form.get("csrf_token") or ""
    if not expected or not hmac.compare_digest(expected, provided):
        if request.headers.get("X-Requested-With") == "fetch" or request.is_json:
            abort(make_response(jsonify({"success": False, "message": "CSRF 校验失败，请刷新页面重试"}), 403))
        abort(403, description="CSRF 校验失败，请刷新页面后重试")


@app.before_request
def before_request_security():
    if request.method == "POST":
        _validate_csrf()


@app.after_request
def add_security_headers(response):
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    return response


@app.context_processor
def inject_globals():
    return {
        "csrf_token": _get_or_create_csrf_token(),
        "enable_live2d": app.config["ENABLE_LIVE2D"],
        "is_admin": bool(session.get("is_admin", False)),
    }


def _client_ip() -> str:
    return request.remote_addr or "unknown"


def _device_id() -> str:
    return request.cookies.get("device_id", "")


def _allowed_extension(filename: str) -> bool:
    return "." in filename and filename.rsplit(".", 1)[1].lower() in ALLOWED_EXTENSIONS


def get_username() -> str | None:
    user_ip = _client_ip()
    device_id = _device_id()
    if not device_id:
        return None
    with get_db() as conn:
        row = conn.execute(
            "SELECT username FROM users WHERE user_ip = ? AND device_id = ?",
            (user_ip, device_id),
        ).fetchone()
    return row["username"] if row and row["username"] else None


def _is_owner(owner_ip: str | None, owner_device: str | None) -> bool:
    dev = _device_id()
    return bool(dev and owner_ip == _client_ip() and owner_device == dev)


def _too_many_uploads(device_id: str, user_ip: str) -> bool:
    two_min_ago = (datetime.now() - timedelta(minutes=2)).strftime("%Y-%m-%d %H:%M:%S")
    with get_db() as conn:
        row = conn.execute(
            """
            SELECT COUNT(*) AS cnt FROM upload_log
            WHERE device_id = ? AND user_ip = ? AND upload_time >= ?
            """,
            (device_id, user_ip, two_min_ago),
        ).fetchone()
    return (row["cnt"] if row else 0) >= 1


def _set_device_cookie(resp, device_id: str) -> None:
    resp.set_cookie(
        "device_id",
        device_id,
        max_age=10 * 365 * 24 * 60 * 60,
        httponly=True,
        samesite="Lax",
        secure=app.config["SESSION_COOKIE_SECURE"],
    )


def _resolve_thumb(row: sqlite3.Row) -> str | None:
    thumb = row["thumbnail_filename"]
    if thumb and (Path(THUMBNAIL_FOLDER) / thumb).is_file():
        return thumb
    generated = ensure_thumbnail_for_existing(UPLOAD_FOLDER, THUMBNAIL_FOLDER, row["filename"])
    if generated:
        with get_db() as conn:
            conn.execute(
                "UPDATE images SET thumbnail_filename = ? WHERE id = ?",
                (generated, row["id"]),
            )
    return generated


def _safe_redirect_target(fallback_endpoint: str = "index") -> str:
    ref = request.referrer or ""
    if ref.startswith(request.host_url):
        return ref
    return url_for(fallback_endpoint)


# ------------------ 用户名设置 ------------------
@app.route("/set_username", methods=["POST"])
def set_username():
    username = request.form.get("username", "").strip()[:32]
    if not username:
        return redirect(_safe_redirect_target())

    user_ip = _client_ip()
    device_id = _device_id() or str(uuid.uuid4())
    with get_db() as conn:
        conn.execute(
            "REPLACE INTO users (user_ip, device_id, username) VALUES (?, ?, ?)",
            (user_ip, device_id, username),
        )
    resp = redirect(_safe_redirect_target())
    _set_device_cookie(resp, device_id)
    return resp


# ------------------ 管理员登录 / 登出 ------------------
@app.route("/admin_login", methods=["POST"])
def admin_login():
    password_hash = app.config["ADMIN_PASSWORD_HASH"]
    password = request.form.get("admin_password", "")
    if not password_hash:
        logger.warning("Admin login attempted, but ADMIN_PASSWORD_HASH is not configured.")
        return redirect(_safe_redirect_target())

    if password and check_password_hash(password_hash, password):
        session["is_admin"] = True
        # Rotate CSRF token on privilege elevation.
        session["csrf_token"] = secrets.token_urlsafe(32)
    return redirect(_safe_redirect_target())


@app.route("/admin_logout", methods=["POST"])
def admin_logout():
    session.pop("is_admin", None)
    session["csrf_token"] = secrets.token_urlsafe(32)
    return redirect(url_for("index"))


# ------------------ 首页（带分页 + WebP 缩略图） ------------------
@app.route("/")
def index():
    need_cookie = not _device_id()
    device_id = _device_id() or str(uuid.uuid4())

    page = max(1, request.args.get("page", 1, type=int))
    offset = (page - 1) * IMAGES_PER_PAGE

    with get_db() as conn:
        total = conn.execute("SELECT COUNT(*) AS cnt FROM images").fetchone()["cnt"]
        rows = conn.execute(
            "SELECT * FROM images ORDER BY upload_time DESC, id DESC LIMIT ? OFFSET ?",
            (IMAGES_PER_PAGE, offset),
        ).fetchall()

    images = []
    for row in rows:
        item = dict(row)
        item["thumb"] = _resolve_thumb(row)
        item["can_delete"] = bool(session.get("is_admin")) or _is_owner(
            row["uploader_ip"], row["uploader_device"]
        )
        images.append(item)

    total_pages = max(1, (total + IMAGES_PER_PAGE - 1) // IMAGES_PER_PAGE)
    username = get_username()
    resp = make_response(
        render_template(
            "index.html",
            images=images,
            username=username,
            page=page,
            total_pages=total_pages,
            total_images=total,
        )
    )
    if need_cookie:
        _set_device_cookie(resp, device_id)
    return resp


# ------------------ 上传图片 ------------------
@app.route("/upload", methods=["GET", "POST"])
def upload():
    if request.method == "POST":
        device_id = _device_id() or str(uuid.uuid4())
        user_ip = _client_ip()
        is_admin = bool(session.get("is_admin", False))

        if not is_admin and _too_many_uploads(device_id, user_ip):
            resp = make_response(render_template("upload_limit.html", username=get_username()), 429)
            _set_device_cookie(resp, device_id)
            return resp

        file = request.files.get("file")
        if not file or not file.filename:
            return render_template("upload.html", username=get_username(), error="请选择要上传的图片。"), 400

        if not _allowed_extension(file.filename):
            return (
                render_template(
                    "upload.html",
                    username=get_username(),
                    error="仅支持 PNG、JPG、JPEG、GIF、WebP 格式的图片。",
                ),
                400,
            )

        file.seek(0, os.SEEK_END)
        filesize = file.tell()
        file.seek(0)
        if filesize > MAX_UPLOAD_BYTES:
            return (
                render_template("upload.html", username=get_username(), error="图片大小不能超过 12MB。"),
                413,
            )

        base_name = f"{datetime.now().strftime('%Y%m%d%H%M%S')}_{uuid.uuid4().hex[:8]}"
        try:
            saved_filename, thumb_filename, exif_meta = process_and_save_image(
                file.stream,
                UPLOAD_FOLDER,
                THUMBNAIL_FOLDER,
                base_name,
            )
        except InvalidImageError as exc:
            return render_template("upload.html", username=get_username(), error=str(exc)), 400

        now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        username = get_username()
        with get_db() as conn:
            conn.execute(
                """
                INSERT INTO images (
                    filename, thumbnail_filename, uploader_ip, uploader_device,
                    upload_time, uploader_name, camera_model, focal_length,
                    aperture, shutter_speed, iso
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    saved_filename,
                    thumb_filename,
                    user_ip,
                    device_id,
                    now_str,
                    username,
                    exif_meta["camera_model"],
                    exif_meta["focal_length"],
                    exif_meta["aperture"],
                    exif_meta["shutter_speed"],
                    exif_meta["iso"],
                ),
            )
            conn.execute(
                "INSERT INTO upload_log (device_id, user_ip, upload_time) VALUES (?, ?, ?)",
                (device_id, user_ip, now_str),
            )

        resp = redirect(url_for("index"))
        _set_device_cookie(resp, device_id)
        return resp

    return render_template("upload.html", username=get_username(), error=None)


# ------------------ 图片详情 ------------------
@app.route("/image/<int:image_id>")
def image_detail(image_id: int):
    with get_db() as conn:
        row = conn.execute("SELECT * FROM images WHERE id = ?", (image_id,)).fetchone()
        if not row:
            abort(404)
        comment_rows = conn.execute(
            "SELECT * FROM comments WHERE image_id = ? ORDER BY comment_time ASC, id ASC",
            (image_id,),
        ).fetchall()

    is_admin = bool(session.get("is_admin", False))
    username = get_username()
    image = dict(row)
    image["thumb"] = _resolve_thumb(row)
    image["can_delete"] = is_admin or _is_owner(row["uploader_ip"], row["uploader_device"])

    # Organize top-level comments and replies cleanly.
    top_comments = []
    replies_by_parent: dict[int, list[dict]] = {}
    for c_row in comment_rows:
        item = dict(c_row)
        item["can_delete"] = is_admin or _is_owner(c_row["user_ip"], c_row["user_device"])
        parent_id = c_row["parent_id"]
        if parent_id:
            replies_by_parent.setdefault(int(parent_id), []).append(item)
        else:
            top_comments.append(item)

    for c_item in top_comments:
        c_item["replies"] = replies_by_parent.get(c_item["id"], [])

    exif_items = [
        ("相机", image.get("camera_model")),
        ("焦段", image.get("focal_length")),
        ("光圈", image.get("aperture")),
        ("快门", image.get("shutter_speed")),
        ("ISO", image.get("iso")),
    ]
    exif_display = [(k, v) for k, v in exif_items if v]

    return render_template(
        "image.html",
        image=image,
        comments=top_comments,
        exif_display=exif_display,
        username=username,
    )


# ------------------ 下载图片 ------------------
@app.route("/download/<path:filename>")
def download(filename: str):
    if Path(filename).name != filename:
        abort(400)
    return send_from_directory(UPLOAD_FOLDER, filename, as_attachment=True)


# ------------------ 删除图片 ------------------
@app.route("/delete/<int:image_id>", methods=["POST"])
def delete_image(image_id: int):
    with get_db() as conn:
        img = conn.execute(
            "SELECT filename, thumbnail_filename, uploader_ip, uploader_device FROM images WHERE id = ?",
            (image_id,),
        ).fetchone()
        if not img:
            return jsonify({"success": False, "message": "图片不存在"}), 404

        is_admin = bool(session.get("is_admin", False))
        if not (is_admin or _is_owner(img["uploader_ip"], img["uploader_device"])):
            return jsonify({"success": False, "message": "无权限删除"}), 403

        # Delete files safely (only basename within target directories).
        for folder, fname in (
            (UPLOAD_FOLDER, img["filename"]),
            (THUMBNAIL_FOLDER, img["thumbnail_filename"]),
        ):
            if fname and Path(fname).name == fname:
                target = Path(folder) / fname
                try:
                    if target.is_file():
                        target.unlink()
                except OSError as exc:
                    logger.warning("Failed to delete file %s: %s", target, exc)

        conn.execute(
            "DELETE FROM comment_likes WHERE comment_id IN (SELECT id FROM comments WHERE image_id = ?)",
            (image_id,),
        )
        conn.execute("DELETE FROM comments WHERE image_id = ?", (image_id,))
        conn.execute("DELETE FROM likes WHERE image_id = ?", (image_id,))
        conn.execute("DELETE FROM images WHERE id = ?", (image_id,))

    return jsonify({"success": True})


# ------------------ 点赞 ------------------
@app.route("/like/<int:image_id>", methods=["POST"])
def like(image_id: int):
    user_ip = _client_ip()
    device_id = _device_id()
    if not device_id:
        return jsonify({"success": False, "message": "请刷新页面后重试"}), 400

    username = get_username()
    with get_db() as conn:
        exists = conn.execute("SELECT id FROM images WHERE id = ?", (image_id,)).fetchone()
        if not exists:
            return jsonify({"success": False, "message": "图片不存在"}), 404

        already = conn.execute(
            "SELECT id FROM likes WHERE image_id = ? AND user_ip = ? AND user_device = ?",
            (image_id, user_ip, device_id),
        ).fetchone()
        if already:
            return jsonify({"success": False, "message": "您已经点过赞了"})

        conn.execute(
            "INSERT INTO likes (image_id, user_ip, user_device, username) VALUES (?, ?, ?, ?)",
            (image_id, user_ip, device_id, username),
        )
        conn.execute("UPDATE images SET likes = likes + 1 WHERE id = ?", (image_id,))

    return jsonify({"success": True})


# ------------------ 点赞用户名单 ------------------
@app.route("/like_users/<int:image_id>")
def like_users(image_id: int):
    with get_db() as conn:
        rows = conn.execute(
            "SELECT username FROM likes WHERE image_id = ? ORDER BY id DESC",
            (image_id,),
        ).fetchall()
    return jsonify([row["username"] or "匿名" for row in rows])


# ------------------ 评论 ------------------
@app.route("/comment/<int:image_id>", methods=["POST"])
def comment(image_id: int):
    comment_text = request.form.get("comment", "").strip()[:2000]
    if not comment_text:
        return redirect(url_for("image_detail", image_id=image_id))

    parent_raw = request.form.get("parent_id", "").strip()
    parent_id = int(parent_raw) if parent_raw.isdigit() else None

    user_ip = _client_ip()
    device_id = _device_id() or str(uuid.uuid4())
    username = get_username()

    with get_db() as conn:
        exists = conn.execute("SELECT id FROM images WHERE id = ?", (image_id,)).fetchone()
        if not exists:
            abort(404)
        if parent_id is not None:
            parent = conn.execute(
                "SELECT id FROM comments WHERE id = ? AND image_id = ?",
                (parent_id, image_id),
            ).fetchone()
            if not parent:
                parent_id = None

        conn.execute(
            """
            INSERT INTO comments (
                image_id, user_ip, user_device, username, comment, comment_time, parent_id
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                image_id,
                user_ip,
                device_id,
                username,
                comment_text,
                datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                parent_id,
            ),
        )

    resp = redirect(url_for("image_detail", image_id=image_id))
    _set_device_cookie(resp, device_id)
    return resp


# ------------------ 评论点赞（带去重） ------------------
@app.route("/comment_like/<int:comment_id>", methods=["POST"])
def comment_like(comment_id: int):
    user_ip = _client_ip()
    device_id = _device_id()
    if not device_id:
        return jsonify({"success": False, "message": "请刷新页面后重试"}), 400

    with get_db() as conn:
        exists = conn.execute("SELECT id FROM comments WHERE id = ?", (comment_id,)).fetchone()
        if not exists:
            return jsonify({"success": False, "message": "评论不存在"}), 404

        try:
            conn.execute(
                "INSERT INTO comment_likes (comment_id, user_ip, user_device) VALUES (?, ?, ?)",
                (comment_id, user_ip, device_id),
            )
            conn.execute("UPDATE comments SET likes = likes + 1 WHERE id = ?", (comment_id,))
        except sqlite3.IntegrityError:
            return jsonify({"success": False, "message": "您已经点过赞了"})

    return jsonify({"success": True})


# ------------------ 删除评论（本人和管理员） ------------------
@app.route("/delete_comment/<int:comment_id>", methods=["POST"])
def delete_comment(comment_id: int):
    is_admin = bool(session.get("is_admin", False))
    with get_db() as conn:
        row = conn.execute(
            "SELECT user_ip, user_device FROM comments WHERE id = ?",
            (comment_id,),
        ).fetchone()
        if not row:
            return jsonify({"success": False, "message": "评论不存在"}), 404

        if not (is_admin or _is_owner(row["user_ip"], row["user_device"])):
            return jsonify({"success": False, "message": "无权限删除"}), 403

        def delete_with_replies(cid: int) -> None:
            sub_rows = conn.execute(
                "SELECT id FROM comments WHERE parent_id = ?",
                (cid,),
            ).fetchall()
            for sub in sub_rows:
                delete_with_replies(sub["id"])
            conn.execute("DELETE FROM comment_likes WHERE comment_id = ?", (cid,))
            conn.execute("DELETE FROM comments WHERE id = ?", (cid,))

        delete_with_replies(comment_id)

    return jsonify({"success": True})


# ------------------ 健康检查 ------------------
@app.route("/healthz")
def healthz():
    return jsonify({"status": "ok"})


# Initialize schema on import so gunicorn workers start ready.
init_db()

if __name__ == "__main__":
    port = int(os.environ.get("PORT", "8000"))
    debug = _env_bool("FLASK_DEBUG", default=False)
    host = os.environ.get("HOST", "127.0.0.1")
    app.run(host=host, port=port, debug=debug)
