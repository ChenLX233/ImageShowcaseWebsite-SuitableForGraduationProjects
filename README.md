<div align="center">

# Contact Sheet

*A quiet, photo-first web gallery.*

UI steps back so photographs speak — built with Flask, Pillow, WebP, and SQLite.

[English](README.md) &nbsp;|&nbsp; [简体中文](README.zh-CN.md)

</div>

<p align="center">
  <img src="docs/preview.png" alt="Contact Sheet dark-mode justified gallery preview" width="100%">
</p>

---

## Philosophy

Most self-hosted image sites bury photographs under gradients, sidebars, and noisy chrome. **Contact Sheet** takes the opposite cue from darkroom contact sheets and minimalist photography platforms:

- **Neutral canvas**: pure `#fafafa` paper in light mode, `#0a0a0b` obsidian in dark mode — no particle backgrounds or loud gradients.
- **Justified rows**: a zero-dependency client-side row-packing layout preserves each frame's natural aspect ratio while keeping edges aligned.
- **Metadata on demand**: the gallery grid shows only photographs at rest; author, date/EXIF snippet, and quick like appear on hover. Full camera metadata and threaded comments live in the split-view detail page.

## Features

- **Media pipeline (`image_utils.py`)**: validates true image headers via Pillow (with decompression-bomb pixel limit), fixes EXIF orientation, extracts safe camera metadata (model, focal length, aperture, shutter speed, ISO), **strips GPS & private tags**, and generates `800px`-wide WebP thumbnails.
- **Hardened backend (`app.py`)**: environment-based `SECRET_KEY` and hashed `ADMIN_PASSWORD_HASH`, CSRF protection on all `POST` forms and AJAX requests, strict Jinja2 auto-escaping (no `|safe`), `ProxyFix` for reverse proxies, per-user deduplication for image and comment likes, upload rate limiting (1 per 2 minutes for non-admins), and `/healthz`.
- **Optional Live2D widget**: preserved behind `ENABLE_LIVE2D=false` by default to keep initial load fast and restrained.
- **Containerized deployment**: non-root `gunicorn` Dockerfile, loopback-bound `docker-compose.yml` (`127.0.0.1:8000`), and sample Nginx config for running behind Cloudflare.

## Quick Start

### Local

```bash
git clone https://github.com/ChenLX233/contact-sheet.git
cd contact-sheet

python3 -m venv .venv
source .venv/bin/activate   # Windows PowerShell: .venv\Scripts\Activate.ps1
pip install -r requirements.txt

cp .env.example .env
python3 app.py
```

Open `http://127.0.0.1:8000`.

### Generate Secrets for `.env`

```bash
# SECRET_KEY
python3 -c "import secrets; print(secrets.token_hex(32))"

# ADMIN_PASSWORD_HASH (admin login stays disabled if omitted)
python3 -c "from werkzeug.security import generate_password_hash; print(generate_password_hash('YOUR_PASSWORD'))"
```

### Docker (VPS + Cloudflare)

```bash
cp .env.example .env
# Set SECRET_KEY, ADMIN_PASSWORD_HASH, and COOKIE_SECURE=true
mkdir -p data static/uploads static/thumbnails
docker compose up -d --build
```

The container binds only to `127.0.0.1:8000` so you can front it with Nginx/Caddy (see [`deploy/nginx.conf.example`](deploy/nginx.conf.example)) without conflicting with existing services on port `443`. Putting your domain behind Cloudflare adds edge caching for thumbnails and hides the origin IP.

## Configuration

| Variable | Default | Purpose |
| :--- | :--- | :--- |
| `SECRET_KEY` | ephemeral random | Flask session & CSRF signing key (always set in production) |
| `ADMIN_PASSWORD_HASH` | *(empty)* | Werkzeug hash enabling admin login; disabled when blank |
| `DATABASE_PATH` | `database.db` | SQLite file path (`/app/data/database.db` in Docker) |
| `UPLOAD_FOLDER` | `static/uploads` | Optimized full-size images |
| `THUMBNAIL_FOLDER` | `static/thumbnails` | Auto-generated WebP thumbnails |
| `COOKIE_SECURE` | `false` | Set `true` behind HTTPS |
| `TRUST_PROXY` | `true` | Enable `ProxyFix` for Nginx / Cloudflare client IPs |
| `ENABLE_LIVE2D` | `false` | Toggle optional Live2D mascot widget |

## Structure

```text
.
├── app.py                   # Flask routes, CSRF, DB schema & migrations, ProxyFix
├── image_utils.py           # Pillow validation, privacy-safe EXIF, WebP thumbnails
├── templates/
│   ├── base.html            # Minimalist monochrome design system, header & modals
│   ├── index.html           # Justified row gallery & hover scrim
│   ├── image.html           # Split-view detail page, EXIF grid & nested comments
│   ├── upload.html          # Drag-and-drop uploader with client-side preview
│   └── upload_limit.html    # HTTP 429 rate-limit page
├── docs/preview.png         # Gallery screenshot
├── deploy/nginx.conf.example
├── Dockerfile
├── docker-compose.yml
├── .env.example
└── requirements.txt
```

## License

[CC BY-NC 4.0](https://creativecommons.org/licenses/by-nc/4.0/)
