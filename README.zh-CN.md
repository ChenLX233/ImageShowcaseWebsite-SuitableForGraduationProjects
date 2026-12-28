<div align="center">

# Contact Sheet · 印相联系表

*克制、纯粹、以照片为主角的网页画廊。*

让界面退到后台，把画面留给作品 —— 基于 Flask、Pillow、WebP 与 SQLite 构建。

[English](README.md) &nbsp;|&nbsp; [简体中文](README.zh-CN.md)

</div>

<p align="center">
  <img src="docs/preview.png" alt="Contact Sheet 暗黑模式等高对齐画廊预览" width="100%">
</p>

---

## 设计理念

大多数自建图床把照片埋没在渐变色块、繁杂按钮和花哨特效之下。**Contact Sheet** 的灵感来自传统暗房的“印相联系表”与极简摄影社区：

- **中性画布**：日间为 `#fafafa` 纸面灰白，夜间为 `#0a0a0b` 深空黑，去掉粒子背景与炫目渐变。
- **等高对齐行布局**：零依赖前端算法实现类 Flickr 的 Justified Row Grid，保留每张照片的原始横竖比例，各行边缘整齐对齐。
- **信息按需显现**：首页静止时只留照片本身，悬停时轻盈浮现署名、日期/EXIF 摘要与点赞按钮；完整参数与楼中楼评论收进分栏式详情页。

## 核心特性

- **图片处理流水线（`image_utils.py`）**：通过 Pillow 校验真实图像头（限制最大像素防解压炸弹），自动纠正方向，提取安全拍摄参数（机型、焦段、光圈、快门、ISO），**剥离 GPS 等隐私元数据**，并生成 `800px` 宽的 WebP 缩略图。
- **后端安全加固（`app.py`）**：`SECRET_KEY` 与管理员口令哈希 `ADMIN_PASSWORD_HASH` 均由环境变量注入；全局 `POST` 表单与 AJAX 启用 CSRF 校验；模板严格默认转义（移除 `|safe`）；内置 `ProxyFix` 适配 Nginx/Cloudflare；图片与评论点赞均已去重；非管理员限流为 2 分钟 1 次；提供 `/healthz` 健康检查。
- **可选 Live2D 看板娘**：保留原有资源并通过 `ENABLE_LIVE2D=false` 默认关闭，按需开启。
- **容器化部署**：提供非 root 用户运行的 `gunicorn` Dockerfile、仅监听 `127.0.0.1:8000` 的 `docker-compose.yml` 与 Nginx 反代示例，避免与 VPS 现有 `443` 端口冲突。

## 快速开始

### 本地运行

```bash
git clone https://github.com/ChenLX233/contact-sheet.git
cd contact-sheet

python3 -m venv .venv
source .venv/bin/activate   # Windows PowerShell: .venv\Scripts\Activate.ps1
pip install -r requirements.txt

cp .env.example .env
python3 app.py
```

浏览器打开 `http://127.0.0.1:8000`（请避开 `6666` 等浏览器受限端口）。

### 生成 `.env` 密钥与管理员哈希

```bash
# SECRET_KEY
python3 -c "import secrets; print(secrets.token_hex(32))"

# ADMIN_PASSWORD_HASH（留空则禁用管理员登录）
python3 -c "from werkzeug.security import generate_password_hash; print(generate_password_hash('YOUR_PASSWORD'))"
```

### Docker 部署（海外 VPS + Cloudflare）

```bash
cp .env.example .env
# 填入 SECRET_KEY、ADMIN_PASSWORD_HASH，并将 COOKIE_SECURE 设为 true
mkdir -p data static/uploads static/thumbnails
docker compose up -d --build
```

容器默认仅绑定本机 `127.0.0.1:8000`，使用 Nginx/Caddy 反代（参考 [`deploy/nginx.conf.example`](deploy/nginx.conf.example)），再开启 Cloudflare 代理缓存缩略图并隐藏源站 IP。

## 环境变量说明

| 变量 | 默认值 | 说明 |
| :--- | :--- | :--- |
| `SECRET_KEY` | 启动时随机生成 | Flask Session 与 CSRF 签名密钥（生产环境务必固定设置） |
| `ADMIN_PASSWORD_HASH` | *(空)* | Werkzeug 密码哈希，留空则关闭管理员登录 |
| `DATABASE_PATH` | `database.db` | SQLite 数据库路径（Docker 内为 `/app/data/database.db`） |
| `UPLOAD_FOLDER` | `static/uploads` | 优化后的大图存放目录 |
| `THUMBNAIL_FOLDER` | `static/thumbnails` | 自动生成的 WebP 缩略图目录 |
| `COOKIE_SECURE` | `false` | HTTPS 部署时设为 `true` |
| `TRUST_PROXY` | `true` | 启用 `ProxyFix` 解析反代真实访客 IP |
| `ENABLE_LIVE2D` | `false` | 是否启用可选的 Live2D 看板娘 |

## 项目结构

```text
.
├── app.py                   # Flask 路由、CSRF、数据库迁移与 ProxyFix
├── image_utils.py           # Pillow 图像校验、安全 EXIF 提取、WebP 缩略图
├── templates/
│   ├── base.html            # 极简单色设计系统、固定导航栏与弹窗
│   ├── index.html           # Justified 等高对齐画廊与悬停遮罩
│   ├── image.html           # 分栏式详情页、EXIF 网格与楼中楼评论
│   ├── upload.html          # 拖拽上传与即时预览
│   └── upload_limit.html    # HTTP 429 频率限制页
├── docs/preview.png         # 画廊预览截图
├── deploy/nginx.conf.example
├── Dockerfile
├── docker-compose.yml
├── .env.example
└── requirements.txt
```

## 许可证

[CC BY-NC 4.0](https://creativecommons.org/licenses/by-nc/4.0/)
