# Image Showcase Gallery

A lightweight, security-hardened photography gallery built with **Flask**, **Pillow**, and **SQLite**, featuring automatic WebP thumbnail generation, privacy-safe EXIF metadata extraction, nested comments, dynamic accent colors, dark mode, and Docker deployment support.

这是一个基于 **Flask + Pillow + SQLite** 的轻量级摄影作品展示网站。项目从最初的高中探究性学习原型重构而来，现已完成核心安全加固、图片压缩与隐私元数据剥离流水线、模板解耦及容器化部署配置。

---

## Key Features / 核心特性

- **Image Processing Pipeline / 图片优化流水线**
  - Server-side image validation via Pillow (`verify()` + decompression bomb pixel cap).
  - Automatic EXIF orientation fix, **safe camera metadata extraction** (model, focal length, aperture, shutter speed, ISO), and **GPS/privacy tag stripping** before saving.
  - Automatic **WebP thumbnail generation** (max width `800px`) for the masonry gallery with native `loading="lazy"` and pagination.
- **Security Hardening / 安全加固**
  - Environment-based `SECRET_KEY` and hashed `ADMIN_PASSWORD_HASH` (no hardcoded secrets).
  - Jinja2 auto-escaping (fixes stored XSS) and safe DOM rendering (`textContent`) for like-user lists.
  - CSRF token protection across all `POST` forms and AJAX `fetch` endpoints.
  - Per-user deduplication for both image likes and comment likes (`comment_likes` table with `UNIQUE` constraint).
  - `ProxyFix` support for accurate client IP detection behind Nginx / Cloudflare.
  - Non-root Docker container running `gunicorn`, bound to `127.0.0.1:8000` by default.
- **Gallery Experience / 浏览与交互体验**
  - Responsive 3/2/1-column masonry layout with `ColorThief` dynamic hover borders.
  - Dark mode toggle persisted in `localStorage`.
  - Nested comments (replies) with recursive owner/admin deletion.
  - Upload rate limiting (1 upload per 2 minutes for non-admin users).
  - Optional Live2D mascot widget (`ENABLE_LIVE2D=true/false`, disabled by default for faster load).

---

## Project Structure / 项目结构

```text
.
├── app.py                   # Flask app, routes, CSRF, DB migrations, ProxyFix
├── image_utils.py           # Pillow validation, safe EXIF extraction, WebP thumbnails
├── requirements.txt         # Python dependencies (Flask, Werkzeug, Pillow, gunicorn, python-dotenv)
├── .env.example             # Environment variable template
├── Dockerfile               # Non-root production container with healthcheck
├── docker-compose.yml       # Loopback-bound Compose config with persistent volumes
├── deploy/
│   └── nginx.conf.example   # Reverse-proxy template for VPS + Cloudflare
├── static/
│   ├── favicon.ico
│   ├── particles.json
│   └── live2d/              # Optional mascot assets
└── templates/
    ├── base.html            # Shared layout, dark mode, CSRF fetch helper
    ├── index.html           # Masonry gallery with WebP thumbnails & pagination
    ├── image.html           # Detail view, EXIF badges, nested comments
    ├── upload.html          # Upload form & validation errors
    └── upload_limit.html    # HTTP 429 rate-limit page
```

---

## Local Quick Start / 本地运行

1. **Install dependencies / 安装依赖**
   ```bash
   python3 -m venv .venv
   source .venv/bin/activate
   pip install -r requirements.txt
   ```

2. **Configure environment / 配置环境变量**
   ```bash
   cp .env.example .env
   ```
   Generate a secret key and an admin password hash:
   ```bash
   python3 -c "import secrets; print(secrets.token_hex(32))"
   python3 -c "from werkzeug.security import generate_password_hash; print(generate_password_hash('YOUR_PASSWORD'))"
   ```
   Paste the outputs into `SECRET_KEY` and `ADMIN_PASSWORD_HASH` in `.env`.

3. **Run the server / 启动服务**
   ```bash
   python3 app.py
   ```
   Visit `http://127.0.0.1:8000`.

---

## Deploy with Docker (VPS + Cloudflare) / 容器化部署

Designed to run safely alongside other services on an existing overseas VPS (no port `443` conflict, binds only to `127.0.0.1:8000`):

```bash
cp .env.example .env
# Edit .env: set SECRET_KEY, ADMIN_PASSWORD_HASH, and COOKIE_SECURE=true
mkdir -p data static/uploads static/thumbnails
docker compose up -d --build
```

Then:
1. Point your reverse proxy (Nginx / Caddy) to `http://127.0.0.1:8000` (see `deploy/nginx.conf.example`).
2. Put your domain behind **Cloudflare** (proxied / orange cloud) to hide the origin IP and cache thumbnails at the edge.
3. Verify health at `http://127.0.0.1:8000/healthz`.

---

## Cleaning Previous Git History / 历史提交清理说明

Runtime databases (`database.db`), large sample uploads, and server statistics (`static/report.html`) are now excluded via `.gitignore` and untracked from the repository index. If you previously committed real secret keys or passwords, rotate them immediately and optionally rewrite history with `git filter-repo` before making the repository public.

---

## License / 许可证

[CC BY-NC 4.0](https://creativecommons.org/licenses/by-nc/4.0/)
