# 相册

闲着没事整的 用于当个相册访问手机上的avif

以下内容由ai生成

# 本地媒体管理器

一个基于 Flask 的本地媒体文件管理工具，专为 Android/Termux 环境设计，提供相册管理、格式转换、缩略图生成和局域网共享等功能。

## 主要功能

- **媒体索引**：自动扫描配置的相册目录，建立媒体文件索引
- **缩略图生成**：异步生成方形缩略图，提升浏览体验
- **格式转换**：支持图片/视频格式转换（AVIF、WebP、MP4 等）
- **导出/导入**：在外部相册和内部相册之间迁移文件
- **分享集成**：调用 Termux 原生分享功能
- **局域网共享**：支持多用户访问，可控制分享范围
- **实时状态**：后台持续扫描，增量更新索引

## 支持的格式

**图片**：JPG, JPEG, PNG, WebP, GIF, BMP, HEIC, HEIF, AVIF, JXL, APNG, MNG  
**视频**：MP4, M4V, MOV, MKV, WebM, AVI, IVF, OBU

## 快速开始

### 环境要求
- Python 3.8+
- FFmpeg（包含 ffprobe）

### 安装
```bash
# 克隆项目
git clone <repository-url>

# 安装依赖
pip install flask

# 确保 ffmpeg 可用（Termux 用户）
pkg install ffmpeg
```

运行

```bash
python app.py
```

访问 http://127.0.0.1:1111 打开 Web 界面

配置说明

首次运行自动生成 config.json：

```json
{
  "host": "127.0.0.1",
  "listen_host": "0.0.0.0",
  "port": 1111,
  "albums": [
    {"id": "dcim", "name": "DCIM", "path": "/sdcard/DCIM", "type": "external"},
    {"id": "internal-picture", "name": "内部相册", "path": "/sdcard/Picture", "type": "internal"}
  ],
  "thumb_max_size": 360,
  "scan_interval_seconds": 5,
  "export_dir": "/sdcard/Pictures/xlce"
}
```

API 端点

端点 方法 说明
/api/media GET 获取媒体列表
/api/media/<id>/info GET 获取媒体详情
/api/media/<id>/convert POST 转换格式
/api/media/<id>/export POST 导出到外部
/api/media/<id>/import POST 导入到内部
/api/media/<id>/share POST 分享文件
/api/jobs/<id> GET 查询任务状态
/api/reindex POST 手动重建索引
/api/lan-share GET/POST 局域网共享配置

架构特点

· 无数据库：使用 JSON 文件缓存索引（index_cache.json）
· 异步任务：转换、导出等操作后台执行，返回 job_id 轮询状态
· 缩略图池：多进程生成缩略图，不阻塞主服务
· 增量扫描：只更新变化的文件，保留已有元数据
· 安全路径：防止目录遍历攻击，LAN 模式限制访问范围

目录结构

```
/
├── app.py                 # 主程序
├── config.json            # 配置文件（自动生成）
├── index_cache.json       # 索引缓存
├── log.txt                # 日志文件
├── lan_share_state.json   # 共享状态
├── .cache/                # 缓存目录
│   ├── thumbs/            # 缩略图存储
│   └── share/             # 分享临时文件
└── templates/
    └── index.html         # Web 界面
```

