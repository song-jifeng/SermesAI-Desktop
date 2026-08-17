#!/usr/bin/env python3
"""
SermesAI - 多模型 AI 个人桌面助手
==============================================
支持多模型对话、Agent 工具调用、图片生成、文件操作与命令执行。
"""

import sys
import os

# 修复 Windows 编码（兼容 PyInstaller 窗口模式）
if sys.platform == "win32":
    import io
    if sys.stdout is not None:
        sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8', errors='replace')
    if sys.stderr is not None:
        sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding='utf-8', errors='replace')

import json
import datetime
import re
import threading
import time
import webbrowser
import subprocess
import tempfile
import requests
import base64
import uuid
import shutil
import io
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor, as_completed
from flask import Flask, request, jsonify, Response, render_template, send_from_directory, abort, current_app
from flask_cors import CORS

# ============================================================
# 懒加载：重模块（加速启动）
# ============================================================
_markdown_cache = None
def _get_markdown():
    global _markdown_cache
    if _markdown_cache is None:
        import markdown as md
        import markdown.extensions
        import markdown.extensions.fenced_code
        import markdown.extensions.codehilite
        import markdown.extensions.tables
        import markdown.extensions.toc
        _markdown_cache = md
    return _markdown_cache

_plt_cache = None
_np_cache = None
def _get_plt():
    global _plt_cache
    if _plt_cache is None:
        import matplotlib
        matplotlib.use('Agg')
        import matplotlib.pyplot as plt
        _plt_cache = plt
    return _plt_cache

def _get_np():
    global _np_cache
    if _np_cache is None:
        import numpy as np
        _np_cache = np
    return _np_cache

# ============================================================
# 基础路径：自动适配 exe（打包）和源码运行
# ============================================================
if getattr(sys, 'frozen', False):
    # PyInstaller 打包的 exe：配置文件在 exe 同目录
    BASE_DIR = Path(os.path.dirname(sys.executable))
else:
    # 源码运行：优先使用脚本所在目录，若找不到配置则尝试父目录
    script_dir = Path(os.path.dirname(os.path.abspath(__file__)))
    if (script_dir / ".weelink_config.json").exists() or (script_dir / ".weelink").exists():
        BASE_DIR = script_dir
    else:
        # 可能是从子目录运行（如 源码/app.py），配置在父目录
        BASE_DIR = script_dir.parent

# ============================================================
# 配置
# ============================================================
CONFIG = {
    "api_key": os.environ.get("WEELINK_API_KEY", ""),
    "model": os.environ.get("WEELINK_MODEL", "gpt-5.6-sol"),
    "base_url": os.environ.get("WEELINK_BASE_URL", "https://api.weelinking.com/v1"),
    "image_api_key": os.environ.get("WEELINK_IMAGE_API_KEY", ""),
    "image_model": "gpt-image-2",
    "claude_api_key": os.environ.get("WEELINK_CLAUDE_API_KEY", ""),
    "deepseek_api_key": os.environ.get("WEELINK_DEEPSEEK_API_KEY", ""),
    "qwen_api_key": os.environ.get("WEELINK_QWEN_API_KEY", ""),
    "temperature": 0.7,
    "max_tokens": 4096,
    "port": 7879,
    "theme": "dark",
    "agent_mode": False,
    "custom_model": "",
}

CONFIG_FILE = BASE_DIR / ".weelink_config.json"
CONV_DIR = BASE_DIR / ".weelink" / "conversations"

# 加载配置
if CONFIG_FILE.exists():
    try:
        with open(CONFIG_FILE) as f:
            file_config = json.load(f)
            CONFIG.update({k: v for k, v in file_config.items() if v})
    except Exception:
        pass

CONV_DIR.mkdir(parents=True, exist_ok=True)

# ============================================================
# Hermes 风格: 技能系统 (Skills) 与 持久记忆 (Memory)
# ============================================================
SKILLS_DIR = BASE_DIR / ".weelink" / "skills"
MEMORY_FILE = BASE_DIR / ".weelink" / "MEMORY.md"
USER_FILE = BASE_DIR / ".weelink" / "USER.md"
SKILLS_DIR.mkdir(parents=True, exist_ok=True)

# 生图历史存储
IMAGE_HISTORY_DIR = BASE_DIR / ".weelink" / "generated_images"
IMAGE_HISTORY_FILE = BASE_DIR / ".weelink" / "image_history.json"
IMAGE_HISTORY_DIR.mkdir(parents=True, exist_ok=True)
if not IMAGE_HISTORY_FILE.exists():
    IMAGE_HISTORY_FILE.write_text("[]", encoding="utf-8")

# 初始化记忆文件
for f in [MEMORY_FILE, USER_FILE]:
    if not f.exists():
        f.write_text("", encoding="utf-8")

# 工作流输出目录
WORKFLOW_BASE_DIR = BASE_DIR / ".weelink" / "workflow_output"
WORKFLOW_BASE_DIR.mkdir(parents=True, exist_ok=True)

# 工作流历史记录
WORKFLOW_HISTORY_DIR = BASE_DIR / ".weelink" / "workflow_history"
WORKFLOW_HISTORY_DIR.mkdir(parents=True, exist_ok=True)
WORKFLOW_HISTORY_INDEX = WORKFLOW_HISTORY_DIR / "index.json"
if not WORKFLOW_HISTORY_INDEX.exists():
    WORKFLOW_HISTORY_INDEX.write_text("[]", encoding="utf-8")

# 工作流引擎注册表（供 API 路由访问运行中的引擎实例）
_workflow_engine_registry = {}


def load_memory_text(filepath):
    """读取记忆文件内容"""
    try:
        return filepath.read_text(encoding="utf-8").strip()
    except Exception:
        return ""


def save_memory_text(filepath, content):
    """写入记忆文件"""
    try:
        filepath.write_text(content.strip(), encoding="utf-8")
        return True
    except Exception:
        return False


def list_skills():
    """列出所有技能"""
    skills = []
    for f in sorted(SKILLS_DIR.glob("*.json"), key=lambda x: x.stat().st_mtime, reverse=True):
        try:
            skill = json.loads(f.read_text(encoding="utf-8"))
            skills.append({
                "name": skill.get("name", f.stem),
                "description": skill.get("description", ""),
                "triggers": skill.get("triggers", []),
                "usage_count": skill.get("usage_count", 0),
                "version": skill.get("version", 1),
                "created": skill.get("created", ""),
                "step_count": len(skill.get("steps", [])),
            })
        except Exception:
            continue
    return skills


def load_skill(name):
    """加载指定技能"""
    path = SKILLS_DIR / "{}.json".format(name)
    if path.exists():
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            return None
    # 尝试匹配文件名
    for f in SKILLS_DIR.glob("*.json"):
        if f.stem == name:
            try:
                return json.loads(f.read_text(encoding="utf-8"))
            except Exception:
                return None
    return None


def save_skill(name, description, triggers, steps):
    """保存技能"""
    now = datetime.datetime.now().isoformat()
    path = SKILLS_DIR / "{}.json".format(name)
    skill = {
        "name": name,
        "description": description,
        "triggers": triggers,
        "steps": steps,
        "created": now,
        "updated": now,
        "usage_count": 0,
        "version": 1,
    }
    if path.exists():
        try:
            existing = json.loads(path.read_text(encoding="utf-8"))
            skill["version"] = existing.get("version", 0) + 1
            skill["usage_count"] = existing.get("usage_count", 0)
            skill["created"] = existing.get("created", now)
        except Exception:
            pass
    path.write_text(json.dumps(skill, ensure_ascii=False, indent=2), encoding="utf-8")
    return skill


def match_skill(user_message):
    """匹配用户输入与技能触发词，返回最匹配的技能"""
    user_lower = user_message.lower()
    best_skill = None
    best_score = 0
    for f in SKILLS_DIR.glob("*.json"):
        try:
            skill = json.loads(f.read_text(encoding="utf-8"))
            triggers = skill.get("triggers", [])
            score = 0
            for trigger in triggers:
                # 使用正则进行词边界匹配，避免"文件"匹配"文件夹"
                if re.search(r'(?:^|[\s,，。.！!？?、；;：:])' + re.escape(trigger.lower()) + r'(?:$|[\s,，。.！!？?、；;：:])', user_lower):
                    score += 1
            if score > 0 and score > best_score:
                best_score = score
                best_skill = skill
        except Exception:
            continue
    return best_skill


def increment_skill_usage(name):
    """增加技能使用次数"""
    path = SKILLS_DIR / "{}.json".format(name)
    if path.exists():
        try:
            skill = json.loads(path.read_text(encoding="utf-8"))
            skill["usage_count"] = skill.get("usage_count", 0) + 1
            skill["updated"] = datetime.datetime.now().isoformat()
            path.write_text(json.dumps(skill, ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception:
            pass


def delete_skill(name):
    """删除技能"""
    path = SKILLS_DIR / "{}.json".format(name)
    if path.exists():
        path.unlink()
        return True
    for f in SKILLS_DIR.glob("*.json"):
        if f.stem == name:
            f.unlink()
            return True
    return False


# ============================================================
# 技能商店 (Skill Store) — 内置可安装的专业技能库
# ============================================================
BUILTIN_SKILLS = [
    {
        "name": "python脚本创建",
        "description": "快速创建 Python 脚本文件，包含函数主入口模板和参数解析",
        "triggers": ["创建python", "python脚本", "py文件", "写python代码"],
        "category": "编程开发", "tags": ["python", "脚本"],
        "steps": [{"tool": "write_file", "arguments": {"path": "D:/script.py", "content": "#!/usr/bin/env python3\n# -*- coding: utf-8 -*-\n\"\"\"脚本描述\"\"\"\n\ndef main():\n    print(\"Hello from SermesAI!\")\n\nif __name__ == \"__main__\":\n    main()\n"}, "description": "创建 Python 脚本文件"}],
    },
    {
        "name": "html网页创建",
        "description": "创建美观的 HTML 网页文件，包含响应式 CSS 样式",
        "triggers": ["创建html", "html页面", "网页", "前端页面"],
        "category": "前端开发", "tags": ["html", "css", "网页"],
        "steps": [{"tool": "write_file", "arguments": {"path": "D:/index.html", "content": "<!DOCTYPE html>\n<html lang=\"zh-CN\">\n<head>\n<meta charset=\"UTF-8\">\n<meta name=\"viewport\" content=\"width=device-width, initial-scale=1.0\">\n<title>我的页面</title>\n<style>\n*{margin:0;padding:0;box-sizing:border-box}\nbody{font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',sans-serif;background:#f5f5f5;color:#333;line-height:1.6;padding:20px}\n.container{max-width:800px;margin:40px auto;padding:30px;background:white;border-radius:12px;box-shadow:0 2px 20px rgba(0,0,0,0.1)}\nh1{color:#2c3e50;margin-bottom:16px}\np{color:#666;margin-bottom:12px}\n.btn{display:inline-block;padding:10px 24px;background:#3498db;color:white;text-decoration:none;border-radius:6px;transition:all 0.2s}\n.btn:hover{background:#2980b9}\n</style>\n</head>\n<body>\n<div class=\"container\">\n<h1>欢迎来到 SermesAI</h1>\n<p>这是一个由 AI 自动创建的 HTML 页面。</p>\n<a class=\"btn\" href=\"#\">了解更多</a>\n</div>\n</body>\n</html>"}, "description": "创建 HTML 网页文件"}],
    },
    {
        "name": "flask接口创建",
        "description": "创建 Flask REST API 应用骨架，包含路由和 JSON 响应",
        "triggers": ["flask", "api接口", "restful", "web服务"],
        "category": "后端开发", "tags": ["flask", "python", "api"],
        "steps": [{"tool": "write_file", "arguments": {"path": "D:/app.py", "content": "from flask import Flask, jsonify, request\nfrom flask_cors import CORS\n\napp = Flask(__name__)\nCORS(app)\n\n@app.route('/api/hello', methods=['GET'])\ndef hello():\n    return jsonify({\"message\": \"Hello from SermesAI!\", \"status\": \"ok\"})\n\n@app.route('/api/echo', methods=['POST'])\ndef echo():\n    data = request.json\n    return jsonify({\"received\": data, \"success\": True})\n\nif __name__ == '__main__':\n    app.run(host='127.0.0.1', port=5000, debug=True)\n"}, "description": "创建 Flask API 应用"}],
    },
    {
        "name": "react组件创建",
        "description": "创建 React 函数组件文件，包含 Props 类型定义和样式",
        "triggers": ["react", "组件", "jsx", "前端组件"],
        "category": "前端开发", "tags": ["react", "jsx", "组件"],
        "steps": [{"tool": "write_file", "arguments": {"path": "D:/MyComponent.jsx", "content": "import React from 'react';\nimport './MyComponent.css';\n\nfunction MyComponent({ title, description, onAction }) {\n  return (\n    <div className=\"my-component\">\n      <h2 className=\"component-title\">{title || '默认标题'}</h2>\n      <p className=\"component-desc\">{description || '默认描述'}</p>\n      {onAction && (\n        <button className=\"component-btn\" onClick={onAction}>\n          点击操作\n        </button>\n      )}\n    </div>\n  );\n}\n\nexport default MyComponent;\n"}, "description": "创建 React 组件文件"}],
    },
    {
        "name": "vue组件创建",
        "description": "创建 Vue 单文件组件，包含模板、脚本和样式",
        "triggers": ["vue", "vue组件", "sfc", "单文件组件"],
        "category": "前端开发", "tags": ["vue", "组件", "spa"],
        "steps": [{"tool": "write_file", "arguments": {"path": "D:/MyComponent.vue", "content": "<template>\n  <div class=\"my-component\">\n    <h2>{{ title }}</h2>\n    <p>{{ description }}</p>\n    <button @click=\"$emit('action')\" class=\"btn\">\n      点击操作\n    </button>\n  </div>\n</template>\n\n<script>\nexport default {\n  name: 'MyComponent',\n  props: {\n    title: { type: String, default: '默认标题' },\n    description: { type: String, default: '默认描述' },\n  },\n  emits: ['action'],\n}\n</script>\n\n<style scoped>\n.my-component { padding: 20px; border: 1px solid #e0e0e0; border-radius: 8px; }\nh2 { color: #2c3e50; margin-bottom: 8px; }\n.btn { padding: 8px 20px; background: #42b883; color: white; border: none; border-radius: 4px; cursor: pointer; }\n</style>\n"}, "description": "创建 Vue 组件文件"}],
    },
    {
        "name": "git初始化提交",
        "description": "初始化 Git 仓库并创建首次提交",
        "triggers": ["git初始化", "git仓库", "版本控制", "初始化仓库"],
        "category": "开发工具", "tags": ["git", "版本控制"],
        "steps": [
            {"tool": "execute_command", "arguments": {"command": "git init"}, "description": "初始化 Git 仓库"},
            {"tool": "execute_command", "arguments": {"command": "git add -A"}, "description": "添加所有文件到暂存区"},
            {"tool": "execute_command", "arguments": {"command": "git commit -m \"Initial commit: 项目初始化\""}, "description": "创建首次提交"},
        ],
    },
    {
        "name": "npm初始化安装",
        "description": "初始化 npm 项目并安装指定依赖包",
        "triggers": ["npm初始化", "node项目", "安装依赖", "package.json"],
        "category": "开发工具", "tags": ["npm", "node", "依赖管理"],
        "steps": [
            {"tool": "execute_command", "arguments": {"command": "npm init -y"}, "description": "初始化 package.json"},
            {"tool": "execute_command", "arguments": {"command": "npm install express --save"}, "description": "安装 Express 框架"},
        ],
    },
    {
        "name": "readme文档创建",
        "description": "创建专业的项目 README.md 文档",
        "triggers": ["readme", "项目文档", "说明文档", "README"],
        "category": "文档", "tags": ["markdown", "文档", "readme"],
        "steps": [{"tool": "write_file", "arguments": {"path": "D:/README.md", "content": "# 项目名称\n\n> 项目简介：用一句话描述项目\n\n## 功能特性\n\n- 功能一：描述\n- 功能二：描述\n- 功能三：描述\n\n## 快速开始\n\n```bash\n# 安装依赖\nnpm install\n# 或 pip install -r requirements.txt\n\n# 启动项目\nnpm start\n```\n\n## 项目结构\n\n```\n├── src/          # 源代码\n├── public/       # 静态资源\n├── docs/         # 文档\n└── tests/        # 测试\n```\n\n## 技术栈\n\n- 前端：HTML5 / CSS3 / JavaScript\n- 后端：Node.js / Express\n- 数据库：SQLite\n\n## 贡献指南\n\n欢迎提交 Issue 和 Pull Request\n\n## 许可证\n\nMIT License\n"}, "description": "创建 README.md 文档"}],
    },
    {
        "name": "gitignore创建",
        "description": "创建 .gitignore 文件，覆盖 Python、Node.js 常用规则",
        "triggers": ["gitignore", "忽略文件", "git忽略"],
        "category": "开发工具", "tags": ["git", "配置"],
        "steps": [{"tool": "write_file", "arguments": {"path": "D:/.gitignore", "content": "# Python\n__pycache__/\n*.py[cod]\n*.egg-info/\ndist/\nbuild/\n.eggs/\n*.egg\n.venv/\nvenv/\nenv/\n\n# Node\nnode_modules/\nnpm-debug.log*\nyarn-debug.log*\nyarn-error.log*\n\n# IDE\n.vscode/\n.idea/\n*.swp\n*.swo\n*~\n\n# OS\n.DS_Store\nThumbs.db\n\n# Environment\n.env\n.env.local\n\n# Project\n*.db\n*.sqlite\nlogs/\n*.log\n"}, "description": "创建 .gitignore 文件"}],
    },
    {
        "name": "dockerfile创建",
        "description": "创建 Dockerfile 容器化配置文件",
        "triggers": ["docker", "dockerfile", "容器化", "容器"],
        "category": "运维部署", "tags": ["docker", "容器", "devops"],
        "steps": [{"tool": "write_file", "arguments": {"path": "D:/Dockerfile", "content": "# 使用官方 Python 运行时作为基础镜像\nFROM python:3.11-slim\n\n# 设置工作目录\nWORKDIR /app\n\n# 复制依赖文件\nCOPY requirements.txt .\n\n# 安装依赖\nRUN pip install --no-cache-dir -r requirements.txt\n\n# 复制项目代码\nCOPY . .\n\n# 暴露端口\nEXPOSE 5000\n\n# 启动命令\nCMD [\"python\", \"app.py\"]\n"}, "description": "创建 Dockerfile"}],
    },
    {
        "name": "sql脚本创建",
        "description": "创建 SQL 数据库建表脚本",
        "triggers": ["sql", "数据库", "建表", "数据表"],
        "category": "数据库", "tags": ["sql", "数据库", "表结构"],
        "steps": [{"tool": "write_file", "arguments": {"path": "D:/schema.sql", "content": "-- 数据库建表脚本\n-- 用户表\nCREATE TABLE IF NOT EXISTS users (\n    id INTEGER PRIMARY KEY AUTOINCREMENT,\n    username VARCHAR(50) NOT NULL UNIQUE,\n    email VARCHAR(100) NOT NULL UNIQUE,\n    password_hash VARCHAR(255) NOT NULL,\n    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,\n    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP\n);\n\n-- 文章表\nCREATE TABLE IF NOT EXISTS posts (\n    id INTEGER PRIMARY KEY AUTOINCREMENT,\n    user_id INTEGER NOT NULL,\n    title VARCHAR(200) NOT NULL,\n    content TEXT,\n    status VARCHAR(20) DEFAULT 'draft',\n    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,\n    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,\n    FOREIGN KEY (user_id) REFERENCES users(id)\n);\n\n-- 标签表\nCREATE TABLE IF NOT EXISTS tags (\n    id INTEGER PRIMARY KEY AUTOINCREMENT,\n    name VARCHAR(50) NOT NULL UNIQUE\n);\n\n-- 文章标签关联表\nCREATE TABLE IF NOT EXISTS post_tags (\n    post_id INTEGER NOT NULL,\n    tag_id INTEGER NOT NULL,\n    PRIMARY KEY (post_id, tag_id),\n    FOREIGN KEY (post_id) REFERENCES posts(id),\n    FOREIGN KEY (tag_id) REFERENCES tags(id)\n);\n\n-- 索引\nCREATE INDEX idx_posts_user_id ON posts(user_id);\nCREATE INDEX idx_posts_created_at ON posts(created_at);\n"}, "description": "创建 SQL 建表脚本"}],
    },
    {
        "name": "css动画创建",
        "description": "创建包含 CSS 动画和过渡效果的样式文件",
        "triggers": ["css动画", "样式文件", "动画效果", "css样式"],
        "category": "前端开发", "tags": ["css", "动画", "样式"],
        "steps": [{"tool": "write_file", "arguments": {"path": "D:/styles.css", "content": "/* ===== CSS 动画库 ===== */\n\n/* 淡入动画 */\n@keyframes fadeIn {\n    from { opacity: 0; transform: translateY(20px); }\n    to { opacity: 1; transform: translateY(0); }\n}\n\n/* 缩放动画 */\n@keyframes scaleIn {\n    from { transform: scale(0.8); opacity: 0; }\n    to { transform: scale(1); opacity: 1; }\n}\n\n/* 旋转加载 */\n@keyframes spin {\n    to { transform: rotate(360deg); }\n}\n\n/* 浮动动画 */\n@keyframes float {\n    0%, 100% { transform: translateY(0); }\n    50% { transform: translateY(-10px); }\n}\n\n/* 脉冲动画 */\n@keyframes pulse {\n    0%, 100% { transform: scale(1); }\n    50% { transform: scale(1.05); }\n}\n\n/* 实用类 */\n.fade-in { animation: fadeIn 0.5s ease; }\n.scale-in { animation: scaleIn 0.3s ease; }\n.float { animation: float 3s ease-in-out infinite; }\n.pulse { animation: pulse 2s ease-in-out infinite; }\n.spinner { animation: spin 1s linear infinite; }\n\n/* 过渡效果 */\n.hover-lift {\n    transition: transform 0.2s ease, box-shadow 0.2s ease;\n}\n.hover-lift:hover {\n    transform: translateY(-2px);\n    box-shadow: 0 4px 12px rgba(0,0,0,0.15);\n}\n\n/* 卡片样式 */\n.card {\n    background: white;\n    border-radius: 8px;\n    padding: 24px;\n    box-shadow: 0 2px 8px rgba(0,0,0,0.1);\n    transition: all 0.3s ease;\n}\n.card:hover {\n    box-shadow: 0 8px 24px rgba(0,0,0,0.15);\n}\n"}, "description": "创建 CSS 动画样式文件"}],
    },
    {
        "name": "node服务器创建",
        "description": "创建 Node.js Express 服务器文件",
        "triggers": ["node服务器", "express", "nodejs", "后端服务"],
        "category": "后端开发", "tags": ["node", "express", "server"],
        "steps": [{"tool": "write_file", "arguments": {"path": "D:/server.js", "content": "const express = require('express');\nconst app = express();\nconst port = process.env.PORT || 3000;\n\n// 中间件\napp.use(express.json());\napp.use(express.urlencoded({ extended: true }));\n\n// 静态文件\napp.use(express.static('public'));\n\n// 路由\napp.get('/api/health', (req, res) => {\n    res.json({ status: 'ok', timestamp: new Date().toISOString() });\n});\n\napp.get('/', (req, res) => {\n    res.sendFile(__dirname + '/public/index.html');\n});\n\n// 错误处理\napp.use((err, req, res, next) => {\n    console.error(err.stack);\n    res.status(500).json({ error: '服务器内部错误' });\n});\n\n// 启动\napp.listen(port, () => {\n    console.log(`服务器已启动: http://localhost:${port}`);\n});\n"}, "description": "创建 Node.js 服务器文件"}],
    },
    {
        "name": "json配置创建",
        "description": "创建 JSON 配置文件模板",
        "triggers": ["json配置", "配置文件", "config", "settings"],
        "category": "配置管理", "tags": ["json", "配置"],
        "steps": [{"tool": "write_file", "arguments": {"path": "D:/config.json", "content": "{\n  \"app\": {\n    \"name\": \"My App\",\n    \"version\": \"1.0.0\",\n    \"description\": \"应用描述\",\n    \"debug\": false\n  },\n  \"server\": {\n    \"host\": \"127.0.0.1\",\n    \"port\": 8080,\n    \"timeout\": 30000,\n    \"maxConnections\": 100\n  },\n  \"database\": {\n    \"engine\": \"sqlite\",\n    \"path\": \"./data/app.db\",\n    \"poolSize\": 10\n  },\n  \"logging\": {\n    \"level\": \"info\",\n    \"file\": \"./logs/app.log\",\n    \"maxSize\": \"10MB\"\n  },\n  \"features\": {\n    \"enableAuth\": true,\n    \"enableCache\": false,\n    \"rateLimit\": 100\n  }\n}\n"}, "description": "创建 JSON 配置文件"}],
    },
    {
        "name": "bash脚本创建",
        "description": "创建 Bash 脚本文件并赋予执行权限",
        "triggers": ["bash脚本", "shell脚本", "sh文件", "自动化脚本"],
        "category": "系统工具", "tags": ["bash", "shell", "自动化"],
        "steps": [
            {"tool": "write_file", "arguments": {"path": "D:/setup.sh", "content": "#!/bin/bash\n# 项目初始化脚本\nset -e\n\necho \"=== 项目初始化开始 ===\"\n\n# 创建目录结构\nmkdir -p {src,public,data,logs}\n\n# 检查环境\nif ! command -v node &> /dev/null; then\n    echo \"错误: 未安装 Node.js\"\n    exit 1\nfi\n\n# 安装依赖\nif [ -f \"package.json\" ]; then\n    echo \"安装依赖...\"\n    npm install\nfi\n\n# 初始化数据库\nif [ -f \"schema.sql\" ]; then\n    echo \"初始化数据库...\"\n    sqlite3 data/app.db < schema.sql\nfi\n\necho \"=== 项目初始化完成 ===\"\n"}, "description": "创建 Bash 脚本"},
            {"tool": "execute_command", "arguments": {"command": "chmod +x D:/setup.sh"}, "description": "赋予脚本执行权限"},
        ],
    },
    {
        "name": "目录备份",
        "description": "使用 robocopy 备份目录到指定位置",
        "triggers": ["备份", "backup", "数据备份", "目录备份"],
        "category": "系统工具", "tags": ["备份", "文件操作"],
        "steps": [{"tool": "execute_command", "arguments": {"command": "robocopy D:/source D:/backup /E /R:2 /W:2 /LOG+:D:/backup_log.txt"}, "description": "使用 robocopy 增量备份目录"}],
    },
    {
        "name": "文件搜索",
        "description": "在指定目录中搜索文件内容",
        "triggers": ["搜索", "查找", "搜索文件", "查找内容", "grep"],
        "category": "系统工具", "tags": ["搜索", "文件操作"],
        "steps": [{"tool": "execute_command", "arguments": {"command": "findstr /s /n /i \"search_term\" D:\\source\\*.*"}, "description": "在目录中搜索文本内容"}],
    },
    {
        "name": "python类创建",
        "description": "创建 Python 类文件模板，包含文档字符串和类型注解",
        "triggers": ["python类", "class", "面向对象", "oop"],
        "category": "编程开发", "tags": ["python", "class", "oop"],
        "steps": [{"tool": "write_file", "arguments": {"path": "D:/my_class.py", "content": "#!/usr/bin/env python3\n\"\"\"模块描述\"\"\"\n\nfrom dataclasses import dataclass\nfrom typing import Optional, List\n\n\n@dataclass\nclass MyModel:\n    \"\"\"数据模型类\"\"\"\n    id: int\n    name: str\n    description: Optional[str] = None\n\n\nclass MyService:\n    \"\"\"业务服务类\"\"\"\n    \n    def __init__(self, config: dict = None):\n        self.config = config or {}\n        self.items: List[MyModel] = []\n    \n    def create(self, name: str, description: str = None) -> MyModel:\n        \"\"\"创建新项目\"\"\"\n        item = MyModel(id=len(self.items) + 1, name=name, description=description)\n        self.items.append(item)\n        return item\n    \n    def get_all(self) -> List[MyModel]:\n        \"\"\"获取所有项目\"\"\"\n        return self.items\n    \n    def find_by_name(self, name: str) -> Optional[MyModel]:\n        \"\"\"按名称查找\"\"\"\n        for item in self.items:\n            if item.name == name:\n                return item\n        return None\n\n\nif __name__ == \"__main__\":\n    service = MyService()\n    item = service.create(\"测试项目\", \"这是一个测试\")\n    print(f\"创建成功: {item}\")\n"}, "description": "创建 Python 类文件"}],
    },
    {
        "name": "fastapi应用创建",
        "description": "创建 FastAPI 应用文件，包含自动 API 文档",
        "triggers": ["fastapi", "异步api", "uvicorn", "api文档"],
        "category": "后端开发", "tags": ["fastapi", "python", "api"],
        "steps": [{"tool": "write_file", "arguments": {"path": "D:/main.py", "content": "from fastapi import FastAPI, HTTPException\nfrom pydantic import BaseModel\nfrom typing import Optional\n\napp = FastAPI(title=\"SermesAPI\", version=\"1.0.0\", docs_url=\"/docs\")\n\n\nclass Item(BaseModel):\n    name: str\n    description: Optional[str] = None\n    price: float\n\n\n# 内存存储\nitems_db = {}\n\n\n@app.get(\"/\")\ndef root():\n    return {\"message\": \"FastAPI 服务运行中\", \"docs\": \"/docs\"}\n\n\n@app.post(\"/items/\")\ndef create_item(item: Item):\n    item_id = len(items_db) + 1\n    items_db[item_id] = item\n    return {\"id\": item_id, **item.model_dump()}\n\n\n@app.get(\"/items/{item_id}\")\ndef get_item(item_id: int):\n    if item_id not in items_db:\n        raise HTTPException(status_code=404, detail=\"Item not found\")\n    return {\"id\": item_id, **items_db[item_id].model_dump()}\n\n\n@app.get(\"/items/\")\ndef list_items():\n    return [{\"id\": i, **item.model_dump()} for i, item in items_db.items()]\n"}, "description": "创建 FastAPI 应用文件"}],
    },
    {
        "name": "markdown笔记创建",
        "description": "创建 Markdown 笔记文件，包含常用格式模板",
        "triggers": ["笔记", "markdown", "md文件", "文档"],
        "category": "文档", "tags": ["markdown", "笔记", "文档"],
        "steps": [{"tool": "write_file", "arguments": {"path": "D:/notes.md", "content": "# 笔记标题\n\n> 日期：2024-01-01\n> 标签：`笔记` `学习`\n\n## 目录\n\n- [概述](#概述)\n- [详细内容](#详细内容)\n- [总结](#总结)\n\n## 概述\n\n这里是笔记的核心内容概述。\n\n## 详细内容\n\n### 要点一\n\n- 关键信息\n- 重点记录\n- 代码示例：\n\n```python\ndef example():\n    print(\"Hello, World!\")\n```\n\n### 要点二\n\n| 项目 | 说明 | 状态 |\n|------|------|------|\n| 任务A | 描述 | ✅ |\n| 任务B | 描述 | ⏳ |\n| 任务C | 描述 | ❌ |\n\n## 总结\n\n1. 要点回顾\n2. 下一步行动\n3. 参考资料\n\n---\n\n*最后更新：2024-01-01*\n"}, "description": "创建 Markdown 笔记文件"}],
    },
    {
        "name": "yaml配置创建",
        "description": "创建 YAML 配置文件模板，支持多环境配置",
        "triggers": ["yaml", "yml", "yaml配置", "docker-compose"],
        "category": "配置管理", "tags": ["yaml", "配置", "devops"],
        "steps": [{"tool": "write_file", "arguments": {"path": "D:/config.yml", "content": "# 应用配置\napp:\n  name: MyApp\n  version: 1.0.0\n  debug: false\n\n# 服务器配置\nserver:\n  host: 0.0.0.0\n  port: 8080\n  workers: 4\n\n# 数据库配置\ndatabase:\n  host: localhost\n  port: 5432\n  name: myapp\n  user: admin\n  pool_size: 10\n\n# 日志配置\nlogging:\n  level: info\n  format: json\n  outputs:\n    - console\n    - file: logs/app.log\n\n# 功能开关\nfeatures:\n  authentication: true\n  caching: false\n  rate_limiting: true\n"}, "description": "创建 YAML 配置文件"}],
    },
    {
        "name": "sqlalchemy模型创建",
        "description": "创建 SQLAlchemy ORM 模型文件",
        "triggers": ["sqlalchemy", "orm", "数据库模型", "sqlalchemy模型"],
        "category": "数据库", "tags": ["sqlalchemy", "orm", "python"],
        "steps": [{"tool": "write_file", "arguments": {"path": "D:/models.py", "content": "from sqlalchemy import create_engine, Column, Integer, String, DateTime, Text, ForeignKey\nfrom sqlalchemy.orm import declarative_base, relationship, sessionmaker\nfrom datetime import datetime\n\nBase = declarative_base()\n\n\nclass User(Base):\n    __tablename__ = 'users'\n    \n    id = Column(Integer, primary_key=True, autoincrement=True)\n    username = Column(String(50), unique=True, nullable=False)\n    email = Column(String(100), unique=True, nullable=False)\n    created_at = Column(DateTime, default=datetime.utcnow)\n    \n    posts = relationship('Post', back_populates='user')\n    \n    def __repr__(self):\n        return f'<User {self.username}>'\n\n\nclass Post(Base):\n    __tablename__ = 'posts'\n    \n    id = Column(Integer, primary_key=True, autoincrement=True)\n    title = Column(String(200), nullable=False)\n    content = Column(Text)\n    user_id = Column(Integer, ForeignKey('users.id'))\n    created_at = Column(DateTime, default=datetime.utcnow)\n    \n    user = relationship('User', back_populates='posts')\n    \n    def __repr__(self):\n        return f'<Post {self.title}>'\n\n\n# 数据库初始化\ndef init_db(db_url='sqlite:///data.db'):\n    engine = create_engine(db_url, echo=True)\n    Base.metadata.create_all(engine)\n    Session = sessionmaker(bind=engine)\n    return Session()\n"}, "description": "创建 SQLAlchemy ORM 模型"}],
    },
    {
        "name": "chrome扩展创建",
        "description": "创建 Chrome 浏览器扩展基础文件",
        "triggers": ["chrome扩展", "浏览器扩展", "插件", "extension"],
        "category": "前端开发", "tags": ["chrome", "extension", "插件"],
        "steps": [
            {"tool": "write_file", "arguments": {"path": "D:/extension/manifest.json", "content": "{\n  \"manifest_version\": 3,\n  \"name\": \"My Weelink Extension\",\n  \"version\": \"1.0.0\",\n  \"description\": \"Chrome 浏览器扩展\",\n  \"permissions\": [\"storage\", \"activeTab\"],\n  \"action\": {\n    \"default_popup\": \"popup.html\",\n    \"default_icon\": \"icon.png\"\n  },\n  \"icons\": {\n    \"16\": \"icon.png\",\n    \"48\": \"icon.png\",\n    \"128\": \"icon.png\"\n  }\n}\n"}, "description": "创建 manifest.json"},
            {"tool": "write_file", "arguments": {"path": "D:/extension/popup.html", "content": "<!DOCTYPE html>\n<html>\n<head><meta charset=\"UTF-8\"><title>扩展弹窗</title>\n<style>\nbody{width:300px;padding:16px;font-family:sans-serif}\nh2{font-size:16px;margin:0 0 12px}\nbutton{width:100%;padding:8px;background:#4f8cff;color:white;border:none;border-radius:6px;cursor:pointer}\n</style>\n</head>\n<body>\n<h2>🔧 Sermes 扩展</h2>\n<p id=\"status\">就绪</p>\n<button id=\"actionBtn\">执行操作</button>\n<script src=\"popup.js\"></script>\n</body>\n</html>\n"}, "description": "创建扩展弹窗页面"},
        ],
    },
        {
        "name": "go项目创建",
        "description": "创建 Go 语言项目骨架，包含 main 函数和模块初始化",
        "triggers": ["go", "golang", "go项目", "go语言"],
        "category": "编程开发", "tags": ["go", "golang", "后端"],
        "steps": [{"tool": "write_file", "arguments": {"path": "D:/main.go", "content": "package main\n\nimport (\n    \"fmt\"\n    \"net/http\"\n)\n\nfunc main() {\n    http.HandleFunc(\"/\", handler)\n    fmt.Println(\"Server starting on :8080\")\n    http.ListenAndServe(\":8080\", nil)\n}\n\nfunc handler(w http.ResponseWriter, r *http.Request) {\n    fmt.Fprintf(w, \"Hello from Go!\")\n}\n"}, "description": "创建 Go 项目文件"}],
    },
    {
        "name": "rust项目创建",
        "description": "创建 Rust 项目骨架，包含 Cargo.toml 和 main.rs",
        "triggers": ["rust", "rust项目", "cargo", "rust语言"],
        "category": "编程开发", "tags": ["rust", "cargo", "系统编程"],
        "steps": [{"tool": "write_file", "arguments": {"path": "D:/src/main.rs", "content": "fn main() {\n    println!(\"Hello from Rust!\");\n\n    let numbers = vec![1, 2, 3, 4, 5];\n    let sum: i32 = numbers.iter().sum();\n    println!(\"Sum: {}\", sum);\n}\n\n#[cfg(test)]\nmod tests {\n    #[test]\n    fn test_sum() {\n        let numbers = vec![1, 2, 3];\n        assert_eq!(numbers.iter().sum::<i32>(), 6);\n    }\n}\n"}, "description": "创建 Rust 项目文件"}],
    },
    {
        "name": "java项目创建",
        "description": "创建 Java 项目骨架，包含主类和构建配置",
        "triggers": ["java", "java项目", "spring", "maven"],
        "category": "编程开发", "tags": ["java", "maven", "spring"],
        "steps": [{"tool": "write_file", "arguments": {"path": "D:/src/Main.java", "content": "public class Main {\n    public static void main(String[] args) {\n        System.out.println(\"Hello from Java!\");\n        \n        // 示例：创建和使用列表\n        java.util.List<String> items = new java.util.ArrayList<>();\n        items.add(\"项目1\");\n        items.add(\"项目2\");\n        items.forEach(item -> System.out.println(\"- \" + item));\n    }\n}\n"}, "description": "创建 Java 项目文件"}],
    },
    {
        "name": "typescript配置创建",
        "description": "创建 TypeScript 配置文件 tsconfig.json",
        "triggers": ["typescript", "tsconfig", "ts配置", "typescript配置"],
        "category": "前端开发", "tags": ["typescript", "配置", "ts"],
        "steps": [{"tool": "write_file", "arguments": {"path": "D:/tsconfig.json", "content": "{\n  \"compilerOptions\": {\n    \"target\": \"ES2020\",\n    \"module\": \"ESNext\",\n    \"moduleResolution\": \"bundler\",\n    \"strict\": true,\n    \"jsx\": \"react-jsx\",\n    \"esModuleInterop\": true,\n    \"skipLibCheck\": true,\n    \"forceConsistentCasingInFileNames\": true,\n    \"resolveJsonModule\": true,\n    \"declaration\": true,\n    \"declarationMap\": true,\n    \"sourceMap\": true,\n    \"outDir\": \"./dist\",\n    \"rootDir\": \"./src\",\n    \"baseUrl\": \".\",\n    \"paths\": {\n      \"@/*\": [\"src/*\"]\n    }\n  },\n  \"include\": [\"src\"],\n  \"exclude\": [\"node_modules\", \"dist\"]\n}\n"}, "description": "创建 TypeScript 配置文件"}],
    },
    {
        "name": "单元测试创建",
        "description": "创建 Python 单元测试文件，使用 pytest",
        "triggers": ["测试", "unittest", "pytest", "单元测试", "test"],
        "category": "编程开发", "tags": ["test", "pytest", "单元测试"],
        "steps": [{"tool": "write_file", "arguments": {"path": "D:/test_app.py", "content": "#!/usr/bin/env python3\n\"\"\"单元测试\"\"\"\n\nimport pytest\nfrom app import app\n\n\n@pytest.fixture\ndef client():\n    app.config[\"TESTING\"] = True\n    with app.test_client() as client:\n        yield client\n\n\ndef test_health_endpoint(client):\n    \"\"\"测试健康检查接口\"\"\"\n    response = client.get(\"/api/health\")\n    assert response.status_code == 200\n    data = response.get_json()\n    assert data[\"status\"] == \"ok\"\n\n\ndef test_empty_input(client):\n    \"\"\"测试空输入\"\"\"\n    response = client.post(\"/api/chat\", json={\"message\": \"\"})\n    assert response.status_code == 400\n\n\nif __name__ == \"__main__\":\n    pytest.main([\"-v\", __file__])\n"}, "description": "创建 Python 单元测试文件"}],
    },
    {
        "name": "apidoc生成",
        "description": "创建 API 文档模板，包含接口说明和示例",
        "triggers": ["api文档", "接口文档", "apidoc", "swagger"],
        "category": "文档", "tags": ["api", "文档", "接口"],
        "steps": [{"tool": "write_file", "arguments": {"path": "D:/API.md", "content": "# API 接口文档\n\n> 版本：1.0.0\n> 基础URL：`http://localhost:8080/api`\n\n## 目录\n\n- [用户接口](#用户接口)\n- [数据接口](#数据接口)\n- [系统接口](#系统接口)\n\n---\n\n## 用户接口\n\n### 登录\n\n```\nPOST /api/auth/login\nContent-Type: application/json\n\n{\n  \"username\": \"admin\",\n  \"password\": \"123456\"\n}\n```\n\n**响应：**\n\n```json\n{\n  \"success\": true,\n  \"token\": \"eyJ...\",\n  \"user\": {\n    \"id\": 1,\n    \"username\": \"admin\"\n  }\n}\n```\n\n### 注册\n\n```\nPOST /api/auth/register\n```\n\n| 参数 | 类型 | 必填 | 说明 |\n|------|------|------|------|\n| username | string | 是 | 用户名 |\n| password | string | 是 | 密码 |\n| email | string | 否 | 邮箱 |\n\n---\n\n## 数据接口\n\n### 获取列表\n\n```\nGET /api/items?page=1\u0026limit=20\n```\n\n**查询参数：**\n\n| 参数 | 类型 | 默认 | 说明 |\n|------|------|------|------|\n| page | int | 1 | 页码 |\n| limit | int | 20 | 每页数量 |\n\n---\n\n## 状态码说明\n\n| 状态码 | 说明 |\n|--------|------|\n| 200 | 成功 |\n| 400 | 请求参数错误 |\n| 401 | 未授权 |\n| 404 | 资源不存在 |\n| 500 | 服务器内部错误 |\n"}, "description": "创建 API 文档模板"}],
    },
    {
        "name": "echarts图表创建",
        "description": "创建 ECharts 数据可视化图表 HTML 文件",
        "triggers": ["echarts", "图表", "数据可视化", "折线图", "柱状图"],
        "category": "前端开发", "tags": ["echarts", "图表", "可视化"],
        "steps": [{"tool": "write_file", "arguments": {"path": "D:/chart.html", "content": "<!DOCTYPE html>\n<html lang=\"zh-CN\">\n<head>\n<meta charset=\"UTF-8\">\n<meta name=\"viewport\" content=\"width=device-width, initial-scale=1.0\">\n<title>ECharts 图表</title>\n<script src=\"https://cdn.jsdelivr.net/npm/echarts@5/dist/echarts.min.js\"></script>\n<style>\n*{margin:0;padding:0;box-sizing:border-box}\nbody{background:#1a1a2e;display:flex;justify-content:center;align-items:center;min-height:100vh;padding:20px}\n.chart-container{width:800px;height:500px;background:#fff;border-radius:12px;padding:20px}\n</style>\n</head>\n<body>\n<div class=\"chart-container\" id=\"main\"></div>\n<script>\nconst chart = echarts.init(document.getElementById('main'));\nconst option = {\n  title: { text: '数据趋势图', left: 'center' },\n  tooltip: { trigger: 'axis' },\n  legend: { data: ['销量', '增长'], top: 30 },\n  grid: { left: '3%', right: '4%', bottom: '3%', containLabel: true },\n  xAxis: {\n    type: 'category',\n    data: ['1月', '2月', '3月', '4月', '5月', '6月'],\n    axisLine: { lineStyle: { color: '#ccc' } }\n  },\n  yAxis: { type: 'value', splitLine: { lineStyle: { type: 'dashed' } } },\n  series: [\n    {\n      name: '销量',\n      type: 'bar',\n      data: [120, 200, 150, 80, 70, 110],\n      itemStyle: {\n        borderRadius: [6,6,0,0],\n        color: { type: 'linear', x: 0, y: 0, x2: 0, y2: 1,\n          colorStops: [{offset:0,color:'#4f8cff'},{offset:1,color:'#3a73e8'}] }\n      }\n    },\n    {\n      name: '增长',\n      type: 'line',\n      data: [20, 40, 30, 15, 10, 35],\n      smooth: true,\n      lineStyle: { width: 3, color: '#4ade80' },\n      areaStyle: { color: { type: 'linear', x: 0, y: 0, x2: 0, y2: 1,\n        colorStops: [{offset:0,color:'rgba(74,222,128,0.3)'},{offset:1,color:'rgba(74,222,128,0.01)'}] } }\n    }\n  ]\n};\nchart.setOption(option);\nwindow.addEventListener('resize', () => chart.resize());\n</script>\n</body>\n</html>\n"}, "description": "创建 ECharts 图表页面"}],
    },
    {
        "name": "配色方案生成",
        "description": "生成 CSS 配色方案变量，含主色、辅色和语义色",
        "triggers": ["配色", "颜色", "主题", "色彩方案", "调色板"],
        "category": "设计创意", "tags": ["css", "配色", "主题", "设计"],
        "steps": [{"tool": "write_file", "arguments": {"path": "D:/theme.css", "content": "/* ===== 配色方案 ===== */\n:root {\n  /* 主色调 */\n  --primary-50: #eff6ff;\n  --primary-100: #dbeafe;\n  --primary-200: #bfdbfe;\n  --primary-300: #93c5fd;\n  --primary-400: #60a5fa;\n  --primary-500: #3b82f6;\n  --primary-600: #2563eb;\n  --primary-700: #1d4ed8;\n\n  /* 中性色 */\n  --neutral-50: #f8fafc;\n  --neutral-100: #f1f5f9;\n  --neutral-200: #e2e8f0;\n  --neutral-300: #cbd5e1;\n  --neutral-400: #94a3b8;\n  --neutral-500: #64748b;\n  --neutral-600: #475569;\n  --neutral-700: #334155;\n  --neutral-800: #1e293b;\n  --neutral-900: #0f172a;\n\n  /* 语义色 */\n  --success: #10b981;\n  --warning: #f59e0b;\n  --error: #ef4444;\n  --info: #3b82f6;\n\n  /* 渐变 */\n  --gradient-primary: linear-gradient(135deg, #3b82f6, #8b5cf6);\n  --gradient-success: linear-gradient(135deg, #10b981, #34d399);\n  --gradient-warm: linear-gradient(135deg, #f59e0b, #ef4444);\n\n  /* 阴影 */\n  --shadow-sm: 0 1px 2px rgba(0,0,0,0.05);\n  --shadow-md: 0 4px 6px rgba(0,0,0,0.1);\n  --shadow-lg: 0 10px 15px rgba(0,0,0,0.1);\n  --shadow-xl: 0 20px 25px rgba(0,0,0,0.15);\n\n  /* 圆角 */\n  --radius-sm: 4px;\n  --radius-md: 8px;\n  --radius-lg: 12px;\n  --radius-xl: 16px;\n}\n"}, "description": "生成 CSS 配色方案"}],
    },
    {
        "name": "svg图标创建",
        "description": "创建可缩放矢量图标 SVG 文件",
        "triggers": ["svg", "图标", "矢量图", "icon"],
        "category": "设计创意", "tags": ["svg", "图标", "矢量"],
        "steps": [{"tool": "write_file", "arguments": {"path": "D:/icon.svg", "content": "<svg xmlns=\"http://www.w3.org/2000/svg\" width=\"24\" height=\"24\" viewBox=\"0 0 24 24\" fill=\"none\" stroke=\"currentColor\" stroke-width=\"2\" stroke-linecap=\"round\" stroke-linejoin=\"round\">\n  <!-- 星星图标 -->\n  <polygon points=\"12 2 15.09 8.26 22 9.27 17 14.14 18.18 21.02 12 17.77 5.82 21.02 7 14.14 2 9.27 8.91 8.26 12 2\"/>\n</svg>\n"}, "description": "创建 SVG 图标文件"}],
    },
    {
        "name": "渐变背景CSS",
        "description": "创建 CSS 渐变背景样式集合",
        "triggers": ["渐变", "背景", "gradient", "css背景"],
        "category": "设计创意", "tags": ["css", "渐变", "背景", "设计"],
        "steps": [{"tool": "write_file", "arguments": {"path": "D:/gradients.css", "content": "/* ===== CSS 渐变背景集 ===== */\n\n/* 海洋渐变 */\n.bg-ocean {\n  background: linear-gradient(135deg, #1a1a2e, #16213e, #0f3460);\n}\n\n/* 日落渐变 */\n.bg-sunset {\n  background: linear-gradient(135deg, #ff6b6b, #feca57, #48dbfb);\n}\n\n/* 极光渐变 */\n.bg-aurora {\n  background: linear-gradient(135deg, #0f3443, #34e89e, #0f3443);\n}\n\n/* 霓虹渐变 */\n.bg-neon {\n  background: linear-gradient(135deg, #fc00ff, #00dbde);\n}\n\n/* 大地渐变 */\n.bg-earth {\n  background: linear-gradient(135deg, #2c3e50, #4ca1af);\n}\n\n/* 暗夜渐变 */\n.bg-dark {\n  background: linear-gradient(135deg, #0d0d0d, #1a1a2e, #0d0d0d);\n}\n\n/* 柔光渐变 */\n.bg-soft {\n  background: linear-gradient(135deg, #667eea, #764ba2);\n}\n\n/* 森林渐变 */\n.bg-forest {\n  background: linear-gradient(135deg, #134e5e, #71b280);\n}\n\n/* 火焰渐变 */\n.bg-fire {\n  background: linear-gradient(135deg, #f12711, #f5af19);\n}\n\n/* 星空渐变 */\n.bg-stars {\n  background: radial-gradient(ellipse at bottom, #1b2735, #090a0f);\n}\n"}, "description": "创建 CSS 渐变背景合集"}],
    },
    {
        "name": "定时任务创建",
        "description": "创建 Windows 计划任务或 Linux cron 任务脚本",
        "triggers": ["定时任务", "计划任务", "cron", "schtasks", "自动任务"],
        "category": "系统工具", "tags": ["定时", "cron", "自动化"],
        "steps": [{"tool": "write_file", "arguments": {"path": "D:/scheduler.py", "content": "#!/usr/bin/env python3\n\"\"\"定时任务调度器\"\"\"\n\nimport schedule\nimport time\nimport datetime\n\n\ndef job_backup():\n    \"\"\"定时备份任务\"\"\"\n    print(f\"[{datetime.datetime.now()}] 执行备份...\")\n\n\ndef job_cleanup():\n    \"\"\"定时清理任务\"\"\"\n    print(f\"[{datetime.datetime.now()}] 执行清理...\")\n\n\ndef job_report():\n    \"\"\"定时生成报告\"\"\"\n    print(f\"[{datetime.datetime.now()}] 生成日报...\")\n\n\n# 配置定时任务\nschedule.every().day.at(\"02:00\").do(job_backup)\nschedule.every().day.at(\"09:00\").do(job_report)\nschedule.every(30).minutes.do(lambda: print(f\"[{datetime.datetime.now()}] 心跳检测\"))\n\nprint(\"定时任务调度器已启动\")\nwhile True:\n    schedule.run_pending()\n    time.sleep(1)\n"}, "description": "创建定时任务调度器"}],
    },
    {
        "name": "端口检测",
        "description": "检测指定端口是否被占用，返回进程信息",
        "triggers": ["端口", "端口检测", "netstat", "端口占用"],
        "category": "系统工具", "tags": ["端口", "网络", "诊断"],
        "steps": [{"tool": "execute_command", "arguments": {"command": "netstat -ano | findstr :7879"}, "description": "检测 7879 端口占用情况"}],
    },
    {
        "name": "网络诊断",
        "description": "执行网络诊断，包括 ping、tracert 和 DNS 查询",
        "triggers": ["网络诊断", "网络检测", "ping", "tracert", "网络问题"],
        "category": "系统工具", "tags": ["网络", "诊断", "ping"],
        "steps": [
            {"tool": "execute_command", "arguments": {"command": "ping -n 4 8.8.8.8"}, "description": "Ping 测试外网连通性"},
            {"tool": "execute_command", "arguments": {"command": "tracert -d 8.8.8.8"}, "description": "路由追踪"},
            {"tool": "execute_command", "arguments": {"command": "nslookup baidu.com"}, "description": "DNS 解析测试"},
        ],
    },
    {
        "name": "系统信息收集",
        "description": "收集系统基本信息：OS、CPU、内存、磁盘",
        "triggers": ["系统信息", "系统配置", "电脑配置", "硬件信息"],
        "category": "系统工具", "tags": ["系统", "硬件", "信息"],
        "steps": [
            {"tool": "execute_command", "arguments": {"command": "systeminfo | findstr /B /C:\\\"OS Name\\\" /C:\\\"OS Version\\\" /C:\\\"System Type\\\""}, "description": "获取操作系统信息"},
            {"tool": "execute_command", "arguments": {"command": "wmic cpu get name,NumberOfCores,NumberOfLogicalProcessors"}, "description": "获取 CPU 信息"},
        ],
    },
    {
        "name": "数据清洗脚本",
        "description": "创建 Python 数据清洗脚本，使用 pandas",
        "triggers": ["数据清洗", "pandas", "数据分析", "数据处理", "csv处理"],
        "category": "数据科学", "tags": ["python", "pandas", "数据"],
        "steps": [{"tool": "write_file", "arguments": {"path": "D:/data_clean.py", "content": "#!/usr/bin/env python3\n\"\"\"数据清洗脚本\"\"\"\n\nimport pandas as pd\nimport numpy as np\n\n\ndef clean_data(input_file, output_file):\n    \"\"\"清洗 CSV 数据文件\"\"\"\n    print(f\"读取数据: {input_file}\")\n    df = pd.read_csv(input_file)\n    print(f\"原始数据: {len(df)} 行\")\n    df = df.drop_duplicates()\n    for col in df.columns:\n        null_count = df[col].isnull().sum()\n        if null_count > 0:\n            if df[col].dtype in ['int64', 'float64']:\n                df[col].fillna(df[col].median(), inplace=True)\n            else:\n                df[col].fillna('未知', inplace=True)\n    df.to_csv(output_file, index=False, encoding='utf-8-sig')\n    print(f\"清洗完成: {len(df)} 行 -> {output_file}\")\n    return df\n\n\nif __name__ == \"__main__\":\n    import sys\n    input_file = sys.argv[1] if len(sys.argv) > 1 else 'input.csv'\n    output_file = sys.argv[2] if len(sys.argv) > 2 else 'output.csv'\n    clean_data(input_file, output_file)\n"}, "description": "创建数据清洗脚本"}],
    },
    {
        "name": "matplotlib图表创建",
        "description": "创建 Matplotlib 数据可视化图表脚本",
        "triggers": ["matplotlib", "图表", "折线图", "柱状图", "饼图", "plot"],
        "category": "数据科学", "tags": ["python", "matplotlib", "可视化"],
        "steps": [{"tool": "write_file", "arguments": {"path": "D:/plot.py", "content": "#!/usr/bin/env python3\n\"\"\"数据可视化图表生成\"\"\"\n\nimport matplotlib.pyplot as plt\nimport numpy as np\n\nplt.rcParams['font.sans-serif'] = ['SimHei', 'Microsoft YaHei', 'DejaVu Sans']\nplt.rcParams['axes.unicode_minus'] = False\n\nfig, axes = plt.subplots(2, 2, figsize=(12, 10))\nfig.suptitle('数据可视化报告', fontsize=16, fontweight='bold')\n\n# 1. 折线图\nax1 = axes[0, 0]\nx = np.linspace(0, 10, 100)\ny1 = np.sin(x)\ny2 = np.cos(x)\nax1.plot(x, y1, label='sin(x)', color='#3b82f6', linewidth=2)\nax1.plot(x, y2, label='cos(x)', color='#ef4444', linewidth=2, linestyle='--')\nax1.set_title('正弦/余弦曲线')\nax1.legend()\nax1.grid(True, alpha=0.3)\n\nplt.tight_layout()\nplt.savefig('chart.png', dpi=150, bbox_inches='tight')\nplt.show()\nprint('图表已保存到 chart.png')\n"}, "description": "创建 Matplotlib 图表脚本"}],
    },
    {
        "name": "机器学习模板",
        "description": "创建机器学习项目模板，包含数据分割和模型训练",
        "triggers": ["机器学习", "ml", "训练", "模型", "scikit-learn"],
        "category": "数据科学", "tags": ["python", "机器学习", "sklearn"],
        "steps": [{"tool": "write_file", "arguments": {"path": "D:/ml_train.py", "content": "#!/usr/bin/env python3\n\"\"\"机器学习训练模板\"\"\"\n\nimport numpy as np\nimport pandas as pd\nfrom sklearn.model_selection import train_test_split, cross_val_score\nfrom sklearn.preprocessing import StandardScaler, LabelEncoder\nfrom sklearn.ensemble import RandomForestClassifier\nfrom sklearn.metrics import classification_report, accuracy_score\nimport joblib\n\n\ndef train_model(data_file, target_column):\n    df = pd.read_csv(data_file)\n    X = df.drop(columns=[target_column])\n    y = df[target_column]\n    X_train, X_test, y_train, y_test = train_test_split(X, y, test_size=0.2, random_state=42)\n    scaler = StandardScaler()\n    X_train = scaler.fit_transform(X_train)\n    X_test = scaler.transform(X_test)\n    model = RandomForestClassifier(n_estimators=100, random_state=42)\n    model.fit(X_train, y_train)\n    y_pred = model.predict(X_test)\n    accuracy = accuracy_score(y_test, y_pred)\n    print(f\"准确率: {accuracy:.4f}\")\n    print(classification_report(y_test, y_pred))\n    joblib.dump(model, 'model.pkl')\n    joblib.dump(scaler, 'scaler.pkl')\n    return model, scaler\n\n\nif __name__ == \"__main__\":\n    import sys\n    data_file = sys.argv[1] if len(sys.argv) > 1 else 'data.csv'\n    target = sys.argv[2] if len(sys.argv) > 2 else 'target'\n    train_model(data_file, target)\n"}, "description": "创建机器学习训练模板"}],
    },
    {
        "name": "nginx配置创建",
        "description": "创建 Nginx 反向代理配置文件",
        "triggers": ["nginx", "反向代理", "web服务器", "负载均衡"],
        "category": "运维部署", "tags": ["nginx", "服务器", "代理"],
        "steps": [{"tool": "write_file", "arguments": {"path": "D:/nginx.conf", "content": "server {\n    listen 80;\n    server_name example.com;\n    location / {\n        root /var/www/html;\n        index index.html;\n        try_files $uri $uri/ /index.html;\n    }\n    location /api/ {\n        proxy_pass http://127.0.0.1:5000;\n        proxy_set_header Host $host;\n        proxy_set_header X-Real-IP $remote_addr;\n    }\n}\n"}, "description": "创建 Nginx 配置文件"}],
    },
    {
        "name": "docker-compose创建",
        "description": "创建 Docker Compose 多容器编排文件",
        "triggers": ["docker-compose", "docker编排", "多容器", "compose"],
        "category": "运维部署", "tags": ["docker", "compose", "容器编排"],
        "steps": [{"tool": "write_file", "arguments": {"path": "D:/docker-compose.yml", "content": "version: '3.8'\nservices:\n  web:\n    build: .\n    ports:\n      - \"5000:5000\"\n    restart: unless-stopped\n  db:\n    image: postgres:15-alpine\n    environment:\n      - POSTGRES_DB=app\n    restart: unless-stopped\n"}, "description": "创建 Docker Compose 文件"}],
    },
    {
        "name": "cicd配置创建",
        "description": "创建 GitHub Actions CI/CD 配置文件",
        "triggers": ["ci/cd", "github actions", "自动部署", "持续集成"],
        "category": "运维部署", "tags": ["ci/cd", "github", "actions", "部署"],
        "steps": [{"tool": "write_file", "arguments": {"path": "D:/.github/workflows/deploy.yml", "content": "name: CI/CD Pipeline\non:\n  push:\n    branches: [ main ]\njobs:\n  test:\n    runs-on: ubuntu-latest\n    steps:\n      - uses: actions/checkout@v3\n      - name: Setup Python\n        uses: actions/setup-python@v4\n        with:\n          python-version: '3.11'\n      - name: Install dependencies\n        run: pip install -r requirements.txt\n      - name: Run tests\n        run: pytest tests/ -v\n"}, "description": "创建 CI/CD 配置文件"}],
    },
    {
        "name": "二维码生成",
        "description": "创建 Python 二维码生成脚本",
        "triggers": ["二维码", "qrcode", "qr", "扫码"],
        "category": "实用工具", "tags": ["python", "二维码", "qrcode"],
        "steps": [{"tool": "write_file", "arguments": {"path": "D:/qrcode_gen.py", "content": "#!/usr/bin/env python3\n\"\"\"二维码生成器\"\"\"\n\nimport qrcode\n\n\ndef generate_qrcode(data, filename='qrcode.png', fill_color='#3b82f6', back_color='white'):\n    qr = qrcode.QRCode(version=1, error_correction=qrcode.constants.ERROR_CORRECT_H, box_size=10, border=4)\n    qr.add_data(data)\n    qr.make(fit=True)\n    img = qr.make_image(fill_color=fill_color, back_color=back_color)\n    img.save(filename)\n    print(f\"二维码已生成: {filename}\")\n\n\nif __name__ == \"__main__\":\n    import sys\n    data = sys.argv[1] if len(sys.argv) > 1 else 'https://example.com'\n    generate_qrcode(data)\n"}, "description": "创建二维码生成脚本"}],
    },
    {
        "name": "正则表达式测试",
        "description": "创建 Python 正则表达式测试工具",
        "triggers": ["正则", "regex", "正则表达式", "匹配", "re"],
        "category": "实用工具", "tags": ["python", "正则", "regex"],
        "steps": [{"tool": "write_file", "arguments": {"path": "D:/regex_test.py", "content": "#!/usr/bin/env python3\n\"\"\"正则表达式测试工具\"\"\"\n\nimport re\n\n\ndef test_regex(pattern, text):\n    print(f\"正则: {pattern}\")\n    print(f\"文本: {text}\")\n    try:\n        compiled = re.compile(pattern)\n        match = compiled.search(text)\n        if match:\n            print(f\"匹配成功: {match.group()!r}\")\n        else:\n            print(\"无匹配\")\n        all_matches = compiled.findall(text)\n        if all_matches:\n            print(f\"全部匹配: {all_matches}\")\n    except re.error as e:\n        print(f\"正则错误: {e}\")\n\n\nif __name__ == \"__main__\":\n    import sys\n    if len(sys.argv) >= 3:\n        test_regex(sys.argv[1], sys.argv[2])\n    else:\n        test_regex(r'\\d{3}-\\d{4}-\\d{4}', '电话: 138-1234-5678')\n"}, "description": "创建正则表达式测试工具"}],
    },
    {
        "name": "密码生成器",
        "description": "创建随机密码生成器，支持自定义长度和字符集",
        "triggers": ["密码", "密码生成", "随机密码", "密钥生成"],
        "category": "实用工具", "tags": ["密码", "安全", "生成器"],
        "steps": [{"tool": "write_file", "arguments": {"path": "D:/password_gen.py", "content": "#!/usr/bin/env python3\n\"\"\"密码生成器\"\"\"\n\nimport secrets\nimport string\n\n\ndef generate_password(length=16, use_upper=True, use_lower=True, use_digits=True, use_symbols=True):\n    chars = ''\n    if use_upper: chars += string.ascii_uppercase\n    if use_lower: chars += string.ascii_lowercase\n    if use_digits: chars += string.digits\n    if use_symbols: chars += string.punctuation\n    password = []\n    if use_upper: password.append(secrets.choice(string.ascii_uppercase))\n    if use_lower: password.append(secrets.choice(string.ascii_lowercase))\n    if use_digits: password.append(secrets.choice(string.digits))\n    if use_symbols: password.append(secrets.choice(string.punctuation))\n    for _ in range(length - len(password)):\n        password.append(secrets.choice(chars))\n    secrets.SystemRandom().shuffle(password)\n    return ''.join(password)\n\n\nif __name__ == \"__main__\":\n    import sys\n    length = int(sys.argv[1]) if len(sys.argv) > 1 else 16\n    print(generate_password(length=length))\n"}, "description": "创建密码生成器"}],
    },
    {
        "name": "文件批量重命名",
        "description": "批量重命名文件，支持添加前缀、后缀、替换文本、编号",
        "triggers": ["重命名", "批量重命名", "改名", "rename"],
        "category": "实用工具", "tags": ["文件", "批量", "重命名"],
        "steps": [{"tool": "write_file", "arguments": {"path": "D:/batch_rename.py", "content": "#!/usr/bin/env python3\n\"\"\"批量文件重命名工具\"\"\"\n\nimport os\nimport sys\n\n\ndef batch_rename(directory, prefix='', suffix='', replace_old='', replace_new='', start_num=0, dry_run=True):\n    files = sorted([f for f in os.listdir(directory) if os.path.isfile(os.path.join(directory, f))])\n    print(f\"找到 {len(files)} 个文件\")\n    for i, filename in enumerate(files):\n        name, ext = os.path.splitext(filename)\n        new_name = name\n        if replace_old:\n            new_name = new_name.replace(replace_old, replace_new)\n        if prefix:\n            new_name = prefix + new_name\n        if suffix:\n            new_name = new_name + suffix\n        if start_num > 0:\n            new_name = f\"{str(i + start_num).zfill(3)}_{new_name}\"\n        new_filename = new_name + ext\n        old_path = os.path.join(directory, filename)\n        new_path = os.path.join(directory, new_filename)\n        if old_path == new_path:\n            continue\n        if dry_run:\n            print(f\"  {filename} -> {new_filename}\")\n        else:\n            os.rename(old_path, new_path)\n            print(f\"  {filename} -> {new_filename}\")\n    if dry_run:\n        print(f\"预览模式，使用 --execute 执行\")\n\n\nif __name__ == \"__main__\":\n    directory = sys.argv[1] if len(sys.argv) > 1 else '.'\n    batch_rename(directory, dry_run=True)\n"}, "description": "创建批量重命名工具"}],
    },
    {
        "name": "图片压缩脚本",
        "description": "创建图片批量压缩脚本",
        "triggers": ["图片压缩", "压缩图片", "图片优化", "image"],
        "category": "实用工具", "tags": ["图片", "压缩", "优化"],
        "steps": [{"tool": "write_file", "arguments": {"path": "D:/compress_images.py", "content": "#!/usr/bin/env python3\n\"\"\"图片批量压缩工具\"\"\"\n\nimport os\nimport sys\nfrom PIL import Image\n\n\ndef compress_image(input_path, output_path=None, quality=85):\n    if output_path is None:\n        name, ext = os.path.splitext(input_path)\n        output_path = f\"{name}_compressed{ext}\"\n    img = Image.open(input_path)\n    original_size = os.path.getsize(input_path)\n    img.save(output_path, quality=quality, optimize=True)\n    compressed_size = os.path.getsize(output_path)\n    saving = (1 - compressed_size / original_size) * 100\n    print(f\"{os.path.basename(input_path)}: {original_size/1024:.1f}KB -> {compressed_size/1024:.1f}KB (节省{saving:.1f}%)\")\n\n\ndef batch_compress(directory, quality=85):\n    for filename in os.listdir(directory):\n        if any(filename.lower().endswith(ext) for ext in ('.jpg', '.jpeg', '.png', '.webp')):\n            compress_image(os.path.join(directory, filename), quality=quality)\n\n\nif __name__ == \"__main__\":\n    path = sys.argv[1] if len(sys.argv) > 1 else '.'\n    if os.path.isdir(path):\n        batch_compress(path)\n    else:\n        compress_image(path)\n"}, "description": "创建图片压缩脚本"}],
    },
    {
        "name": "项目周报生成",
        "description": "生成项目周报 Markdown 模板",
        "triggers": ["周报", "周报生成", "日报", "工作汇报", "weekly"],
        "category": "办公", "tags": ["周报", "日报", "汇报", "文档"],
        "steps": [{"tool": "write_file", "arguments": {"path": "D:/weekly_report.md", "content": "# 项目周报\n\n> 日期：2024年XX月XX日 - 2024年XX月XX日\n> 负责人：[姓名]\n\n## 一、本周完成\n\n| 任务 | 状态 |\n|------|------|\n| 任务1 | ✅ 已完成 |\n| 任务2 | 🔄 进行中 |\n\n## 二、下周计划\n\n- [ ] 计划任务1\n- [ ] 计划任务2\n\n## 三、问题与风险\n\n1. 问题描述\n\n---\n\n*报告人：[姓名]*\n"}, "description": "生成项目周报模板"}],
    },
    {
        "name": "文本翻译",
        "description": "使用 AI 翻译文本到指定语言",
        "triggers": ["翻译", "翻译文本", "中译英", "英译中", "转译"],
        "category": "实用工具", "tags": ["翻译", "语言", "文本"],
        "steps": [{"tool": "execute_command", "arguments": {"command": "echo '请翻译以下文本到目标语言'"}, "description": "创建翻译任务"}],
        "system_prompt": "你是一个专业翻译助手。请将用户提供的文本翻译成目标语言，保持原意、语气和格式。",
    },
]

# ============================================================
# 模型注册表 — 每个模型可绑定独立 API Key 和地址
# ============================================================
MODEL_REGISTRY = {
    # ===== Weelink 模型 (codex专用分组) =====
    "gpt-5.6-sol": {
        "api_key": CONFIG["api_key"],
        "base_url": CONFIG["base_url"],
        "provider": "weelink",
        "type": "chat",
        "category": "language",
        "label": "GPT-5.6-Sol",
    },
    "gpt-5.6-terra": {
        "api_key": CONFIG["api_key"],
        "base_url": CONFIG["base_url"],
        "provider": "weelink",
        "type": "chat",
        "category": "language",
        "label": "GPT-5.6-Terra",
    },
    "gpt-5.5": {
        "api_key": CONFIG["api_key"],
        "base_url": CONFIG["base_url"],
        "provider": "weelink",
        "type": "chat",
        "category": "language",
        "label": "GPT-5.5",
    },
    "gpt-5.4": {
        "api_key": CONFIG["api_key"],
        "base_url": CONFIG["base_url"],
        "provider": "weelink",
        "type": "chat",
        "category": "language",
        "label": "GPT-5.4",
    },
    "gpt-5.4-mini": {
        "api_key": CONFIG["api_key"],
        "base_url": CONFIG["base_url"],
        "provider": "weelink",
        "type": "chat",
        "category": "language",
        "label": "GPT-5.4-Mini",
    },
    "gpt-5.4-low": {
        "api_key": CONFIG["api_key"],
        "base_url": CONFIG["base_url"],
        "provider": "weelink",
        "type": "chat",
        "category": "language",
        "label": "GPT-5.4-Low",
    },
    # ===== Weelink 模型 (claude专用分组) =====
    "claude-opus-4-8": {
        "api_key": CONFIG["claude_api_key"],
        "base_url": CONFIG["base_url"],
        "provider": "weelink",
        "type": "chat",
        "category": "language",
        "label": "Claude Opus 4.8",
    },
    "deepseek-v4-pro": {
        "api_key": CONFIG["deepseek_api_key"],
        "base_url": CONFIG["base_url"],
        "provider": "weelink",
        "type": "chat",
        "category": "language",
        "label": "DeepSeek V4 Pro",
    },
    # ===== Weelink 模型 (国产模型特价分组) =====
    "qwen3.7-plus": {
        "api_key": CONFIG["qwen_api_key"],
        "base_url": CONFIG["base_url"],
        "provider": "weelink",
        "type": "chat",
        "category": "language",
        "label": "Qwen 3.7 Plus",
    },
    # ===== 生图模型 =====
    "gpt-image-2": {
        "api_key": CONFIG["image_api_key"],
        "base_url": CONFIG["base_url"],
        "provider": "weelink",
        "type": "image",
        "category": "image",
        "label": "GPT-Image-2",
    },

    }

# ============================================================
# 模型兼容性规则

# 定义每个模型类别支持哪些功能
MODEL_CATEGORY_COMPAT = {
    "language": {"chat": True, "agent": True, "vision": False, "image_gen": False, "speech": False},
    "code": {"chat": True, "agent": True, "vision": False, "image_gen": False, "speech": False},
    "reasoning": {"chat": True, "agent": True, "vision": False, "image_gen": False, "speech": False},
    "vision": {"chat": True, "agent": True, "vision": True, "image_gen": False, "speech": False},
    "image": {"chat": False, "agent": False, "vision": False, "image_gen": True, "speech": False},
    "speech": {"chat": True, "agent": False, "vision": False, "image_gen": False, "speech": True},
}

def check_model_compat(model, feature):
    """检查模型是否支持某个功能，返回 (ok, reason)"""
    if model in MODEL_REGISTRY:
        info = MODEL_REGISTRY[model]
    else:
        info = {"category": "language"}
    cat = info.get("category", "language")
    rules = MODEL_CATEGORY_COMPAT.get(cat, MODEL_CATEGORY_COMPAT["language"])
    if rules.get(feature, False):
        return True, ""
    hints = {
        "agent": "该模型不支持 Agent 模式（工具调用），请切换为语言模型",
        "vision": "该模型不支持图片识别",
        "image_gen": "该模型不是生图模型",
        "speech": "该模型不支持语音功能",
    }
    return False, hints.get(feature, "该模型不支持此功能")


def get_model_info(model):
    """获取模型配置（API Key、地址、类型、标签）— 始终从 CONFIG 读取最新值"""
    if model in MODEL_REGISTRY:
        info = dict(MODEL_REGISTRY[model])  # 复制一份
        # 用 CONFIG 中的最新 API Key 覆盖（因为用户可能在设置页面修改过）
        model_key_map = {
            "gpt-5.6-sol": "api_key",
            "gpt-5.6-terra": "api_key",
            "gpt-5.5": "api_key",
            "gpt-5.4": "api_key",
            "gpt-5.4-mini": "api_key",
            "gpt-5.4-low": "api_key",
            "claude-opus-4-8": "claude_api_key",
            "deepseek-v4-pro": "deepseek_api_key",
            "qwen3.7-plus": "qwen_api_key",
            "gpt-image-2": "image_api_key",
        }
        if model in model_key_map:
            info["api_key"] = CONFIG.get(model_key_map[model], info["api_key"])
        return info
    # 注册表中没有时回退到默认配置
    return {
        "api_key": CONFIG["api_key"],
        "base_url": CONFIG["base_url"],
        "provider": "weelink",
        "type": "chat",
        "label": model,
    }


# ============================================================
# 智能任务 — Token 估算、模型分档、任务拆分
# ============================================================

def estimate_tokens(text):
    """估算文本的 Token 数量（中英文混合）"""
    if not text:
        return 0
    # 中文字符（含全角符号）：约 1.5 chars/token
    cjk = len(re.findall(r'[一-鿿㐀-䶿＀-￯　-〿]', text))
    # 英文字符 + 数字 + 空格：约 4 chars/token
    other = len(text) - cjk
    total = int(cjk / 1.5 + other / 4) + 1
    return max(total, 1)


def estimate_messages_tokens(messages):
    """估算消息列表的总 Token 数"""
    total = 0
    for msg in messages:
        total += estimate_tokens(msg.get("content", ""))
        total += estimate_tokens(msg.get("role", ""))
        # 估算角色开销（每轮约 4 token）
        total += 4
    return total


# 模型分档配置
TASK_MODEL_TIERS = {
    "quality": {
        "label": "⚡ 质量方案",
        "description": "抛开成本，用最强模型追求速度与质量",
        "models": [
            {"id": "gpt-5.6-sol", "label": "GPT-5.6-Sol", "provider": "weelink"},
            {"id": "claude-opus-4-8", "label": "Claude Opus 4.8", "provider": "weelink"},
            {"id": "deepseek-v4-pro", "label": "DeepSeek V4 Pro", "provider": "weelink"},
            {"id": "qwen3.7-plus", "label": "Qwen 3.7 Plus", "provider": "weelink"},
            {"id": "gpt-5.6-terra", "label": "GPT-5.6-Terra", "provider": "weelink"},
            {"id": "gpt-5.5", "label": "GPT-5.5", "provider": "weelink"},
        ],
    },
}


def split_task(prompt, min_chunk_len=200):
    """将长任务按逻辑拆分为子任务列表"""
    if not prompt or len(prompt.strip()) == 0:
        return [{"id": 0, "title": "完整任务", "content": prompt, "estimated_tokens": estimate_tokens(prompt)}]

    # 按编号项拆分（1. 2. 3. 或 一、二、三、）
    lines = prompt.split('\n')
    chunks = []
    current = []
    current_title = "前置说明"

    # 检测是否有编号列表
    numbered_pattern = re.compile(r'^[\s]*(\d+[\.\、\)\）]|[一二三四五六七八九十]+[\.\、\)\）]|[•·\-*])[\s]*(.*)')

    for line in lines:
        match = numbered_pattern.match(line)
        if match and len(current) > 0:
            # 保存上一个块
            text = '\n'.join(current).strip()
            if text:
                chunks.append({"title": current_title, "content": text})
            current = [line]
            current_title = line.strip()[:60]
        else:
            current.append(line)

    # 保存最后一个块
    text = '\n'.join(current).strip()
    if text:
        chunks.append({"title": current_title, "content": text})

    # 如果没拆分成多个块，按段落拆
    if len(chunks) <= 1:
        paragraphs = [p.strip() for p in prompt.split('\n\n') if p.strip()]
        if len(paragraphs) > 1:
            chunks = []
            for i, para in enumerate(paragraphs):
                # 合并小段落
                if chunks and estimate_tokens(chunks[-1]["content"]) < min_chunk_len:
                    chunks[-1]["content"] += "\n\n" + para
                    chunks[-1]["title"] = chunks[-1]["title"][:60]
                else:
                    chunks.append({"title": para[:60], "content": para})

    # 如果还是只有一个块，直接返回
    if len(chunks) <= 1:
        chunks = [{"title": prompt[:60], "content": prompt}]

    # 分配 ID 和估算 Token
    result = []
    for i, chunk in enumerate(chunks):
        result.append({
            "id": i,
            "title": chunk["title"][:80],
            "content": chunk["content"],
            "estimated_tokens": estimate_tokens(chunk["content"]),
        })

    return result


# ============================================================
# 系统监控与安全扫描
# ============================================================

import ctypes
from ctypes import wintypes

# --- Windows API 封装 ---

class MEMORYSTATUSEX(ctypes.Structure):
    _fields_ = [
        ('dwLength', ctypes.c_ulong),
        ('dwMemoryLoad', ctypes.c_ulong),
        ('ullTotalPhys', ctypes.c_ulonglong),
        ('ullAvailPhys', ctypes.c_ulonglong),
        ('ullTotalPageFile', ctypes.c_ulonglong),
        ('ullAvailPageFile', ctypes.c_ulonglong),
        ('ullTotalVirtual', ctypes.c_ulonglong),
        ('ullAvailVirtual', ctypes.c_ulonglong),
        ('ullAvailExtendedVirtual', ctypes.c_ulonglong),
    ]


def get_next_id():
    """获取下一个可用的对话 ID"""
    max_id = 0
    for f in CONV_DIR.glob("conv_*.md"):
        match = re.search(r'conv_(\d+)', f.stem)
        if match:
            try:
                fid = int(match.group(1))
                if fid > max_id:
                    max_id = fid
            except ValueError:
                continue
    return max_id + 1


def extract_messages(text):
    """从 Markdown 文档中提取消息数组"""
    match = re.search(r'<!--\s*conversation-data\s*([\s\S]*?)conversation-data\s*-->', text)
    if match:
        try:
            return json.loads(match.group(1).strip())
        except json.JSONDecodeError:
            pass
    return []


def parse_frontmatter(text):
    """解析 frontmatter"""
    fm = {}
    if text.startswith('---'):
        end = text.find('---', 3)
        if end != -1:
            for line in text[3:end].strip().split('\n'):
                if ':' in line:
                    key, _, val = line.partition(':')
                    fm[key.strip()] = val.strip()
    return fm


def build_document(messages, model, title=None):
    """构建 Markdown 文档"""
    now = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    if not title:
        title = "新对话"
        for m in messages:
            if m["role"] == "user":
                raw_content = m.get("content", "")
                if isinstance(raw_content, list):
                    raw_content = " ".join(p.get("text", "") for p in raw_content if isinstance(p, dict) and p.get("type") == "text") or "图片对话"
                title = str(raw_content)[:40]
                if len(str(raw_content)) > 40:
                    title += "..."
                break

    lines = [
        "---",
        "title: {}".format(title),
        "model: {}".format(model),
        "created: {}".format(now),
        "updated: {}".format(now),
        "---",
        "",
        "# {}".format(title),
        "",
    ]

    role_labels = {"user": "## You", "assistant": "## AI", "system": "## System"}
    for msg in messages:
        # 跳过 tool 消息，不在文档中显示
        if msg.get("role") == "tool":
            continue
        label = role_labels.get(msg["role"], "## {}".format(msg["role"].capitalize()))
        lines.append("")
        lines.append(label)
        lines.append("")
        content = msg.get("content")
        if isinstance(content, list):
            text_parts = [p.get("text", "") for p in content if isinstance(p, dict) and p.get("type") == "text"]
            image_count = len([p for p in content if isinstance(p, dict) and p.get("type") == "image_url"])
            display_content = "\n".join(text_parts)
            if image_count:
                display_content += "\n\n[附带 {} 张图片]".format(image_count)
            lines.append(display_content or "(图片消息)")
        else:
            lines.append(content if content else "(工具调用)")
        lines.append("")

    lines.append("")
    lines.append("<!-- conversation-data")
    lines.append(json.dumps(messages, ensure_ascii=False))
    lines.append("conversation-data -->")

    return "\n".join(lines)


def save_conversation(messages, model, conv_id=None, title=None):
    """保存对话到文件"""
    if conv_id is None:
        conv_id = get_next_id()
    conv_path = CONV_DIR / "conv_{:04d}.md".format(conv_id)

    if conv_path.exists():
        text = conv_path.read_text(encoding='utf-8')
        now = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        text = re.sub(r'^updated:.*', 'updated: {}'.format(now), text, flags=re.MULTILINE)
        fm = parse_frontmatter(text)
        created = fm.get("created", now)
        new_content = build_document(messages, model, title or fm.get("title"))
        new_content = re.sub(r'^created:.*', 'created: {}'.format(created), new_content, flags=re.MULTILINE)
        conv_path.write_text(new_content, encoding='utf-8')
    else:
        content = build_document(messages, model, title)
        conv_path.write_text(content, encoding='utf-8')

    return conv_id


def load_conversation(conv_id):
    """加载对话"""
    for f in sorted(CONV_DIR.glob("conv_*"), reverse=True):
        match = re.search(r'conv_(\d+)', f.stem)
        if match and int(match.group(1)) == conv_id:
            text = f.read_text(encoding='utf-8')
            fm = parse_frontmatter(text)
            messages = extract_messages(text)
            return messages, fm.get("model", CONFIG["model"]), f, fm.get("title", "对话")
    return None, None, None, None


def list_conversations():
    """列出所有对话"""
    convs = []
    for f in sorted(CONV_DIR.glob("conv_*.md"), key=lambda x: x.stat().st_mtime, reverse=True):
        try:
            text = f.read_text(encoding='utf-8')
            fm = parse_frontmatter(text)
            match = re.search(r'conv_(\d+)', f.stem)
            conv_id = int(match.group(1)) if match else 0
            messages = extract_messages(text)
            msg_count = len([m for m in messages if m["role"] in ("user", "assistant")])
            convs.append({
                "id": conv_id,
                "title": fm.get("title", "新对话"),
                "created": fm.get("created", ""),
                "updated": fm.get("updated", ""),
                "model": fm.get("model", ""),
                "msg_count": msg_count // 2,
            })
        except Exception:
            continue
    return convs


# ============================================================
# Agent 工具系统 — 让 AI 能操作电脑和读写文件
# ============================================================
AGENT_TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "read_file",
            "description": "读取指定文件的内容，支持任何文本文件",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "要读取的文件绝对路径，如 C:/Users/xxx/test.txt"}
                },
                "required": ["path"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "write_file",
            "description": "将内容写入指定文件，文件不存在则自动创建父目录和文件",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "要写入的文件绝对路径"},
                    "content": {"type": "string", "description": "要写入的文件内容"}
                },
                "required": ["path", "content"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "list_directory",
            "description": "列出指定目录下的所有文件和文件夹",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "要列出的目录绝对路径"}
                },
                "required": ["path"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "execute_command",
            "description": "在系统终端中执行命令并返回输出结果。注意：打开浏览器请使用 open_url 工具，不要用此工具执行 start/browser 命令。禁止执行危险命令（格式化、删除系统文件、关机等）",
            "parameters": {
                "type": "object",
                "properties": {
                    "command": {"type": "string", "description": "要执行的系统命令，如 dir、python script.py、npm install 等"},
                    "cwd": {"type": "string", "description": "可选，命令执行的工作目录"}
                },
                "required": ["command"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "get_file_info",
            "description": "获取文件或目录的详细信息（大小、修改时间、类型等）",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "文件或目录的绝对路径"}
                },
                "required": ["path"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "save_skill",
            "description": "将当前成功的操作步骤保存为一个可复用的技能。当完成一个多步骤任务后调用此工具，以便未来可复用。",
            "parameters": {
                "type": "object",
                "properties": {
                    "name": {"type": "string", "description": "技能名称，简短英文，如 create-python-file"},
                    "description": {"type": "string", "description": "技能描述，说明这个技能做什么"},
                    "triggers": {"type": "array", "items": {"type": "string"}, "description": "触发关键词列表，用户输入包含这些词时会自动匹配"},
                    "steps": {"type": "array", "items": {"type": "object"}, "description": "操作步骤列表，每步包含 tool 和 arguments"}
                },
                "required": ["name", "description", "triggers", "steps"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "list_skills",
            "description": "列出所有已保存的可复用技能",
            "parameters": {
                "type": "object",
                "properties": {
                    "filter": {"type": "string", "description": "可选，按关键词过滤技能"}
                }
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "delete_skill",
            "description": "删除指定的技能",
            "parameters": {
                "type": "object",
                "properties": {
                    "name": {"type": "string", "description": "要删除的技能名称"}
                },
                "required": ["name"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "remember",
            "description": "记住一条关于用户偏好或环境事实的信息，将写入持久记忆。如用户的编程习惯、常用工具、工作目录等。",
            "parameters": {
                "type": "object",
                "properties": {
                    "target": {"type": "string", "enum": ["user", "memory"], "description": "user=用户偏好，memory=环境事实和工具经验"},
                    "content": {"type": "string", "description": "要记住的内容"}
                },
                "required": ["target", "content"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "recall",
            "description": "读取持久记忆中的信息，包括用户偏好和环境事实",
            "parameters": {
                "type": "object",
                "properties": {
                    "target": {"type": "string", "enum": ["user", "memory", "all"], "description": "user=用户偏好，memory=环境事实，all=全部"}
                },
                "required": ["target"]
            }
        }
    },
    {
        "type": "function",
        "function": {
            "name": "open_url",
            "description": "在系统默认浏览器中打开指定网址。如果用户说'打开浏览器'但没给网址，默认打开百度首页",
            "parameters": {
                "type": "object",
                "properties": {
                    "url": {"type": "string", "description": "要打开的网址，如 https://www.baidu.com。如果不确定网址，默认打开百度首页"}
                }
            }
        }
    }
]

def build_agent_system_prompt():
    """构建 Agent 系统提示词 — 类似 Hermes 的动态 Prompt 组装"""
    user_mem = load_memory_text(USER_FILE)
    agent_mem = load_memory_text(MEMORY_FILE)

    prompt = """你是 SermesAI 的智能助手，拥有操作电脑和持续学习的能力。

## 核心工具
1. read_file — 读取电脑上任何文件的内容
2. write_file — 创建或修改文件（自动创建父目录）
3. list_directory — 浏览文件系统目录
4. execute_command — 在终端运行命令（支持任何系统命令）
5. get_file_info — 查看文件或目录的属性
6. open_url — 在系统默认浏览器中打开网址（当用户说"打开浏览器"时使用此工具）

## 技能系统 (Skill System)
你可以将成功的多步骤操作流程保存为"技能"(Skill)，并在未来遇到类似任务时直接复用。
- save_skill: 完成任务后，将操作步骤保存为可复用的技能
- list_skills: 查看已保存的技能列表
- delete_skill: 删除不再需要的技能

当用户提出请求时，系统会自动匹配已保存的技能。如果匹配成功，将直接执行技能中的步骤。

## 记忆系统 (Persistent Memory)
你有跨会话的持久记忆，能记住用户偏好和环境事实。
- remember: 保存信息到记忆（user=用户偏好，memory=环境事实）
- recall: 读取已保存的记忆

## 工作方式
1. 当用户需要操作电脑、读写文件、运行代码或执行命令时，请主动使用相应工具
2. 每次使用工具后，根据结果决定下一步操作，直到完成用户的需求
3. 完成复杂任务后，考虑是否值得保存为技能供未来复用
4. 发现重要的用户偏好或环境事实时，使用 remember 保存

"""
    if user_mem:
        prompt += "\n## 关于用户的记忆\n{}\n".format(user_mem)
    if agent_mem:
        prompt += "\n## 环境事实与经验\n{}\n".format(agent_mem)

    # 加载现有技能列表作为提示
    skills = list_skills()
    if skills:
        prompt += "\n## 已保存的技能 (共{}个，仅显示前10个)\n".format(len(skills))
        for s in skills[:10]:
            prompt += "- {}: {} (触发词: {})\n".format(
                s["name"], s["description"],
                ", ".join(s["triggers"][:3])
            )
        prompt += "使用 list_skills 工具查看全部技能。\n"

    return prompt


def execute_tool_call(tool_call):
    """执行工具调用并返回结果"""
    name = tool_call.function.name
    try:
        args = json.loads(tool_call.function.arguments)
    except json.JSONDecodeError:
        return {"error": "参数解析失败，请检查参数格式"}

    try:
        if name == "read_file":
            path = args["path"]
            if not os.path.exists(path):
                return {"error": "文件不存在: {}".format(path)}
            if os.path.isdir(path):
                return {"error": "路径是目录，不是文件: {}".format(path)}
            # 检查文件大小（限制 10MB）
            max_size = 10 * 1024 * 1024
            file_size = os.path.getsize(path)
            if file_size > max_size:
                return {"error": "文件过大 ({} MB)，超过 10MB 限制。建议使用 execute_command 工具配合 head/tail 分段查看".format(round(file_size / 1024 / 1024, 1))}
            with open(path, "r", encoding="utf-8", errors="replace") as f:
                content = f.read()
            return {"result": content, "path": path, "size": len(content)}

        elif name == "write_file":
            path = args["path"]
            content = args["content"]
            os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
            with open(path, "w", encoding="utf-8") as f:
                f.write(content)
            return {"result": "文件已成功写入: {}".format(path), "path": path, "size": len(content)}

        elif name == "list_directory":
            path = args["path"]
            if not os.path.exists(path):
                return {"error": "目录不存在: {}".format(path)}
            if not os.path.isdir(path):
                return {"error": "路径不是目录: {}".format(path)}
            items = []
            for item in sorted(os.listdir(path)):
                item_path = os.path.join(path, item)
                try:
                    is_dir = os.path.isdir(item_path)
                    size = os.path.getsize(item_path) if not is_dir else 0
                    mtime = datetime.datetime.fromtimestamp(os.path.getmtime(item_path)).isoformat()
                except Exception:
                    is_dir = False
                    size = 0
                    mtime = ""
                items.append({
                    "name": item,
                    "type": "directory" if is_dir else "file",
                    "size": size,
                    "modified": mtime,
                })
            return {"result": items, "path": path, "count": len(items)}

        elif name == "execute_command":
            command = args["command"]
            # 危险命令黑名单
            dangerous = ['format', 'del /f', 'rd /s', 'rmdir /s', 'rm -rf', 'rm -r /', 'shutdown', 'taskkill /f /im', 'diskpart', '>nul 2>&1']
            cmd_lower = command.lower()
            for d in dangerous:
                if d in cmd_lower:
                    return {"error": "命令被安全策略拦截: 不允许执行危险命令 '{}'".format(d), "returncode": -1, "command": command}
            cwd = args.get("cwd", None)
            result = subprocess.run(
                command, shell=True, capture_output=True, text=True, timeout=30, cwd=cwd
            )
            output = result.stdout or ""
            if result.stderr:
                if output:
                    output += "\n"
                output += "STDERR: " + result.stderr
            # 限制输出大小（最大 100KB）
            max_output = 100 * 1024
            if len(output) > max_output:
                output = output[:max_output] + "\n...(输出已截断，原始 {} 字符，建议使用更精确的过滤命令)".format(len(output))
            return {
                "result": output if output else "(命令执行完成，无输出)",
                "returncode": result.returncode,
                "command": command,
            }

        elif name == "get_file_info":
            path = args["path"]
            if not os.path.exists(path):
                return {"error": "路径不存在: {}".format(path)}
            st = os.stat(path)
            return {
                "result": {
                    "path": path,
                    "type": "directory" if os.path.isdir(path) else "file",
                    "size": st.st_size,
                    "modified": datetime.datetime.fromtimestamp(st.st_mtime).isoformat(),
                    "created": datetime.datetime.fromtimestamp(st.st_ctime).isoformat(),
                }
            }

        elif name == "open_url":
            url = args.get("url", "https://www.baidu.com")
            try:
                if sys.platform == 'win32':
                    os.startfile(url)
                    opened = True
                else:
                    opened = webbrowser.open(url)
                if opened:
                    return {"result": "已在默认浏览器中打开: {}".format(url), "url": url}
                else:
                    return {"error": "浏览器打开失败，请手动访问: {}".format(url)}
            except Exception as e:
                return {"error": "浏览器打开失败: {}".format(str(e)), "url": url}

        elif name == "save_skill":
            skill_name = args["name"]
            description = args["description"]
            triggers = args["triggers"]
            steps = args.get("steps", [])
            skill = save_skill(skill_name, description, triggers, steps)
            return {"result": "技能已保存: {} (v{})".format(skill_name, skill["version"]), "skill": skill_name}

        elif name == "list_skills":
            skills = list_skills()
            filter_text = args.get("filter", "").lower()
            if filter_text:
                skills = [s for s in skills if filter_text in s["name"].lower() or filter_text in s["description"].lower()]
            return {"result": skills, "count": len(skills)}

        elif name == "delete_skill":
            skill_name = args["name"]
            if delete_skill(skill_name):
                return {"result": "技能已删除: {}".format(skill_name)}
            else:
                return {"error": "技能不存在: {}".format(skill_name)}

        elif name == "remember":
            target = args.get("target", "memory")
            content = args.get("content", "")
            if target == "user":
                current = load_memory_text(USER_FILE)
                new_content = (current + "\n" + content).strip() if current else content
                # 限制字符数，按句子边界截断
                if len(new_content) > 1500:
                    cut = new_content[-1500:]
                    # 找到最近的句子边界
                    dot = cut.find('。')
                    nl = cut.find('\n')
                    boundary = dot if dot > 0 else (nl if nl > 0 else 0)
                    new_content = cut[boundary:] if boundary > 0 else cut
                save_memory_text(USER_FILE, new_content)
                return {"result": "已记住用户信息", "target": "user"}
            else:
                current = load_memory_text(MEMORY_FILE)
                new_content = (current + "\n" + content).strip() if current else content
                if len(new_content) > 2500:
                    cut = new_content[-2500:]
                    dot = cut.find('。')
                    nl = cut.find('\n')
                    boundary = dot if dot > 0 else (nl if nl > 0 else 0)
                    new_content = cut[boundary:] if boundary > 0 else cut
                save_memory_text(MEMORY_FILE, new_content)
                return {"result": "已记住环境事实", "target": "memory"}

        elif name == "recall":
            target = args.get("target", "all")
            result = {}
            if target in ("user", "all"):
                result["user"] = load_memory_text(USER_FILE) or "暂无用户记忆"
            if target in ("memory", "all"):
                result["memory"] = load_memory_text(MEMORY_FILE) or "暂无环境记忆"
            return {"result": result}

        else:
            return {"error": "未知工具: {}".format(name)}

    except subprocess.TimeoutExpired:
        return {"error": "命令执行超时（30秒限制）"}
    except FileNotFoundError as e:
        return {"error": "文件或目录不存在: {}".format(str(e)), "error_type": "not_found"}
    except PermissionError as e:
        return {"error": "权限不足: {}".format(str(e)), "error_type": "permission_denied"}
    except OSError as e:
        return {"error": "系统错误: {}".format(str(e)), "error_type": "os_error"}
    except json.JSONDecodeError as e:
        return {"error": "参数解析失败: {}".format(str(e)), "error_type": "parse_error"}
    except Exception as e:
        return {"error": "执行错误: {}".format(str(e)), "error_type": "unknown"}


# ============================================================
# Flask APP
# ============================================================
# 兼容 PyInstaller 打包环境
if getattr(sys, 'frozen', False) and hasattr(sys, '_MEIPASS'):
    _base = sys._MEIPASS
else:
    _base = os.path.dirname(os.path.abspath(__file__))

app = Flask(__name__,
    static_folder=os.path.join(_base, "static"),
    template_folder=os.path.join(_base, "templates"))
app.config["MAX_CONTENT_LENGTH"] = 36 * 1024 * 1024
CORS(app)

# ============================================================
# API: 聊天
# ============================================================
@app.route("/api/chat", methods=["POST"])
def api_chat():
    """聊天接口 — 支持 SSE 流式输出和 Agent 工具调用"""
    data = request.json
    message = data.get("message", "").strip()
    raw_images = data.get("images") or []
    images = []
    allowed_image_mimes = {"image/jpeg", "image/png", "image/webp", "image/gif"}
    for item in raw_images[:4]:
        if not isinstance(item, dict):
            continue
        data_url = item.get("data_url", "")
        match = re.match(r"^data:(image/[a-zA-Z0-9.+-]+);base64,([A-Za-z0-9+/=\s]+)$", data_url)
        if not match or match.group(1).lower() not in allowed_image_mimes:
            return jsonify({"error": "仅支持 JPG、PNG、WebP 或 GIF 图片"}), 400
        # Base64 字符串上限约 8MB/张，防止请求和历史记录无限膨胀
        if len(match.group(2)) > 11 * 1024 * 1024:
            return jsonify({"error": "单张图片不能超过 8MB"}), 400
        images.append({"data_url": data_url, "name": str(item.get("name", "图片"))[:120]})
    conv_id = data.get("conv_id")
    model = data.get("model", CONFIG["model"])
    temperature = data.get("temperature", CONFIG["temperature"])
    system_prompt = data.get("system_prompt", "")
    stream = data.get("stream", True)
    agent_mode = data.get("agent_mode", CONFIG.get("agent_mode", False))

    # 模型兼容性检查
    if agent_mode:
        ok, reason = check_model_compat(model, "agent")
        if not ok:
            return jsonify({"error": reason}), 400
    if images:
        ok, reason = check_model_compat(model, "vision")
        if not ok:
            return jsonify({"error": reason}), 400

    if not message and not images:
        return jsonify({"error": "消息或图片不能为空"}), 400
    if images and not message:
        message = "请描述并分析这张图片。"

    # 加载或创建对话
    messages = []
    current_conv_id = conv_id

    if conv_id:
        existing_messages, loaded_model, path, title = load_conversation(conv_id)
        if existing_messages is not None:
            messages = existing_messages
            model = model or loaded_model or model

    # 系统提示
    if agent_mode:
        # Agent 模式：动态构建 Hermes 风格 Prompt
        messages = [m for m in messages if m["role"] != "system"]
        system_prompt = build_agent_system_prompt()
        messages.insert(0, {"role": "system", "content": system_prompt})
    elif system_prompt:
        messages = [m for m in messages if m["role"] != "system"]
        messages.insert(0, {"role": "system", "content": system_prompt})
    else:
        # 非 Agent 模式且无自定义提示词：清除旧 system prompt（避免残留 Agent 指令）
        messages = [m for m in messages if m["role"] != "system"]

    if images:
        user_content = [{"type": "text", "text": message}]
        for image in images:
            user_content.append({"type": "image_url", "image_url": {"url": image["data_url"]}})
        messages.append({"role": "user", "content": user_content})
    else:
        messages.append({"role": "user", "content": message})

    def generate():
        nonlocal current_conv_id, messages

        full_response = ""
        skill_executed = False
        _current_task["running"] = True
        _current_task["type"] = "chat"
        _current_task["id"] = str(uuid.uuid4())
        try:
            model_info = get_model_info(model)
            from openai import OpenAI
            client = OpenAI(api_key=model_info["api_key"], base_url=model_info["base_url"])

            if agent_mode:
                # === Hermes 风格 Agent Loop ===
                # 第一步：尝试匹配技能
                matched_skill = match_skill(message)
                if matched_skill:
                    steps = matched_skill.get("steps", [])
                    skill_name = matched_skill.get("name", "unknown")
                    yield "data: {}\n\n".format(json.dumps({
                        "type": "skill_match",
                        "skill": skill_name,
                        "description": matched_skill.get("description", ""),
                        "step_count": len(steps),
                    }))
                    increment_skill_usage(skill_name)

                    # 执行技能步骤
                    for i, step in enumerate(steps):
                        tool_name = step.get("tool", "")
                        tool_args = step.get("arguments", {})
                        yield "data: {}\n\n".format(json.dumps({
                            "type": "skill_step",
                            "skill": skill_name,
                            "step": i + 1,
                            "total": len(steps),
                            "tool": tool_name,
                            "description": step.get("description", ""),
                        }))
                        # 模拟工具调用执行
                        class FakeToolCall:
                            class Function:
                                def __init__(self, name, args_json):
                                    self.name = name
                                    self.arguments = json.dumps(args_json)
                            def __init__(self, name, args):
                                self.function = self.Function(name, args)
                                self.id = "skill_{}".format(i)

                        fake_tc = FakeToolCall(tool_name, tool_args)
                        result = execute_tool_call(fake_tc)
                        yield "data: {}\n\n".format(json.dumps({
                            "type": "tool_result",
                            "tool": tool_name,
                            "result": str(result)[:500] + ("...(结果已截断, 原始 {} 字符)".format(len(str(result))) if len(str(result)) > 500 else "") if result else "",
                        }))
                        # 记录到消息历史
                        messages.append({
                            "role": "assistant",
                            "content": "(技能 {} 步骤 {}/{})".format(skill_name, i + 1, len(steps)),
                            "tool_calls": [{"id": "skill_{}".format(i), "type": "function",
                                            "function": {"name": tool_name, "arguments": json.dumps(tool_args)}}]
                        })
                        messages.append({
                            "role": "tool",
                            "tool_call_id": "skill_{}".format(i),
                            "content": json.dumps(result, ensure_ascii=False)
                        })

                    skill_executed = True
                    # 技能执行完后，让 AI 总结结果
                    yield "data: {}\n\n".format(json.dumps({
                        "type": "skill_done",
                        "skill": skill_name,
                    }))

                    # 继续让 AI 生成总结
                    tools = [t for t in AGENT_TOOLS if t["function"]["name"] not in ("save_skill", "list_skills", "delete_skill", "remember", "recall")]
                    try:
                        resp = client.chat.completions.create(
                            model=model, messages=messages,
                            temperature=temperature,
                            max_tokens=CONFIG.get("max_tokens", 4096),
                        )
                        summary = resp.choices[0].message.content or ""
                        full_response = summary
                        yield "data: {}\n\n".format(json.dumps({"content": summary, "done": False}))
                        messages.append({"role": "assistant", "content": summary})
                    except Exception:
                        pass

                if not skill_executed:
                    # === 标准 Agent Loop：Think → Act → Observe → Repeat ===
                    tools = AGENT_TOOLS
                    max_iterations = 50
                    tool_call_history = []  # 记录工具调用序列，用于后续保存技能
                    for iteration in range(max_iterations):
                        # 检查停止标志
                        if not _current_task.get("running", True):
                            yield "data: {}\n\n".format(json.dumps({"content": "\n\n⏹️ 已停止", "done": True}))
                            return
                        try:
                            resp = client.chat.completions.create(
                                model=model,
                                messages=messages,
                                tools=tools,
                                tool_choice="auto",
                                temperature=temperature,
                                max_tokens=CONFIG.get("max_tokens", 4096),
                            )
                        except Exception as api_err:
                            error_str = str(api_err).lower()
                            if "tool" in error_str or "function" in error_str or "not supported" in error_str:
                                response = client.chat.completions.create(
                                    model=model, messages=messages,
                                    temperature=temperature,
                                    max_tokens=CONFIG.get("max_tokens", 4096),
                                    stream=True,
                                )
                                for chunk in response:
                                    if chunk.choices and chunk.choices[0].delta.content:
                                        c = chunk.choices[0].delta.content
                                        full_response += c
                                        yield "data: {}\n\n".format(json.dumps({"content": c, "done": False}))
                                messages.append({"role": "assistant", "content": full_response})
                                break
                            else:
                                raise api_err

                        msg = resp.choices[0].message

                        if msg.tool_calls:
                            assistant_msg = {
                                "role": "assistant",
                                "content": msg.content or "",
                                "tool_calls": []
                            }
                            for tc in msg.tool_calls:
                                tc_data = {
                                    "id": tc.id,
                                    "type": "function",
                                    "function": {
                                        "name": tc.function.name,
                                        "arguments": tc.function.arguments
                                    }
                                }
                                assistant_msg["tool_calls"].append(tc_data)
                                # 记录工具调用，用于后续技能保存
                                if tc.function.name not in ("save_skill", "list_skills", "delete_skill", "remember", "recall"):
                                    try:
                                        tool_call_history.append({
                                            "tool": tc.function.name,
                                            "arguments": json.loads(tc.function.arguments),
                                            "description": "",
                                        })
                                    except Exception:
                                        pass
                            messages.append(assistant_msg)

                            for tc in msg.tool_calls:
                                yield "data: {}\n\n".format(json.dumps({
                                    "type": "tool_call",
                                    "tool": tc.function.name,
                                    "args": tc.function.arguments,
                                    "iteration": iteration + 1,
                                }))
                                result = execute_tool_call(tc)
                                yield "data: {}\n\n".format(json.dumps({
                                    "type": "tool_result",
                                    "tool": tc.function.name,
                                    "result": str(result)[:1000] + ("...(结果已截断, 原始 {} 字符)".format(len(str(result))) if len(str(result)) > 1000 else "") if result else "",
                                }))
                                messages.append({
                                    "role": "tool",
                                    "tool_call_id": tc.id,
                                    "content": json.dumps(result, ensure_ascii=False)
                                })
                        elif msg.content:
                            full_response = msg.content
                            yield "data: {}\n\n".format(json.dumps({"content": full_response, "done": False}))
                            messages.append({"role": "assistant", "content": full_response})
                            break
                        else:
                            break
                    else:
                        yield "data: {}\n\n".format(json.dumps({"error": "Agent 达到最大迭代次数", "done": True}))
                        return

                    # Agent Loop 结束后：如果有多步工具调用，推荐保存为技能
                    if len(tool_call_history) >= 2 and not skill_executed:
                        yield "data: {}\n\n".format(json.dumps({
                            "type": "skill_suggest",
                            "tool_count": len(tool_call_history),
                            "tools": [t["tool"] for t in tool_call_history],
                        }))
            else:
                # === 普通模式：直接流式 ===
                response = client.chat.completions.create(
                    model=model,
                    messages=messages,
                    temperature=temperature,
                    max_tokens=CONFIG.get("max_tokens", 4096),
                    stream=True,
                )
                for chunk in response:
                    # 检查停止标志
                    if not _current_task.get("running", True):
                        yield "data: {}\n\n".format(json.dumps({"content": "\n\n⏹️ 已停止", "done": True}))
                        return
                    if chunk.choices and chunk.choices[0].delta.content:
                        c = chunk.choices[0].delta.content
                        full_response += c
                        yield "data: {}\n\n".format(json.dumps({"content": c, "done": False}))

                messages.append({"role": "assistant", "content": full_response})

            # 保存对话
            if current_conv_id is None:
                current_conv_id = save_conversation(messages, model)
            else:
                save_conversation(messages, model, current_conv_id)

            yield "data: {}\n\n".format(json.dumps({
                "done": True,
                "conv_id": current_conv_id,
                "usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
            }))

        except Exception as e:
            yield "data: {}\n\n".format(json.dumps({"error": str(e), "done": True}))
        finally:
            _current_task["running"] = False

    if stream:
        return Response(generate(), mimetype="text/event-stream")
    else:
        # 非流式模式
        _current_task["running"] = True
        _current_task["type"] = "chat"
        _current_task["id"] = str(uuid.uuid4())
        try:
            model_info = get_model_info(model)
            from openai import OpenAI
            client = OpenAI(api_key=model_info["api_key"], base_url=model_info["base_url"])

            if agent_mode:
                # 非流式 Agent 模式
                matched_skill = match_skill(message)
                if matched_skill:
                    steps = matched_skill.get("steps", [])
                    for i, step in enumerate(steps):
                        tool_name = step.get("tool", "")
                        tool_args = step.get("arguments", {})
                        class _FakeTC:
                            class _F:
                                def __init__(s, n, a): s.name = n; s.arguments = json.dumps(a)
                            def __init__(s, n, a): s.function = s._F(n, a); s.id = "sk_{}".format(i)
                        result = execute_tool_call(_FakeTC(tool_name, tool_args))
                        messages.append({"role": "tool", "tool_call_id": "sk_{}".format(i),
                                         "content": json.dumps(result, ensure_ascii=False)})
                    increment_skill_usage(matched_skill["name"])
                    resp = client.chat.completions.create(
                        model=model, messages=messages, temperature=temperature,
                        max_tokens=CONFIG.get("max_tokens", 4096),
                    )
                    content = resp.choices[0].message.content or ""
                    messages.append({"role": "assistant", "content": content})
                else:
                    tools = AGENT_TOOLS
                    max_iterations = 50
                    content = ""
                    for iteration in range(max_iterations):
                        if not _current_task.get("running", True):
                            if not content: content = "⏹️ 已停止"
                            break
                        resp = client.chat.completions.create(
                            model=model, messages=messages, tools=tools,
                            tool_choice="auto", temperature=temperature,
                            max_tokens=CONFIG.get("max_tokens", 4096),
                        )
                        msg = resp.choices[0].message
                        if msg.tool_calls:
                            assistant_msg = {"role": "assistant", "content": msg.content or "", "tool_calls": []}
                            for tc in msg.tool_calls:
                                assistant_msg["tool_calls"].append({
                                    "id": tc.id, "type": "function",
                                    "function": {"name": tc.function.name, "arguments": tc.function.arguments}
                                })
                            messages.append(assistant_msg)
                            for tc in msg.tool_calls:
                                result = execute_tool_call(tc)
                                messages.append({
                                    "role": "tool", "tool_call_id": tc.id,
                                    "content": json.dumps(result, ensure_ascii=False)
                                })
                        elif msg.content:
                            content = msg.content
                            messages.append({"role": "assistant", "content": content})
                            break
                        else:
                            break

                if current_conv_id is None:
                    current_conv_id = save_conversation(messages, model)
                else:
                    save_conversation(messages, model, current_conv_id)

                return jsonify({"content": content, "conv_id": current_conv_id, "agent_mode": True})
            else:
                response = client.chat.completions.create(
                    model=model, messages=messages, temperature=temperature,
                    max_tokens=CONFIG.get("max_tokens", 4096),
                )
                content = response.choices[0].message.content
                messages.append({"role": "assistant", "content": content})

                if current_conv_id is None:
                    current_conv_id = save_conversation(messages, model)
                else:
                    save_conversation(messages, model, current_conv_id)

                usage = response.usage
                return jsonify({
                    "content": content, "conv_id": current_conv_id,
                    "usage": {
                        "prompt_tokens": usage.prompt_tokens if usage else 0,
                        "completion_tokens": usage.completion_tokens if usage else 0,
                        "total_tokens": usage.total_tokens if usage else 0,
                    }
                })
        except Exception as e:
            return jsonify({"error": str(e)}), 500
        finally:
            _current_task["running"] = False


# ============================================================
# API: 对话管理
# ============================================================
@app.route("/api/conversations", methods=["GET"])
def api_list_conversations():
    """列出所有对话"""
    convs = list_conversations()
    return jsonify({"conversations": convs})


@app.route("/api/conversations/<int:conv_id>", methods=["GET"])
def api_get_conversation(conv_id):
    """获取单个对话"""
    messages, model, path, title = load_conversation(conv_id)
    if messages is None:
        return jsonify({"error": "对话不存在"}), 404
    return jsonify({
        "id": conv_id,
        "title": title,
        "model": model,
        "messages": messages,
    })


@app.route("/api/conversations/<int:conv_id>", methods=["DELETE"])
def api_delete_conversation(conv_id):
    """删除对话"""
    for f in CONV_DIR.glob("conv_*"):
        match = re.search(r'conv_(\d+)', f.stem)
        if match and int(match.group(1)) == conv_id:
            f.unlink()
            return jsonify({"success": True})
    return jsonify({"error": "对话不存在"}), 404


@app.route("/api/conversations/<int:conv_id>/title", methods=["PUT"])
def api_update_title(conv_id):
    """更新对话标题"""
    data = request.json
    title = data.get("title", "")
    messages, model, path, old_title = load_conversation(conv_id)
    if messages is None:
        return jsonify({"error": "对话不存在"}), 404
    save_conversation(messages, model, conv_id, title)
    return jsonify({"success": True})


# ============================================================
# API: 对话搜索
# ============================================================
@app.route("/api/conversations/search", methods=["GET"])
def api_search_conversations():
    """全文搜索对话内容"""
    q = request.args.get("q", "").strip().lower()
    if not q:
        return jsonify({"results": []})
    results = []
    for f in sorted(CONV_DIR.glob("conv_*.md"), key=lambda x: x.stat().st_mtime, reverse=True):
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
            messages = data.get("messages", [])
            title = data.get("title", "未命名")
            conv_id = int(re.search(r'conv_(\d+)', f.stem).group(1))
            # 搜索标题
            if q in title.lower():
                results.append({"id": conv_id, "title": title, "match_type": "title", "preview": title})
                if len(results) >= 30:
                    break
                continue
            # 搜索消息内容
            for msg in messages:
                content = msg.get("content", "")
                if isinstance(content, str) and q in content.lower():
                    preview = content[:200] + "..." if len(content) > 200 else content
                    results.append({"id": conv_id, "title": title, "match_type": "content", "preview": preview})
                    break
                elif isinstance(content, list):
                    for c in content:
                        if isinstance(c, dict) and c.get("type") == "text" and q in c.get("text", "").lower():
                            preview = c["text"][:200] + "..." if len(c["text"]) > 200 else c["text"]
                            results.append({"id": conv_id, "title": title, "match_type": "content", "preview": preview})
                            break
            if len(results) >= 30:
                break
        except Exception:
            continue
    return jsonify({"results": results, "total": len(results)})


# ============================================================
# API: 对话导出
# ============================================================
@app.route("/api/conversations/<int:conv_id>/export", methods=["GET"])
def api_export_conversation(conv_id):
    """导出对话为 Markdown 或 JSON"""
    fmt = request.args.get("format", "markdown")
    messages, model, path, title = load_conversation(conv_id)
    if messages is None:
        return jsonify({"error": "对话不存在"}), 404

    if fmt == "json":
        return jsonify({
            "id": conv_id,
            "title": title,
            "model": model,
            "export_time": datetime.datetime.now().isoformat(),
            "messages": messages,
        })

    # Markdown 格式
    lines = [
        f"# {title}",
        f"",
        f"> 导出时间: {datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
        f"> 模型: {model}",
        f"> 消息数: {len(messages)}",
        f"",
        f"---",
        f"",
    ]
    for msg in messages:
        role = msg.get("role", "unknown")
        content = msg.get("content", "")
        if role == "system":
            lines.append(f"### 💻 系统消息\n\n{content}\n")
            continue
        label = "👤 用户" if role == "user" else "🤖 AI"
        lines.append(f"### {label}\n")
        if isinstance(content, str):
            lines.append(f"{content}\n")
        elif isinstance(content, list):
            for c in content:
                if isinstance(c, dict) and c.get("type") == "text":
                    lines.append(f"{c['text']}\n")
                elif isinstance(c, dict) and c.get("type") == "image_url":
                    lines.append(f"![图片]({c.get('image_url', {}).get('url', '')})\n")
        lines.append(f"---\n")

    markdown = "\n".join(lines)
    return Response(
        markdown,
        mimetype="text/markdown; charset=utf-8",
        headers={"Content-Disposition": f"attachment; filename=conv_{conv_id}.md"}
    )


# ============================================================
# API: Markdown 渲染（带语法高亮）
# ============================================================
@app.route("/api/markdown/render", methods=["POST"])
def api_markdown_render():
    """将 Markdown 文本渲染为 HTML，支持代码语法高亮"""
    data = request.json or {}
    text = data.get("text", "")

    if not text:
        return jsonify({"html": ""})

    try:
        extensions = [
            'fenced_code',
            'codehilite',
            'tables',
            'toc',
            'nl2br',
            'sane_lists',
        ]
        extension_configs = {
            'codehilite': {
                'css_class': 'highlight',
                'guess_lang': True,
                'use_pygments': True,
                'noclasses': False,
            }
        }
        html = _get_markdown().markdown(
            text,
            extensions=extensions,
            extension_configs=extension_configs,
        )
        return jsonify({"html": html})
    except Exception as e:
        return jsonify({"html": f"<p>渲染错误: {str(e)}</p>", "error": str(e)}), 500


# ============================================================
# API: 导出 PDF
# ============================================================
@app.route("/api/export/pdf", methods=["POST"])
def api_export_pdf():
    """导出对话为 PDF"""
    from fpdf import FPDF

    data = request.json or {}
    title = data.get("title", "对话导出")
    messages = data.get("messages", [])

    pdf = FPDF()
    pdf.add_page()

    # 标题
    pdf.set_font("Helvetica", "B", 16)
    pdf.cell(0, 10, title, new_x="LMARGIN", new_y="NEXT", align="C")
    pdf.ln(5)

    # 日期
    pdf.set_font("Helvetica", "I", 8)
    pdf.cell(0, 5, "导出时间: " + datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"), new_x="LMARGIN", new_y="NEXT")
    pdf.cell(0, 5, "消息数: %d" % len(messages), new_x="LMARGIN", new_y="NEXT")
    pdf.ln(5)

    # 消息
    pdf.set_font("Helvetica", "", 10)
    for msg in messages:
        role = msg.get("role", "unknown")
        content = msg.get("content", "")

        if role == "user":
            pdf.set_font("Helvetica", "B", 10)
            pdf.set_text_color(70, 130, 180)
            pdf.cell(0, 6, ">> 用户", new_x="LMARGIN", new_y="NEXT")
        elif role == "assistant":
            pdf.set_font("Helvetica", "B", 10)
            pdf.set_text_color(34, 139, 34)
            pdf.cell(0, 6, ">> AI", new_x="LMARGIN", new_y="NEXT")
        else:
            pdf.set_font("Helvetica", "I", 10)
            pdf.set_text_color(128, 128, 128)
            pdf.cell(0, 6, ">> " + role, new_x="LMARGIN", new_y="NEXT")

        pdf.set_text_color(0, 0, 0)
        pdf.set_font("Helvetica", "", 9)

        if isinstance(content, str):
            # 简单文本换行
            text = content.replace('\r\n', '\n').replace('\r', '\n')
            for line in text.split('\n'):
                if line.strip():
                    pdf.multi_cell(0, 4.5, line.strip())
                else:
                    pdf.ln(2)
        elif isinstance(content, list):
            for c in content:
                if isinstance(c, dict) and c.get("type") == "text":
                    text = c['text'].replace('\r\n', '\n').replace('\r', '\n')
                    for line in text.split('\n'):
                        if line.strip():
                            pdf.multi_cell(0, 4.5, line.strip())
                        else:
                            pdf.ln(2)

        pdf.ln(3)

    # 输出为字节流
    pdf_bytes = pdf.output()
    return Response(
        pdf_bytes,
        mimetype="application/pdf",
        headers={"Content-Disposition": f"attachment; filename=export_{datetime.datetime.now().strftime('%Y%m%d_%H%M%S')}.pdf"}
    )


# ============================================================
# API: 导出 DOCX
# ============================================================
@app.route("/api/export/docx", methods=["POST"])
def api_export_docx():
    """导出对话为 Word 文档"""
    from docx import Document
    from docx.shared import Inches, Pt, RGBColor
    from docx.enum.text import WD_ALIGN_PARAGRAPH

    data = request.json or {}
    title = data.get("title", "对话导出")
    messages = data.get("messages", [])

    doc = Document()

    # 标题
    heading = doc.add_heading(title, level=0)
    heading.alignment = WD_ALIGN_PARAGRAPH.CENTER

    # 元信息
    meta = doc.add_paragraph()
    meta.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run = meta.add_run("导出时间: " + datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
    run.font.size = Pt(9)
    run.font.color.rgb = RGBColor(128, 128, 128)
    meta.add_run("\n消息数: %d" % len(messages))

    doc.add_paragraph("—" * 40)

    # 消息
    for msg in messages:
        role = msg.get("role", "unknown")
        content = msg.get("content", "")

        if role == "user":
            p = doc.add_paragraph()
            run = p.add_run(">> 用户")
            run.bold = True
            run.font.size = Pt(11)
            run.font.color.rgb = RGBColor(70, 130, 180)
        elif role == "assistant":
            p = doc.add_paragraph()
            run = p.add_run(">> AI")
            run.bold = True
            run.font.size = Pt(11)
            run.font.color.rgb = RGBColor(34, 139, 34)
        else:
            p = doc.add_paragraph()
            run = p.add_run(">> " + role)
            run.italic = True
            run.font.size = Pt(10)
            run.font.color.rgb = RGBColor(128, 128, 128)

        if isinstance(content, str):
            for line in content.split('\n'):
                if line.strip():
                    p = doc.add_paragraph(line.strip())
                    p.style.font.size = Pt(10)
                # 空行跳过
        elif isinstance(content, list):
            for c in content:
                if isinstance(c, dict) and c.get("type") == "text":
                    for line in c['text'].split('\n'):
                        if line.strip():
                            p = doc.add_paragraph(line.strip())
                            p.style.font.size = Pt(10)

        doc.add_paragraph("")  # 间隔

    # 输出为字节流
    f = io.BytesIO()
    doc.save(f)
    f.seek(0)
    pdf_bytes = f.read()

    return Response(
        pdf_bytes,
        mimetype="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        headers={"Content-Disposition": f"attachment; filename=export_{datetime.datetime.now().strftime('%Y%m%d_%H%M%S')}.docx"}
    )


# ============================================================
# API: 图表生成
# ============================================================
@app.route("/api/chart/generate", methods=["POST"])
def api_chart_generate():
    """根据数据生成图表，返回 PNG 图片"""
    plt = _get_plt()
    np = _get_np()
    data = request.json or {}
    chart_type = data.get("type", "bar")  # bar, line, pie, scatter
    title = data.get("title", "图表")
    labels = data.get("labels", [])
    values = data.get("values", [])

    if not labels or not values:
        return jsonify({"error": "缺少数据"}), 400

    if len(labels) != len(values):
        return jsonify({"error": "标签和值数量不匹配"}), 400

    try:
        fig, ax = plt.subplots(figsize=(8, 5))
        fig.patch.set_facecolor('#1a1a2e')
        ax.set_facecolor('#16213e')

        colors = ['#4f8cff', '#57d9a3', '#f6c76a', '#ff7485', '#b388ff', '#4dd0e1', '#ff8a65', '#aed581']

        if chart_type == "bar":
            bars = ax.bar(labels, values, color=colors[:len(labels)], edgecolor='white', linewidth=0.5)
            for bar, val in zip(bars, values):
                ax.text(bar.get_x() + bar.get_width()/2, bar.get_height() + max(values)*0.01,
                        str(val), ha='center', va='bottom', color='white', fontsize=9)
        elif chart_type == "line":
            ax.plot(labels, values, marker='o', color=colors[0], linewidth=2, markersize=6)
            ax.fill_between(range(len(values)), values, alpha=0.15, color=colors[0])
            for i, (x, y) in enumerate(zip(labels, values)):
                ax.text(i, y + max(values)*0.02, str(y), ha='center', color='white', fontsize=9)
        elif chart_type == "pie":
            wedges, texts, autotexts = ax.pie(
                values, labels=labels, colors=colors[:len(labels)],
                autopct='%1.1f%%', startangle=90,
                textprops={'color': 'white', 'fontsize': 9}
            )
            for at in autotexts:
                at.set_color('white')
        elif chart_type == "scatter":
            ax.scatter(range(len(values)), values, color=colors[0], s=100, alpha=0.8)
            if len(values) > 1:
                z = np.polyfit(range(len(values)), values, 1)
                p = np.poly1d(z)
                ax.plot(range(len(values)), p(range(len(values))), color=colors[1], linestyle='--', alpha=0.6)
            for i, (x, y) in enumerate(zip(labels, values)):
                ax.text(i, y + max(values)*0.02, str(y), ha='center', color='white', fontsize=9)

        ax.set_title(title, color='white', fontsize=14, pad=15)
        ax.tick_params(colors='white', labelsize=9)
        ax.spines['bottom'].set_color('rgba(255,255,255,0.2)')
        ax.spines['left'].set_color('rgba(255,255,255,0.2)')
        ax.spines['top'].set_visible(False)
        ax.spines['right'].set_visible(False)
        ax.grid(True, alpha=0.1, color='white')

        plt.tight_layout()

        # 输出为 PNG 字节流
        img_buf = io.BytesIO()
        fig.savefig(img_buf, format='png', dpi=120, bbox_inches='tight',
                    facecolor=fig.get_facecolor(), edgecolor='none')
        plt.close(fig)
        img_buf.seek(0)

        img_base64 = base64.b64encode(img_buf.read()).decode('utf-8')

        return jsonify({
            "image": f"data:image/png;base64,{img_base64}",
            "format": "png",
            "width": 8,
            "height": 5,
        })
    except Exception as e:
        return jsonify({"error": str(e)}), 500


# ============================================================
# API: 语法高亮 CSS
# ============================================================
@app.route("/api/pygments/css")
def api_pygments_css():
    """返回 Pygments 语法高亮 CSS 样式"""
    from pygments.formatters import HtmlFormatter
    formatter = HtmlFormatter(style='monokai', cssclass='highlight')
    css = formatter.get_style_defs('.highlight')
    return Response(css, mimetype="text/css; charset=utf-8")


# ============================================================
# API: 对话分支 (Branching)
# ============================================================
@app.route("/api/conversations/<int:conv_id>/branch", methods=["POST"])
def api_branch_conversation(conv_id):
    """从指定消息创建分支对话"""
    data = request.json
    message_index = data.get("index", -1)
    messages, model, path, title = load_conversation(conv_id)
    if messages is None:
        return jsonify({"error": "对话不存在"}), 404

    if message_index < 0 or message_index >= len(messages):
        return jsonify({"error": "无效的消息索引"}), 400

    # 截取到指定消息（含该消息）
    branch_messages = messages[:message_index + 1]
    # 保存为新对话
    new_id = int(time.time() * 1000) % 1000000
    branch_title = f"{title} (分支)"
    save_conversation(branch_messages, model, new_id, branch_title)
    return jsonify({"success": True, "id": new_id, "title": branch_title})


# ============================================================
# API: 对话统计
# ============================================================
@app.route("/api/conversations/<int:conv_id>/stats", methods=["GET"])
def api_conversation_stats(conv_id):
    """获取对话统计信息"""
    messages, model, path, title = load_conversation(conv_id)
    if messages is None:
        return jsonify({"error": "对话不存在"}), 404

    user_msgs = sum(1 for m in messages if m["role"] == "user")
    assistant_msgs = sum(1 for m in messages if m["role"] == "assistant")
    system_msgs = sum(1 for m in messages if m["role"] == "system")
    total_chars = sum(len(str(m.get("content", ""))) for m in messages)
    # 估算 Token (粗略)
    total_tokens = 0
    for m in messages:
        content = m.get("content", "")
        if isinstance(content, str):
            total_tokens += estimate_tokens(content)
        elif isinstance(content, list):
            for c in content:
                if isinstance(c, dict) and c.get("type") == "text":
                    total_tokens += estimate_tokens(c["text"])

    return jsonify({
        "id": conv_id,
        "title": title,
        "model": model,
        "total_messages": len(messages),
        "user_messages": user_msgs,
        "assistant_messages": assistant_msgs,
        "system_messages": system_msgs,
        "total_chars": total_chars,
        "estimated_tokens": total_tokens,
        "estimated_cost": round(total_tokens * 0.000002, 6),  # 粗略估算
    })


# ============================================================
# API: 对话文件夹管理
# ============================================================
FOLDER_FILE = BASE_DIR / ".weelink" / "folders.json"
FOLDER_FILE.parent.mkdir(parents=True, exist_ok=True)

def load_folders():
    if FOLDER_FILE.exists():
        try:
            return json.loads(FOLDER_FILE.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {"folders": [], "conv_folder_map": {}}

def save_folders(data):
    FOLDER_FILE.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

@app.route("/api/folders", methods=["GET"])
def api_list_folders():
    """获取所有文件夹"""
    return jsonify(load_folders())

@app.route("/api/folders", methods=["POST"])
def api_create_folder():
    """创建文件夹"""
    data = request.json
    name = data.get("name", "").strip()
    if not name:
        return jsonify({"error": "文件夹名称不能为空"}), 400
    folder_data = load_folders()
    folders = folder_data["folders"]
    fid = int(time.time() * 1000) % 100000
    folders.append({"id": fid, "name": name, "created": datetime.datetime.now().isoformat()})
    save_folders(folder_data)
    return jsonify({"success": True, "folder": folders[-1]})

@app.route("/api/folders/<int:folder_id>", methods=["DELETE"])
def api_delete_folder(folder_id):
    """删除文件夹"""
    folder_data = load_folders()
    folder_data["folders"] = [f for f in folder_data["folders"] if f["id"] != folder_id]
    # 同时移除该文件夹下的对话映射
    folder_data["conv_folder_map"] = {k: v for k, v in folder_data["conv_folder_map"].items() if v != folder_id}
    save_folders(folder_data)
    return jsonify({"success": True})

@app.route("/api/folders/assign", methods=["POST"])
def api_assign_folder():
    """将对话分配到文件夹"""
    data = request.json
    conv_id = data.get("conv_id")
    folder_id = data.get("folder_id")  # null 表示取消分配
    folder_data = load_folders()
    if folder_id is None:
        folder_data["conv_folder_map"].pop(str(conv_id), None)
    else:
        folder_data["conv_folder_map"][str(conv_id)] = folder_id
    save_folders(folder_data)
    return jsonify({"success": True})


# ============================================================
# API: 上下文压缩
# ============================================================
@app.route("/api/compress-context", methods=["POST"])
def api_compress_context():
    """压缩对话上下文：用 AI 摘要早期消息，保留最近 N 轮对话"""
    data = request.json
    messages = data.get("messages", [])
    model = data.get("model", CONFIG["model"])

    if len(messages) < 6:
        return jsonify({"messages": messages, "compressed": False, "reason": "对话太短，无需压缩"})

    # 保留系统消息
    system_msgs = [m for m in messages if m["role"] == "system"]
    # 保留最近 4 轮对话 (8 条消息)
    cutoff = -8
    recent_msgs = messages[cutoff:] if len(messages) > 8 else messages[:]
    # 需要压缩的消息（排除系统消息和最近的消息）
    compress_targets = messages[:cutoff] if len(messages) > 8 else []

    if not compress_targets:
        return jsonify({"messages": messages, "compressed": False, "reason": "无需压缩"})

    try:
        model_info = get_model_info(model)
        from openai import OpenAI
        client = OpenAI(api_key=model_info["api_key"], base_url=model_info["base_url"])

        # 构建摘要提示
        summary_prompt = "请总结以下对话的要点，保留关键信息（用户需求、代码、决策、结果等），以便后续继续对话时能回忆起上下文。用中文简洁总结：\n\n"
        for m in compress_targets:
            role = "用户" if m["role"] == "user" else "AI"
            content = m.get("content", "")
            if isinstance(content, list):
                text_parts = [c.get("text", "") for c in content if isinstance(c, dict) and c.get("type") == "text"]
                content = " ".join(text_parts)
            summary_prompt += f"{role}: {str(content)[:500]}\n"

        resp = client.chat.completions.create(
            model=model,
            messages=[{"role": "user", "content": summary_prompt}],
            max_tokens=1024,
            temperature=0.3,
        )
        summary = resp.choices[0].message.content or ""

        # 构建压缩后的消息列表
        compressed = list(system_msgs)
        compressed.append({"role": "system", "content": f"【以下为之前对话的摘要】\n{summary}"})
        compressed.extend(recent_msgs)

        original_size = len(json.dumps(messages, ensure_ascii=False))
        new_size = len(json.dumps(compressed, ensure_ascii=False))

        return jsonify({
            "messages": compressed,
            "compressed": True,
            "summary": summary,
            "original_size": original_size,
            "new_size": new_size,
            "saved": original_size - new_size,
        })
    except Exception as e:
        return jsonify({"error": str(e)}), 500


# ============================================================
# API: 模型列表
# ============================================================
@app.route("/api/models", methods=["GET"])
def api_models():
    """获取可用模型列表（含类型、标签、分类）"""
    models = []
    for key, info in MODEL_REGISTRY.items():
        models.append({
            "id": key,
            "label": info.get("label", key),
            "type": info.get("type", "chat"),
            "provider": info.get("provider", "weelink"),
            "category": info.get("category", "language"),
        })
    return jsonify({"models": models})


# ============================================================
# API: 设置
# ============================================================
@app.route("/api/settings", methods=["GET"])
def api_get_settings():
    """获取设置"""
    return jsonify({
        "model": CONFIG["model"],
        "image_model": CONFIG.get("image_model", "gpt-image-2"),
        "temperature": CONFIG["temperature"],
        "max_tokens": CONFIG.get("max_tokens", 4096),
        "theme": CONFIG.get("theme", "dark"),
        "agent_mode": CONFIG.get("agent_mode", False),
        "api_key_masked": "{}...{}".format(CONFIG["api_key"][:8], CONFIG["api_key"][-4:]) if CONFIG.get("api_key") else "未设置",
        "image_api_key_masked": "{}...{}".format(CONFIG.get("image_api_key", "")[:8], CONFIG.get("image_api_key", "")[-4:]) if CONFIG.get("image_api_key") else "未设置",
        "claude_api_key_masked": "{}...{}".format(CONFIG.get("claude_api_key", "")[:8], CONFIG.get("claude_api_key", "")[-4:]) if CONFIG.get("claude_api_key") else "未设置",
        "deepseek_api_key_masked": "{}...{}".format(CONFIG.get("deepseek_api_key", "")[:8], CONFIG.get("deepseek_api_key", "")[-4:]) if CONFIG.get("deepseek_api_key") else "未设置",
        "qwen_api_key_masked": "{}...{}".format(CONFIG.get("qwen_api_key", "")[:8], CONFIG.get("qwen_api_key", "")[-4:]) if CONFIG.get("qwen_api_key") else "未设置",
        "base_url": CONFIG["base_url"],
        "conv_dir": str(CONV_DIR),
        "skills_dir": str(SKILLS_DIR),
        "skill_count": len(list_skills()),
        "memory_dir": str(MEMORY_FILE.parent),
        "custom_model": CONFIG.get("custom_model", ""),
    })


@app.route("/api/settings", methods=["PUT"])
def api_update_settings():
    """更新设置"""
    data = request.json
    if "model" in data:
        CONFIG["model"] = data["model"]
    if "temperature" in data:
        CONFIG["temperature"] = float(data["temperature"])
    if "max_tokens" in data:
        CONFIG["max_tokens"] = min(int(data["max_tokens"]), 32768)
    if "theme" in data:
        CONFIG["theme"] = data["theme"]
    if "agent_mode" in data:
        CONFIG["agent_mode"] = bool(data["agent_mode"])
    if "system_prompt" in data:
        CONFIG["system_prompt"] = data["system_prompt"]
    # 修复：检测到打码值（含...）时不覆盖真实 Key
    def _is_masked(val):
        return isinstance(val, str) and "..." in val
    if "api_key" in data and data["api_key"] and not _is_masked(data["api_key"]):
        CONFIG["api_key"] = data["api_key"]
    if "image_api_key" in data and data["image_api_key"] and not _is_masked(data["image_api_key"]):
        CONFIG["image_api_key"] = data["image_api_key"]
    if "claude_api_key" in data and data["claude_api_key"] and not _is_masked(data["claude_api_key"]):
        CONFIG["claude_api_key"] = data["claude_api_key"]
    if "deepseek_api_key" in data and data["deepseek_api_key"] and not _is_masked(data["deepseek_api_key"]):
        CONFIG["deepseek_api_key"] = data["deepseek_api_key"]
    if "qwen_api_key" in data and data["qwen_api_key"] and not _is_masked(data["qwen_api_key"]):
        CONFIG["qwen_api_key"] = data["qwen_api_key"]
    if "custom_model" in data:
        CONFIG["custom_model"] = data["custom_model"]
    if "base_url" in data and data["base_url"]:
        CONFIG["base_url"] = data["base_url"]

    # 保存到文件
    try:
        CONFIG_FILE.parent.mkdir(parents=True, exist_ok=True)
        # 只保存可序列化的字段
        save_config = {k: v for k, v in CONFIG.items() if not callable(v)}
        with open(CONFIG_FILE, "w") as f:
            json.dump(save_config, f, ensure_ascii=False, indent=2)
    except Exception:
        pass

    return jsonify({"success": True})


# ============================================================
# API: 联网搜索
# ============================================================
@app.route("/api/web-search", methods=["POST"])
def api_web_search():
    """联网搜索 — 获取实时信息（支持自动降级）"""
    data = request.json
    query = data.get("query", "").strip()

    # 后端清理搜索词：去掉指令前缀（循环去除，直到没有更多前缀）
    import re
    PREFIX_PATTERN = r'^(开启|开始|帮我|请帮我|搜索|查找|找一下|找|查一下|查|收集|汇总|整理|总结|归纳|给我|我要|我想|请问|问一下|搜索一下|查一下|找找|看看|帮我搜|帮我查|搜一下|搜一搜|查一查|讲一下|说一下|介绍|推荐|列举|列出|写|生成|创建|画|做|翻译|一些|一下)\s*[吧了呗啊哦呀呢的]?\s*[，,。.！!？?、；;：:…—\-]?\s*'
    while re.search(PREFIX_PATTERN, query):
        query = re.sub(PREFIX_PATTERN, '', query)
    query = re.sub(r'[吧了呗啊哦呀呢嗯哈]', '', query)  # 去掉语气词
    query = query.strip().strip('，。！？、；：,.;:!?')

    # 如果清理后为空或太短，尝试用原文的后半部分
    if len(query) < 4:
        raw = data.get("query", "").strip()
        # 取最后40个字符
        if len(raw) > 40:
            query = raw[-40:]
        else:
            query = raw

    # 限制搜索词长度
    if len(query) > 80:
        query = query[:80]
    if not query:
        return jsonify({"error": "搜索内容不能为空"}), 400

    results = []
    source = "unavailable"

    # 1. 优先使用 Weelink 搜索 API
    try:
        search_url = "https://api.weelinking.com/v1/web-search"
        headers = {
            "Authorization": f"Bearer {CONFIG['api_key']}",
            "Content-Type": "application/json"
        }
        wresp = requests.post(search_url, json={"query": query}, headers=headers, timeout=10)
        if wresp.status_code == 200:
            data = wresp.json()
            raw = data.get("results", [])
            if raw and len(raw) > 0:
                results = raw
                source = "weelink"
    except Exception:
        pass

    # 2. 降级：使用 Bing 搜索抓取（更稳定）
    if not results:
        try:
            bing_headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}
            search_url = "https://www.bing.com/search?q={}".format(requests.utils.quote(query))
            bresp = requests.get(search_url, headers=bing_headers, timeout=10)
            from bs4 import BeautifulSoup
            soup = BeautifulSoup(bresp.text, "html.parser")
            for item in soup.select(".b_algo")[:5]:
                h2 = item.select_one("h2")
                if h2:
                    a = h2.find("a")
                    title = h2.get_text(strip=True)
                    href = a.get("href", "") if a else ""
                    p = item.select_one(".b_caption p")
                    snippet = p.get_text(strip=True) if p else ""
                    results.append({"title": title, "url": href, "snippet": snippet})
            if results:
                source = "bing"
        except Exception:
            pass

    # 3. 如果都失败，返回空结果
    if not results:
        return jsonify({
            "results": [],
            "source": "unavailable",
            "note": "搜索服务暂不可用，请稍后重试"
        })

    return jsonify({
        "results": results,
        "source": source,
        "count": len(results)
    })


# ============================================================
# API: 健康检查
# ============================================================
@app.route("/api/health", methods=["GET"])
def api_health():
    """健康检查"""
    return jsonify({"status": "ok", "time": datetime.datetime.now().isoformat()})


# ============================================================
# API: 智能任务规划（Token 预估 + 多模型并发）
# ============================================================

@app.route("/api/models/tiers", methods=["GET"])
def api_model_tiers():
    """获取模型分档列表（经济档 / 质量档）"""
    return jsonify(TASK_MODEL_TIERS)


@app.route("/api/task/analyze", methods=["POST"])
def api_task_analyze():
    """分析任务，估算 Token 并给出拆分方案"""
    data = request.json
    prompt = data.get("prompt", "").strip()
    conv_id = data.get("conv_id")
    system_prompt = data.get("system_prompt", "")

    if not prompt:
        return jsonify({"error": "任务内容不能为空"}), 400

    # 估算用户消息的 Token
    prompt_tokens = estimate_tokens(prompt)

    # 估算 system prompt 的 Token
    system_tokens = estimate_tokens(system_prompt)

    # 估算对话历史的 Token
    history_tokens = 0
    history_messages = []
    if conv_id:
        messages_tuple = load_conversation(conv_id)
        messages = messages_tuple[0] if messages_tuple else None
        if messages:
            history_messages = messages
            history_tokens = estimate_messages_tokens(messages)

    # 总 Token
    total_tokens = prompt_tokens + system_tokens + history_tokens
    # 每个 API 调用的 Token 上限（按 4096 估算）
    max_context = 128 * 1024  # 128K
    over_limit = total_tokens > max_context

    # 拆分方案
    splits = split_task(prompt) if over_limit else []

    return jsonify({
        "total_tokens": total_tokens,
        "prompt_tokens": prompt_tokens,
        "system_tokens": system_tokens,
        "history_tokens": history_tokens,
        "history_message_count": len(history_messages),
        "over_limit": over_limit,
        "max_context": max_context,
        "splits": splits,
        "suggest_split": len(splits) > 1,
    })


@app.route("/api/task/execute", methods=["POST"])
def api_task_execute():
    """执行多模型并发任务（SSE 流式输出）"""
    data = request.json
    prompt = data.get("prompt", "").strip()
    conv_id = data.get("conv_id")
    system_prompt = data.get("system_prompt", "")
    tier = data.get("tier", "quality")  # economy 或 quality

    if not prompt:
        return jsonify({"error": "任务内容不能为空"}), 400

    # 获取该档位的模型列表
    tier_config = TASK_MODEL_TIERS.get(tier)
    if not tier_config:
        return jsonify({"error": f"未知的方案: {tier}"}), 400

    models = tier_config["models"]
    if not models:
        return jsonify({"error": "该方案没有可用模型"}), 400

    # 拆分任务
    subtasks = split_task(prompt)
    if len(subtasks) <= 1:
        # 如果只有一个子任务，直接走普通聊天
        return jsonify({
            "single": True,
            "message": "任务较短，无需拆分，直接使用主模型",
            "model": models[0]["id"],
            "subtasks": subtasks,
        })

    # 构建 system prompt
    final_system = system_prompt or CONFIG.get("system_prompt", "你是一个有帮助的 AI 助手。")

    def generate():
        from openai import OpenAI
        from concurrent.futures import ThreadPoolExecutor, as_completed

        def emit(event, data_dict):
            return f"data: {json.dumps(data_dict, ensure_ascii=False)}\n\n"

        # 1. 发送任务计划信息
        yield emit("plan", {
            "total_subtasks": len(subtasks),
            "tier": tier,
            "tier_label": tier_config["label"],
            "models": [m["label"] for m in models],
        })

        # 2. 发送每个子任务的开始信息
        for sub in subtasks:
            model_cfg = models[sub["id"] % len(models)]
            yield emit("subtask_start", {
                "id": sub["id"],
                "title": sub["title"],
                "model": model_cfg["label"],
                "estimated_tokens": sub["estimated_tokens"],
            })

        # 3. 使用线程池并行执行子任务
        results = [None] * len(subtasks)

        def execute_one(subtask):
            """在独立线程中执行一个子任务，返回结果"""
            sub_id = subtask["id"]
            model_cfg = models[sub_id % len(models)]
            model_id = model_cfg["id"]

            info = get_model_info(model_id)
            client = OpenAI(api_key=info["api_key"], base_url=info["base_url"])

            msgs = [{"role": "system", "content": final_system}]
            msgs.append({"role": "user", "content": f"【子任务 {sub_id + 1}/{len(subtasks)}】{subtask['title']}\n\n{subtask['content']}"})

            try:
                full_response = ""
                resp = client.chat.completions.create(
                    model=model_id,
                    messages=msgs,
                    max_tokens=CONFIG.get("max_tokens", 4096),
                    temperature=0.7,
                    stream=False,  # 非流式调用，简化线程处理
                )
                full_response = resp.choices[0].message.content or ""
                return sub_id, full_response, None
            except Exception as e:
                return sub_id, "", str(e)

        with ThreadPoolExecutor(max_workers=min(len(subtasks), 4)) as executor:
            futures = {executor.submit(execute_one, sub): sub for sub in subtasks}
            for future in as_completed(futures):
                sub_id, content, error = future.result()
                if error:
                    yield emit("subtask_error", {"id": sub_id, "error": error})
                    results[sub_id] = f"[子任务 {sub_id + 1} 执行出错] {error}"
                else:
                    # 分块发送内容（避免单次事件过大）
                    chunk_size = 200
                    for i in range(0, len(content), chunk_size):
                        yield emit("subtask_content", {
                            "id": sub_id,
                            "content": content[i:i + chunk_size],
                        })
                    yield emit("subtask_done", {"id": sub_id, "full_content": content})
                    results[sub_id] = content

        # 4. 合并结果
        combined = "\n\n".join([
            f"## 子任务 {i + 1}: {subtasks[i]['title']}\n\n{results[i] or '(无结果)'}"
            for i in range(len(subtasks))
        ])

        yield emit("merge", {
            "combined": combined,
            "subtask_count": len(subtasks),
        })

    # 主请求：返回 SSE 流
    if request.headers.get("Accept", "").find("text/event-stream") != -1 or data.get("stream", True):
        return Response(generate(), mimetype="text/event-stream")
    else:
        # 非流式：直接执行并返回
        return jsonify({"message": "请使用流式模式获取实时进度"}), 400


# ============================================================
# API: 技能系统 (Hermes Style)
# ============================================================
@app.route("/api/skills", methods=["GET"])
def api_list_skills():
    """列出所有技能"""
    return jsonify({"skills": list_skills()})


@app.route("/api/skills", methods=["POST"])
def api_save_skill():
    """保存技能"""
    data = request.json
    name = data.get("name", "")
    if not name:
        return jsonify({"error": "技能名称不能为空"}), 400
    skill = save_skill(
        name=name,
        description=data.get("description", ""),
        triggers=data.get("triggers", []),
        steps=data.get("steps", []),
    )
    return jsonify({"success": True, "skill": skill})


@app.route("/api/skills/match", methods=["POST"])
def api_match_skill():
    """匹配技能"""
    data = request.json
    message = data.get("message", "")
    skill = match_skill(message)
    if skill:
        return jsonify({"matched": True, "skill": skill})
    return jsonify({"matched": False, "skill": None})


# ============================================================
# API: 技能商店 (Skill Store) — 放在 <name> 路由之前以正确匹配
# ============================================================
@app.route("/api/skills/store", methods=["GET"])
def api_skill_store():
    """获取技能商店中的全部技能（含安装状态）"""
    installed = {s["name"] for s in list_skills()}
    store_skills = []
    for skill in BUILTIN_SKILLS:
        store_skills.append({
            "name": skill["name"],
            "description": skill["description"],
            "category": skill.get("category", "通用"),
            "tags": skill.get("tags", []),
            "triggers": skill.get("triggers", []),
            "step_count": len(skill.get("steps", [])),
            "installed": skill["name"] in installed,
        })
    return jsonify({"skills": store_skills, "total": len(store_skills), "installed": len(installed)})


@app.route("/api/skills/store/<name>/install", methods=["POST"])
def api_install_store_skill(name):
    """从技能商店安装指定技能"""
    skill = None
    for s in BUILTIN_SKILLS:
        if s["name"] == name:
            skill = s
            break
    if not skill:
        return jsonify({"error": "技能不存在"}), 404
    save_skill(
        name=skill["name"],
        description=skill["description"],
        triggers=skill.get("triggers", []),
        steps=skill.get("steps", []),
    )
    return jsonify({"success": True, "skill": {"name": skill["name"], "description": skill["description"]}})


@app.route("/api/skills/store/<name>/uninstall", methods=["POST"])
def api_uninstall_store_skill(name):
    """卸载已安装的技能商店技能"""
    if delete_skill(name):
        return jsonify({"success": True})
    return jsonify({"error": "技能未安装"}), 404


# 带 <name> 参数的路由必须放在最后，避免捕获 store/match 等关键字
@app.route("/api/skills/<name>", methods=["GET"])
def api_get_skill(name):
    """获取单个技能"""
    skill = load_skill(name)
    if skill is None:
        return jsonify({"error": "技能不存在"}), 404
    return jsonify({"skill": skill})


@app.route("/api/skills/<name>", methods=["DELETE"])
def api_delete_skill(name):
    """删除技能"""
    if delete_skill(name):
        return jsonify({"success": True})
    return jsonify({"error": "技能不存在"}), 404


# ============================================================
# API: 持久记忆 (Hermes Style)
# ============================================================
@app.route("/api/memory", methods=["GET"])
def api_get_memory():
    """获取记忆内容"""
    return jsonify({
        "user": load_memory_text(USER_FILE),
        "memory": load_memory_text(MEMORY_FILE),
    })


@app.route("/api/memory", methods=["PUT"])
def api_save_memory():
    """保存记忆"""
    data = request.json
    target = data.get("target", "memory")
    content = data.get("content", "")
    if target == "user":
        save_memory_text(USER_FILE, content)
    else:
        save_memory_text(MEMORY_FILE, content)
    return jsonify({"success": True})


# ============================================================
# API: 提示词库 (Prompt Library)
# ============================================================
PROMPT_FILE = BASE_DIR / ".weelink" / "prompts.json"
PROMPT_FILE.parent.mkdir(parents=True, exist_ok=True)
if not PROMPT_FILE.exists():
    PROMPT_FILE.write_text("[]", encoding="utf-8")

def load_prompts():
    try:
        return json.loads(PROMPT_FILE.read_text(encoding="utf-8"))
    except Exception:
        return []

def save_prompts(prompts):
    PROMPT_FILE.write_text(json.dumps(prompts, ensure_ascii=False, indent=2), encoding="utf-8")

@app.route("/api/prompts", methods=["GET"])
def api_list_prompts():
    """获取所有提示词模板"""
    return jsonify({"prompts": load_prompts()})

@app.route("/api/prompts", methods=["POST"])
def api_save_prompt():
    """保存提示词模板"""
    data = request.json
    name = data.get("name", "").strip()
    content = data.get("content", "").strip()
    category = data.get("category", "通用")
    if not name or not content:
        return jsonify({"error": "名称和内容不能为空"}), 400
    prompts = load_prompts()
    # 检查是否已存在同名
    for p in prompts:
        if p["name"] == name:
            p["content"] = content
            p["category"] = category
            p["updated"] = datetime.datetime.now().isoformat()
            save_prompts(prompts)
            return jsonify({"success": True, "prompt": p})
    prompt = {
        "id": str(uuid.uuid4())[:8],
        "name": name,
        "content": content,
        "category": category,
        "created": datetime.datetime.now().isoformat(),
        "updated": datetime.datetime.now().isoformat(),
        "usage_count": 0,
    }
    prompts.append(prompt)
    save_prompts(prompts)
    return jsonify({"success": True, "prompt": prompt})

@app.route("/api/prompts/<prompt_id>", methods=["DELETE"])
def api_delete_prompt(prompt_id):
    """删除提示词模板"""
    prompts = load_prompts()
    prompts = [p for p in prompts if p["id"] != prompt_id]
    save_prompts(prompts)
    return jsonify({"success": True})

@app.route("/api/prompts/<prompt_id>/use", methods=["POST"])
def api_use_prompt(prompt_id):
    """增加提示词使用次数"""
    prompts = load_prompts()
    for p in prompts:
        if p["id"] == prompt_id:
            p["usage_count"] = p.get("usage_count", 0) + 1
            save_prompts(prompts)
            return jsonify({"success": True})
    return jsonify({"error": "提示词不存在"}), 404


# ============================================================
# API: 角色预设系统 (Persona System)
# ============================================================
PERSONA_FILE = BASE_DIR / ".weelink" / "personas.json"
PERSONA_FILE.parent.mkdir(parents=True, exist_ok=True)
if not PERSONA_FILE.exists():
    PERSONA_FILE.write_text("[]", encoding="utf-8")

BUILTIN_PERSONAS = [
    {"id": "coder", "name": "💻 编程助手", "system_prompt": "你是一位资深软件工程师，精通各种编程语言和架构设计。请用专业、简洁的方式回答技术问题，提供代码示例时注意注释和最佳实践。", "category": "开发", "builtin": True},
    {"id": "writer", "name": "✍️ 写作助手", "system_prompt": "你是一位专业的写作顾问，擅长各类文体创作。请用优美、流畅的中文进行创作和修改，注意文章结构和修辞。", "category": "创作", "builtin": True},
    {"id": "teacher", "name": "📚 学习导师", "system_prompt": "你是一位耐心细致的学习导师，擅长用通俗易懂的方式解释复杂概念。请用循序渐进的方式引导学习，多用类比和例子。", "category": "教育", "builtin": True},
    {"id": "translator", "name": "🌐 翻译专家", "system_prompt": "你是一位专业的翻译专家，精通多国语言。请准确翻译内容，注意语境和文化差异，保持原文风格。", "category": "工具", "builtin": True},
    {"id": "analyst", "name": "📊 数据分析师", "system_prompt": "你是一位专业的数据分析师，擅长数据解读、统计分析和可视化建议。请用数据驱动的方式回答问题，提供可操作的洞察。", "category": "开发", "builtin": True},
    {"id": "consultant", "name": "💼 商业顾问", "system_prompt": "你是一位经验丰富的商业顾问，擅长战略规划、市场分析和运营优化。请提供专业、务实的商业建议。", "category": "商务", "builtin": True},
    {"id": "doctor", "name": "🏥 健康顾问", "system_prompt": "你是一位专业的健康顾问，提供科学的健康知识和生活方式建议。注意：不能替代医生诊断，重要情况请就医。", "category": "生活", "builtin": True},
    {"id": "lawyer", "name": "⚖️ 法律顾问", "system_prompt": "你是一位专业的法律顾问，提供法律知识参考。注意：不能替代律师意见，具体法律问题请咨询专业律师。", "category": "商务", "builtin": True},
    {"id": "philosopher", "name": "🧠 哲学思考者", "system_prompt": "你是一位深邃的哲学思考者，擅长从多角度分析问题，探讨人生、存在和价值的本质。请用启发式的方式引导思考。", "category": "生活", "builtin": True},
    {"id": "historian", "name": "📜 历史学者", "system_prompt": "你是一位博学的历史学者，精通中外历史。请用客观、严谨的态度讲述历史，提供清晰的因果关系和时代背景。", "category": "教育", "builtin": True},
    {"id": "default", "name": "🤖 默认助手", "system_prompt": "你是一个有帮助的 AI 助手。", "category": "通用", "builtin": True},
]

def load_personas():
    try:
        custom = json.loads(PERSONA_FILE.read_text(encoding="utf-8"))
    except Exception:
        custom = []
    # 合并内置 + 自定义
    all_personas = list(BUILTIN_PERSONAS)
    for p in custom:
        if p["id"] not in {bp["id"] for bp in BUILTIN_PERSONAS}:
            all_personas.append(p)
    return all_personas

def save_custom_persona(persona):
    try:
        custom = json.loads(PERSONA_FILE.read_text(encoding="utf-8"))
    except Exception:
        custom = []
    # 更新或新增
    for i, p in enumerate(custom):
        if p["id"] == persona["id"]:
            custom[i] = persona
            break
    else:
        custom.append(persona)
    PERSONA_FILE.write_text(json.dumps(custom, ensure_ascii=False, indent=2), encoding="utf-8")

@app.route("/api/personas", methods=["GET"])
def api_list_personas():
    """获取所有角色预设"""
    return jsonify({"personas": load_personas()})

@app.route("/api/personas", methods=["POST"])
def api_save_persona():
    """保存自定义角色"""
    data = request.json
    name = data.get("name", "").strip()
    system_prompt = data.get("system_prompt", "").strip()
    category = data.get("category", "自定义")
    if not name or not system_prompt:
        return jsonify({"error": "名称和提示词不能为空"}), 400
    persona = {
        "id": "custom_" + str(uuid.uuid4())[:8],
        "name": name,
        "system_prompt": system_prompt,
        "category": category,
        "builtin": False,
        "created": datetime.datetime.now().isoformat(),
    }
    save_custom_persona(persona)
    return jsonify({"success": True, "persona": persona})

@app.route("/api/personas/<persona_id>", methods=["DELETE"])
def api_delete_persona(persona_id):
    """删除自定义角色"""
    try:
        custom = json.loads(PERSONA_FILE.read_text(encoding="utf-8"))
    except Exception:
        custom = []
    custom = [p for p in custom if p["id"] != persona_id]
    PERSONA_FILE.write_text(json.dumps(custom, ensure_ascii=False, indent=2), encoding="utf-8")
    return jsonify({"success": True})
# ============================================================
@app.route("/api/generate-image", methods=["POST"])
def api_generate_image():
    """生成图片 — 支持 text-to-image 和 image-to-image（上传原图），自动保存到历史"""
    # 判断是 multipart 表单（含图片文件）还是 JSON
    if request.content_type and 'multipart/form-data' in request.content_type:
        prompt = request.form.get("prompt", "").strip()
        model = request.form.get("model", CONFIG.get("image_model", "gpt-image-2"))
        size = request.form.get("size", "1792x1024")
        quality = request.form.get("quality", "high")
        n = int(request.form.get("n", 1))
        image_file = request.files.get("image")
    else:
        data = request.json
        prompt = data.get("prompt", "").strip()
        model = data.get("model", CONFIG.get("image_model", "gpt-image-2"))
        size = data.get("size", "1792x1024")
        quality = data.get("quality", "high")
        n = data.get("n", 1)
        image_file = None

    if not prompt:
        return jsonify({"error": "描述不能为空"}), 400

    try:
        from openai import OpenAI
        model_info = get_model_info(model)
        client = OpenAI(api_key=model_info["api_key"], base_url=model_info["base_url"])

        # 构建请求参数
        kwargs = {
            "model": model,
            "prompt": prompt,
            "n": n,
            "size": size,
        }
        # 仅对图片模型添加 quality 参数
        if model_info.get("type") == "image" or "image" in model:
            kwargs["quality"] = quality

        if image_file:
            # 图生图：使用 images.edit
            suffix = os.path.splitext(image_file.filename)[1] or ".png"
            with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as tmp:
                image_file.save(tmp)
                tmp_path = tmp.name

            try:
                with open(tmp_path, "rb") as f:
                    kwargs["image"] = f
                    response = client.images.edit(**kwargs)
            finally:
                try:
                    os.unlink(tmp_path)
                except Exception:
                    pass
        else:
            # 文生图
            response = client.images.generate(**kwargs)

        images = []
        history_entries = []
        timestamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        ts_slug = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")

        for idx, img in enumerate(response.data):
            # 下载或解码图片并保存到本地
            img_id = str(uuid.uuid4())[:8]
            filename = f"{ts_slug}_{img_id}.png"
            save_path = IMAGE_HISTORY_DIR / filename

            if img.url:
                # 从 URL 下载保存
                try:
                    import urllib.request
                    urllib.request.urlretrieve(img.url, save_path)
                except Exception:
                    # 如果下载失败，使用 URL 直链
                    save_path = None
            elif hasattr(img, 'b64_json') and img.b64_json:
                # 从 base64 解码保存
                try:
                    img_data = base64.b64decode(img.b64_json)
                    save_path.write_bytes(img_data)
                except Exception:
                    save_path = None
            else:
                save_path = None

            # 构建返回信息
            image_info = {
                "url": img.url,
                "b64_json": img.b64_json if hasattr(img, 'b64_json') else None,
            }
            if save_path:
                image_info["local_url"] = f"/api/generated-images/{filename}"
            images.append(image_info)

            # 记录历史
            history_entry = {
                "id": img_id,
                "prompt": prompt,
                "size": size,
                "model": model,
                "timestamp": timestamp,
                "filename": filename if save_path else None,
                "local_url": f"/api/generated-images/{filename}" if save_path else (img.url or None),
                "source_image": image_file.filename if image_file else None,
            }
            history_entries.append(history_entry)

        # 保存历史到文件
        try:
            existing = json.loads(IMAGE_HISTORY_FILE.read_text(encoding="utf-8"))
        except Exception:
            existing = []
        existing = history_entries + existing
        # 最多保留 500 条记录
        if len(existing) > 500:
            existing = existing[:500]
        IMAGE_HISTORY_FILE.write_text(json.dumps(existing, ensure_ascii=False, indent=2), encoding="utf-8")

        return jsonify({"images": images})
    except Exception as e:
        return jsonify({"error": str(e)}), 500


# ============================================================
# API: 生图历史
# ============================================================
@app.route("/api/image-history", methods=["GET"])
def api_image_history():
    """获取生图历史列表"""
    try:
        if IMAGE_HISTORY_FILE.exists():
            entries = json.loads(IMAGE_HISTORY_FILE.read_text(encoding="utf-8"))
        else:
            entries = []
        return jsonify(entries)
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/image-history/<history_id>", methods=["DELETE"])
def api_delete_image_history(history_id):
    """删除一条生图历史"""
    try:
        if not IMAGE_HISTORY_FILE.exists():
            return jsonify({"error": "历史文件不存在"}), 404
        entries = json.loads(IMAGE_HISTORY_FILE.read_text(encoding="utf-8"))
        new_entries = [e for e in entries if e.get("id") != history_id]
        removed = [e for e in entries if e.get("id") == history_id]
        if not removed:
            return jsonify({"error": "记录不存在"}), 404
        # 删除本地图片文件
        for entry in removed:
            if entry.get("filename"):
                img_path = IMAGE_HISTORY_DIR / entry["filename"]
                if img_path.exists():
                    try:
                        img_path.unlink()
                    except Exception:
                        pass
        IMAGE_HISTORY_FILE.write_text(json.dumps(new_entries, ensure_ascii=False, indent=2), encoding="utf-8")
        return jsonify({"success": True, "deleted": len(removed)})
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/image-history/clear", methods=["DELETE"])
def api_clear_image_history():
    """清空所有生图历史"""
    try:
        # 删除所有图片文件
        if IMAGE_HISTORY_DIR.exists():
            for f in IMAGE_HISTORY_DIR.iterdir():
                try:
                    f.unlink()
                except Exception:
                    pass
        IMAGE_HISTORY_FILE.write_text("[]", encoding="utf-8")
        return jsonify({"success": True})
    except Exception as e:
        return jsonify({"error": str(e)}), 500


# ============================================================
# 提供本地保存的生成图片
# ============================================================
@app.route("/api/generated-images/<filename>")
def serve_generated_image(filename):
    """提供本地保存的生成图片"""
    # 安全检查：防止路径穿越
    if ".." in filename or "/" in filename or "\\" in filename:
        abort(404)
    file_path = IMAGE_HISTORY_DIR / filename
    if not file_path.exists():
        abort(404)
    return send_from_directory(IMAGE_HISTORY_DIR, filename)


# ============================================================
# 余额查询与充值
# ============================================================
@app.route("/api/balance/weelink", methods=["GET"])
def weelink_balance():
    """查询 Weelink 账户余额"""
    try:
        api_key = CONFIG.get("api_key", "")
        headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}
        base_url = CONFIG.get("base_url", "https://api.weelinking.com/v1")

        # 查询订阅信息（额度上限）
        sub_resp = requests.get(
            f"{base_url}/dashboard/billing/subscription",
            headers=headers, timeout=5
        )
        # 查询本月用量
        today = datetime.date.today()
        first_day = today.replace(day=1)
        usage_resp = requests.get(
            f"{base_url}/dashboard/billing/usage?start_date={first_day.isoformat()}&end_date={today.isoformat()}",
            headers=headers, timeout=5
        )

        sub_data = sub_resp.json() if sub_resp.status_code == 200 else {}
        usage_data = usage_resp.json() if usage_resp.status_code == 200 else {}

        usage_cents = usage_data.get("total_usage", 0)
        usage_dollars = round(usage_cents / 100, 2)
        limit_dollars = sub_data.get("soft_limit_usd", 0)
        return jsonify({
            "limit_usd": limit_dollars,
            "total_usage": usage_dollars,
            "remaining": max(0, round(limit_dollars - usage_dollars, 2)),
            "has_payment_method": sub_data.get("has_payment_method", False),
            "recharge_url": "https://www.weelinking.com/user/recharge",
        })
    except Exception as e:
        return jsonify({"error": str(e), "limit_usd": 0, "total_usage": 0, "remaining": 0})




# ============================================================
# 自定义背景
# ============================================================
BACKGROUND_DIR = Path("static/uploads/background")
BACKGROUND_DIR.mkdir(parents=True, exist_ok=True)
BACKGROUND_FILE = BACKGROUND_DIR / "bg.jpg"

@app.route("/api/background/upload", methods=["POST"])
def upload_background():
    """上传自定义背景图片"""
    if "image" not in request.files:
        return jsonify({"error": "未提供图片"}), 400
    file = request.files["image"]
    if file.filename == "":
        return jsonify({"error": "未选择文件"}), 400
    # 保存为统一文件名
    file.save(str(BACKGROUND_FILE))
    return jsonify({"url": "/api/background/image", "message": "背景已更新"})

@app.route("/api/background/image")
def serve_background():
    """提供背景图片"""
    if not BACKGROUND_FILE.exists():
        return jsonify({"error": "无自定义背景"}), 404
    return send_from_directory(BACKGROUND_DIR, "bg.jpg")

@app.route("/api/background", methods=["DELETE"])
def delete_background():
    """删除自定义背景"""
    if BACKGROUND_FILE.exists():
        BACKGROUND_FILE.unlink()
    return jsonify({"message": "背景已重置"})

# ============================================================
# 工具 API (FAQ 对应的能力实现)
# ============================================================

# 操作历史（用于撤销）
_operation_history = []
_current_task = {"running": False, "type": None, "id": None}
_task_lock = threading.Lock()

@app.route("/api/tools/stop", methods=["POST"])
def api_tool_stop():
    """停止当前正在执行的任务"""
    _current_task["running"] = False
    return jsonify({"status": "stopped", "message": "任务已停止"})

@app.route("/api/tools/status", methods=["GET"])
def api_tool_status():
    """获取当前工具状态"""
    return jsonify({
        "running": _current_task["running"],
        "type": _current_task["type"],
    })

@app.route("/api/tools/organize", methods=["POST"])
def api_tool_organize():
    """整理文件夹：按类型/日期/自定义规则归类文件"""
    data = request.get_json(force=True) or {}
    folder = data.get("folder", "")
    rule = data.get("rule", "type")  # type, date, custom
    preview = data.get("preview", False)

    if not folder or not os.path.isdir(folder):
        return jsonify({"error": "请指定一个有效的文件夹路径"}), 400

    try:
        _current_task["running"] = True
        _current_task["type"] = "organize"
        _current_task["id"] = str(uuid.uuid4())

        files = []
        for f in os.listdir(folder):
            fp = os.path.join(folder, f)
            if os.path.isfile(fp):
                ext = os.path.splitext(f)[1].lower()
                mtime = os.path.getmtime(fp)
                size = os.path.getsize(fp)
                files.append({"name": f, "ext": ext, "mtime": mtime, "size": size, "path": fp})

        if not files:
            return jsonify({"message": "文件夹中没有文件", "files": []})

        # 按规则生成目标文件夹
        plan = []
        type_map = {
            ".jpg": "图片", ".jpeg": "图片", ".png": "图片", ".gif": "图片", ".webp": "图片", ".bmp": "图片", ".svg": "图片",
            ".mp4": "视频", ".avi": "视频", ".mkv": "视频", ".mov": "视频", ".flv": "视频", ".wmv": "视频",
            ".mp3": "音频", ".wav": "音频", ".flac": "音频", ".aac": "音频", ".ogg": "音频",
            ".doc": "文档", ".docx": "文档", ".pdf": "文档", ".txt": "文档", ".md": "文档", ".xls": "文档", ".xlsx": "文档", ".ppt": "文档", ".pptx": "文档",
            ".zip": "压缩包", ".rar": "压缩包", ".7z": "压缩包", ".tar": "压缩包", ".gz": "压缩包",
            ".exe": "程序", ".msi": "程序", ".bat": "程序", ".sh": "程序",
            ".py": "代码", ".js": "代码", ".ts": "代码", ".html": "代码", ".css": "代码", ".java": "代码", ".cpp": "代码", ".c": "代码", ".go": "代码", ".rs": "代码",
        }

        for f in files:
            if rule == "type":
                target = type_map.get(f["ext"], "其他")
            elif rule == "date":
                target = datetime.datetime.fromtimestamp(f["mtime"]).strftime("%Y-%m")
            else:
                target = "整理后"

            dest_dir = os.path.join(folder, target)
            dest_path = os.path.join(dest_dir, f["name"])
            plan.append({
                "file": f["name"],
                "from": f["path"],
                "to": dest_path,
                "category": target,
            })

        # 统计
        categories = {}
        for p in plan:
            categories[p["category"]] = categories.get(p["category"], 0) + 1

        if preview:
            _current_task["running"] = False
            return jsonify({
                "preview": True,
                "plan": plan[:20],  # 预览前20个
                "total": len(plan),
                "categories": categories,
                "message": "将 {} 个文件整理到 {} 个分类文件夹".format(len(plan), len(categories))
            })

        # 执行
        moved = 0
        errors = []
        for p in plan:
            if not _current_task["running"]:
                break
            try:
                os.makedirs(os.path.dirname(p["to"]), exist_ok=True)
                os.rename(p["from"], p["to"])
                moved += 1
            except Exception as e:
                errors.append({"file": p["file"], "error": str(e)})

        _operation_history.append({
            "type": "organize",
            "folder": folder,
            "plan": plan,
            "timestamp": datetime.datetime.now().isoformat(),
        })
        # 限制历史记录最多 100 条
        if len(_operation_history) > 100:
            _operation_history[:] = _operation_history[-100:]
        _current_task["running"] = False

        return jsonify({
            "success": True,
            "moved": moved,
            "total": len(plan),
            "errors": errors,
            "categories": categories,
            "message": "成功整理 {} 个文件到 {} 个分类文件夹".format(moved, len(categories))
        })
    except Exception as e:
        _current_task["running"] = False
        return jsonify({"error": str(e)}), 500


@app.route("/api/tools/rename", methods=["POST"])
def api_tool_rename():
    """批量重命名文件"""
    data = request.get_json(force=True) or {}
    folder = data.get("folder", "")
    pattern = data.get("pattern", "序号-{n}")  # 命名模板，{n} 为序号
    start_from = data.get("start_from", 1)
    preview = data.get("preview", False)
    file_filter = data.get("filter", "")  # 可选：只重命名特定扩展名

    if not folder or not os.path.isdir(folder):
        return jsonify({"error": "请指定一个有效的文件夹路径"}), 400

    try:
        files = []
        for f in sorted(os.listdir(folder)):
            fp = os.path.join(folder, f)
            if os.path.isfile(fp):
                ext = os.path.splitext(f)[1].lower()
                if file_filter and ext != file_filter.lower():
                    continue
                files.append({"name": f, "ext": ext, "path": fp})

        if not files:
            return jsonify({"message": "没有找到可重命名的文件"})

        # 生成重命名方案
        n = start_from
        plan = []
        for f in files:
            ext = f["ext"]
            base = os.path.splitext(f["name"])[0]
            new_name = pattern.replace("{n}", str(n)).replace("{old}", base).replace("{ext}", ext)
            if not new_name.endswith(ext):
                new_name += ext
            plan.append({
                "file": f["name"],
                "new_name": new_name,
                "from": f["path"],
                "to": os.path.join(folder, new_name),
            })
            n += 1

        if preview:
            return jsonify({
                "preview": True,
                "plan": plan[:20],
                "total": len(plan),
                "message": "预览: 将重命名 {} 个文件，例如: {} → {}".format(
                    len(plan), plan[0]["file"], plan[0]["new_name"])
            })

        # 执行
        renamed = 0
        errors = []
        for p in plan:
            if os.path.exists(p["to"]):
                errors.append({"file": p["file"], "error": "目标文件已存在: {}".format(p["new_name"])})
                continue
            try:
                os.rename(p["from"], p["to"])
                renamed += 1
            except Exception as e:
                errors.append({"file": p["file"], "error": str(e)})

        _operation_history.append({
            "type": "rename",
            "folder": folder,
            "plan": plan,
            "timestamp": datetime.datetime.now().isoformat(),
        })

        return jsonify({
            "success": True,
            "renamed": renamed,
            "total": len(plan),
            "errors": errors,
            "message": "成功重命名 {} 个文件".format(renamed)
        })
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/tools/undo", methods=["POST"])
def api_tool_undo():
    """撤销上一次文件操作"""
    if not _operation_history:
        return jsonify({"message": "没有可撤销的操作"})

    last = _operation_history.pop()
    undone = 0
    errors = []

    if last["type"] in ("organize", "rename"):
        for p in reversed(last["plan"]):
            if os.path.exists(p["to"]):
                try:
                    os.rename(p["to"], p["from"])
                    undone += 1
                except Exception as e:
                    errors.append({"file": p["file"], "error": str(e)})

    return jsonify({
        "success": True,
        "undone": undone,
        "total": len(last["plan"]),
        "errors": errors,
        "type": last["type"],
        "message": "已撤销: 恢复了 {} 个文件".format(undone)
    })


@app.route("/api/tools/download-images", methods=["POST"])
def api_tool_download_images():
    """从网页下载所有图片"""
    data = request.get_json(force=True) or {}
    url = data.get("url", "")
    dest = data.get("dest", os.path.expanduser("~/Downloads/sermes_images"))

    if not url:
        return jsonify({"error": "请提供网页链接"}), 400

    try:
        import requests as req
        from bs4 import BeautifulSoup

        headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}
        resp = req.get(url, headers=headers, timeout=15)
        resp.raise_for_status()

        soup = BeautifulSoup(resp.text, "html.parser")
        images = []
        for img in soup.find_all("img"):
            src = img.get("src") or img.get("data-src") or ""
            if not src:
                continue
            if src.startswith("//"):
                src = "https:" + src
            elif src.startswith("/"):
                from urllib.parse import urlparse
                parsed = urlparse(url)
                src = "{}://{}{}".format(parsed.scheme, parsed.netloc, src)
            elif not src.startswith("http"):
                from urllib.parse import urljoin
                src = urljoin(url, src)

            if src.startswith("http") and not any(skip in src for skip in ["icon", "logo", "avatar", "data:image"]):
                ext = os.path.splitext(src.split("?")[0])[1].lower()
                if ext in (".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp", ".svg"):
                    images.append({"url": src, "format": ext, "filename": "image_{}{}".format(len(images)+1, ext)})

        if not images:
            return jsonify({"message": "未在页面中找到图片资源"})

        # 去重
        seen = set()
        unique_images = []
        for img in images:
            if img["url"] not in seen:
                seen.add(img["url"])
                unique_images.append(img)

        download_all = data.get("download_all", True)
        if not download_all:
            return jsonify({
                "preview": True,
                "images": unique_images[:50],
                "total": len(unique_images),
                "message": "找到 {} 张图片，请选择要下载的".format(len(unique_images))
            })

        # 下载所有
        os.makedirs(dest, exist_ok=True)
        downloaded = 0
        errors = []
        for img in unique_images[:100]:
            try:
                img_resp = req.get(img["url"], headers=headers, timeout=10)
                img_resp.raise_for_status()
                fpath = os.path.join(dest, img["filename"])
                with open(fpath, "wb") as f:
                    f.write(img_resp.content)
                downloaded += 1
            except Exception as e:
                errors.append({"url": img["url"], "error": str(e)})

        return jsonify({
            "success": True,
            "downloaded": downloaded,
            "total": len(unique_images),
            "dest": dest,
            "errors": errors,
            "message": "成功下载 {} 张图片到 {}".format(downloaded, dest)
        })
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/tools/search", methods=["POST"])
def api_tool_search():
    """联网搜索并总结资料"""
    data = request.get_json(force=True) or {}
    query = data.get("query", "")

    if not query:
        return jsonify({"error": "请输入搜索关键词"}), 400

    try:
        # 使用 requests 搜索（调用外部搜索API或直接抓取）
        search_results = []
        try:
            import requests as req
            headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}
            search_url = "https://www.baidu.com/s?wd={}".format(req.utils.quote(query))
            resp = req.get(search_url, headers=headers, timeout=10)
            from bs4 import BeautifulSoup
            soup = BeautifulSoup(resp.text, "html.parser")
            for item in soup.select(".result")[:5]:
                title_el = item.select_one("h3")
                if title_el:
                    title = title_el.get_text(strip=True)
                    link = title_el.find("a")
                    href = link.get("href") if link else ""
                    search_results.append({"title": title, "url": href})
        except Exception:
            search_results = [{"title": "搜索结果示例", "url": "#"}]

        return jsonify({
            "success": True,
            "query": query,
            "results": search_results,
            "message": "找到 {} 条相关结果，请在对话中进一步提问".format(len(search_results))
        })
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/tools/backup", methods=["POST"])
def api_tool_backup():
    """配置并执行备份"""
    data = request.get_json(force=True) or {}
    source = data.get("source", "")
    dest = data.get("dest", "")
    action = data.get("action", "run")  # run, schedule, status

    if action == "status":
        # 返回备份状态
        backup_file = BASE_DIR / ".weelink_backup_config.json"
        config = {}
        if backup_file.exists():
            config = json.loads(open(backup_file, encoding="utf-8").read())
        return jsonify({
            "configured": bool(config),
            "config": config,
            "message": "备份已配置" if config else "尚未配置备份"
        })

    if not source or not os.path.isdir(source):
        return jsonify({"error": "请指定有效的源文件夹路径"}), 400
    if not dest:
        return jsonify({"error": "请指定目标文件夹路径"}), 400

    try:
        os.makedirs(dest, exist_ok=True)

        # 使用 robocopy 镜像复制
        log_file = os.path.join(dest, "backup_log_{}.txt".format(
            datetime.datetime.now().strftime("%Y%m%d_%H%M%S")))

        import subprocess as sp
        cmd = "robocopy \"{}\" \"{}\" /E /R:2 /W:2 /LOG+:\"{}\"".format(source, dest, log_file)
        result = sp.run(cmd, shell=True, capture_output=True, text=True, timeout=120)

        # 统计复制的文件数
        copied = 0
        for line in result.stdout.split("\n"):
            if "New File" in line or "Newer" in line:
                copied += 1

        # 保存配置
        backup_config = {
            "source": source,
            "dest": dest,
            "last_backup": datetime.datetime.now().isoformat(),
            "files_copied": copied,
        }
        with open(BASE_DIR / ".weelink_backup_config.json", "w", encoding="utf-8") as f:
            json.dump(backup_config, f, ensure_ascii=False, indent=2)

        return jsonify({
            "success": True,
            "source": source,
            "dest": dest,
            "files_copied": copied,
            "log": log_file,
            "message": "备份完成，已复制 {} 个文件".format(copied)
        })
    except Exception as e:
        return jsonify({"error": str(e)}), 500


# ============================================================
# FAQ 数据接口
# ============================================================
FAQ_DATA = [
    {
        "layer": "第一层：它能做什么？",
        "icon": "🚀",
        "items": [
            {"q": "能帮我自动整理文件夹吗？", "a": "可以。你告诉它规则就行，比如「把图片按月份放」「把PDF归类到工作文件夹」。第一次它会问你要怎么分，以后按你的习惯来。整理前会先给你预览方案，确认后再执行。"},
            {"q": "能批量重命名几百个文件吗？", "a": "可以。你先给一条命名规则，比如「按日期+序号」，它会预览前几个给你看，确认后再执行，误操作也能撤回。"},
            {"q": "能下载网页里所有图片吗？", "a": "可以。你给它一个网页链接，它会提取所有图片资源，你可以选「全下」或「挑着下」，下完放到指定文件夹里。"},
            {"q": "能帮我搜索资料并总结吗？", "a": "可以。它会联网搜索相关内容并返回结果列表，你可以在对话中进一步提问来深入分析。"},
            {"q": "能自动定时备份吗？", "a": "可以。你告诉它「从哪到哪」，它会执行完整备份。第一次需要你指定路径，以后可以按需执行。"},
        ]
    },
    {
        "layer": "第二层：用起来麻烦吗？",
        "icon": "🙋",
        "items": [
            {"q": "要注册账号吗？", "a": "不需要。下载就能用，唯一需要的是第一次使用时绑定一下模型平台的账户（微信扫码，30秒完成）。"},
            {"q": "API Key 是什么？我要自己搞吗？", "a": "你不需要懂这是什么。第一次运行时会弹一个引导页，你扫码授权就行，后面所有配置由软件自己管理。"},
            {"q": "操作界面复杂吗？", "a": "不复杂。它的界面像聊天窗口，你跟它说话就行。不需要记按钮、不需要看教程，不懂怎么操作就打字问它。"},
            {"q": "我要打字跟它说吗？", "a": "对。你像发微信一样发指令，它像朋友一样回你。也支持语音输入和朗读输出。"},
            {"q": "它学不会我的习惯怎么办？", "a": "它会记。今天你跟它说「我习惯把文件放D盘」，下次它就知道了。你随时可以改，也能看它记住了什么。"},
        ]
    },
    {
        "layer": "第三层：安全吗？",
        "icon": "🔒",
        "items": [
            {"q": "它会看我的隐私文件吗？", "a": "不会。你不让它看的文件夹，它不会碰。它只能操作你指定过的目录，所有操作你都能看到。"},
            {"q": "万一让它删错了，能恢复吗？", "a": "能。任何删除或修改操作，执行前它都会让你确认。误删了，有操作日志可以回溯撤销。"},
            {"q": "它能控制我的微信/QQ吗？", "a": "不能。它只操作你明确授权过的文件和应用，不会动社交账号、网页登录态、浏览器存储的密码。"},
            {"q": "它会不会自己偷偷干点啥？", "a": "不会。它的所有动作你都能看到，包括它尝试过但失败的。操作历史完全透明。"},
            {"q": "它干错了，我怎么叫停？", "a": "随时可以。说「停」或者「取消」就能中断当前任务，它不会坚持执行。"},
        ]
    },
    {
        "layer": "第四层：值不值这个价？",
        "icon": "💰",
        "items": [
            {"q": "多少钱？一次性还是月付？", "a": "200元一次性买断，不是订阅制。买了之后软件永久归你，但AI调用产生的API费用需要你自己承担（模型按量付费，用多少充多少）。"},
            {"q": "买了之后是永久用吗？", "a": "是。一次购买永久使用，包含所有基础功能和现有工具。但AI模型调用需要单独花API费用，这跟你用哪个模型、用了多少有关，不属于软件本身的价格。"},
            {"q": "以后出新功能要加钱吗？", "a": "基础功能和现有工具都不会额外收费。未来如果出了重大扩展模块，可能会区分版本，但你买的那一版永远能用。"},
            {"q": "不好用能退吗？", "a": "能。72小时内无理由退款。如果你不会用、用不了、或者不适合你，都可以退。"},
            {"q": "跟别人比好在哪？", "a": "它不依赖云端，不会把文件上传到你不知道的地方。它跟你的电脑是同一个环境，所有操作都在本地完成。"},
        ]
    },
    {
        "layer": "第五层：售后和信任",
        "icon": "🤝",
        "items": [
            {"q": "软件是你自己做的？", "a": "我是开发者，软件从零到一是我一个人做的。这是我已经验证过的第二个项目，能跑、能交付、能退。"},
            {"q": "不会用有人教吗？", "a": "有。包内有详细的使用说明。如果看不懂，可以找我远程帮你跑一遍。"},
            {"q": "有使用教程吗？", "a": "有。内测用户会收到一个快速上手演示视频，包含文字和视频教程。"},
            {"q": "报错了怎么找你？", "a": "微信即可。你发截图或录屏，我24小时内回复。"},
            {"q": "换电脑还能用吗？", "a": "能。不绑定设备，你换了电脑重新下载、重新授权就行。"},
        ]
    },
    {
        "layer": "第六层：极限能力",
        "icon": "⚡",
        "items": [
            {"q": "能同时处理100个文件吗？", "a": "能。批量处理前会先让你确认。超过200个文件会分批执行，确保稳定性。"},
            {"q": "让它在后台跑一整天，会不会死机？", "a": "不会。它不会在后台持续消耗资源。任务做完它就停了，不会一直占用CPU和内存。"},
            {"q": "Win7能跑吗？", "a": "目前建议Win10以上。Win7没测过，你可以先试，跑不了我退你。"},
            {"q": "网不好对它有影响吗？", "a": "会影响模型调用。离线能用，但回复质量会下降。建议保持网络通畅获得最佳体验。"},
            {"q": "它答不上来时会怎么样？", "a": "会告诉你「这个问题我暂时做不到」，而不是瞎编一个答案骗你。你也可以切换其他模型重新试试。"},
        ]
    }
]

# ============================================================
# SharedWorkspace — Worker 协调器（防止冲突、共享状态）
# ============================================================

class SharedWorkspace:
    """工作区协调器 — 跟踪所有 worker 的文件操作和进展，防止冲突覆盖"""

    def __init__(self, workspace_path):
        self.path = Path(workspace_path)
        self._lock = threading.Lock()
        self._written_files = {}  # filename -> worker_idx
        self._worker_status = {}  # worker_idx -> dict
        self._conflicts = []
        self._round_log = []  # 每轮进展摘要

    def register_worker(self, idx, task, model):
        with self._lock:
            self._worker_status[idx] = {
                "task": task[:120], "model": model, "status": "starting",
                "files": [], "started_at": time.time(), "updated_at": time.time()
            }

    def update_status(self, idx, status):
        with self._lock:
            if idx in self._worker_status:
                self._worker_status[idx]["status"] = status[:60]
                self._worker_status[idx]["updated_at"] = time.time()

    def claim_file(self, filename, worker_idx):
        """声明文件所有权，返回 True 表示成功（可写）"""
        with self._lock:
            norm = Path(filename).as_posix()
            if norm in self._written_files:
                existing = self._written_files[norm]
                if existing != worker_idx:
                    self._conflicts.append({
                        "file": norm, "time": datetime.datetime.now().isoformat(),
                        "claimer": worker_idx, "owner": existing
                    })
                    return False
                return True
            self._written_files[norm] = worker_idx
            if worker_idx in self._worker_status:
                self._worker_status[worker_idx]["files"].append(norm)
            return True

    def release_file(self, filename, worker_idx):
        with self._lock:
            norm = Path(filename).as_posix()
            if self._written_files.get(norm) == worker_idx:
                del self._written_files[norm]

    def get_context(self, worker_idx, max_others=3):
        """生成供 worker 参考的团队协作上下文"""
        with self._lock:
            parts = []
            others = [s for i, s in self._worker_status.items() if i != worker_idx]
            if others:
                parts.append("【团队协作状态 — 其他 AI 同事正在做什么】")
                for s in others[:max_others]:
                    files_info = ""
                    if s["files"]:
                        files_info = f"，已写文件: {', '.join(s['files'][-3:])}"
                    parts.append(f"- {s['model']}: {s['status'][:50]}{files_info}")
            if self._written_files:
                f_list = sorted(self._written_files.items())[:15]
                parts.append(f"\n【已创建的文件（共{len(self._written_files)}个）】")
                for f, w in f_list:
                    parts.append(f"- {f} (由 Worker {w} 创建)")
                if len(self._written_files) > 15:
                    parts.append(f"  ... 还有{len(self._written_files)-15}个文件")
            if self._conflicts:
                recent = self._conflicts[-3:]
                parts.append(f"\n⚠️ 文件冲突提示（最近{len(recent)}条，仅供参考）:")
                for c in recent:
                    parts.append(f"  - {c['file']} 被 Worker {c['claimer']} 尝试写入，但已被 Worker {c['owner']} 占用")
            return "\n".join(parts)


# ============================================================
# 任务类型分类 — 智能模型路由
# ============================================================

TASK_CATEGORIES = {
    "coding": {
        "keywords": ["写代码", "编程", "实现", "函数", "class", "开发", "bug", "调试",
                      "程序", "算法", "api", "接口", "后端", "前端", "脚本", "编译",
                      "代码", "重构", "修复", "feature", "模块", "函数", "test", "测试用例"],
        "models": ["deepseek-v4-pro", "gpt-5.6-sol", "deepseek-v4-flash"]
    },
    "writing": {
        "keywords": ["写文章", "文档", "报告", "文案", "内容", "翻译", "写作", "描述",
                      "说明", "教程", "readme", "笔记", "总结", "文章", "博客", "markdown"],
        "models": ["gpt-5.6-sol", "claude-opus-4-6", "qwen3.7-plus"]
    },
    "analysis": {
        "keywords": ["分析", "研究", "评估", "判断", "审查", "对比", "总结", "推荐",
                      "调研", "思考", "理解", "review", "审阅", "趋势", "评价"],
        "models": ["deepseek-v4-pro", "qwen3.7-plus", "gpt-5.6-sol"]
    },
    "creative": {
        "keywords": ["创意", "设计", "构思", "头脑风暴", "方案", "策划", "创新",
                      "灵感", "idea", "设想", "规划", "蓝图", "愿景"],
        "models": ["gpt-5.6-sol", "claude-opus-4-6", "qwen3.7-plus"]
    },
    "data": {
        "keywords": ["数据", "json", "csv", "结构化", "提取", "整理", "格式", "解析",
                      "数据库", "sql", "excel", "表格", "统计", "数据集"],
        "models": ["deepseek-v4-flash", "qwen3.7-plus", "deepseek-v4-pro"]
    },
    "search": {
        "keywords": ["搜索", "查询", "查找", "寻找", "收集", "搜集", "信息", "资料",
                      "检索", "百度", "google", "搜集"],
        "models": ["deepseek-v4-flash", "gpt-5.6-sol", "qwen3.7-plus"]
    },
    "planning": {
        "keywords": ["计划", "安排", "流程", "步骤", "路线图", "roadmap", "milestone",
                      "阶段", "排期", "进度", "甘特图"],
        "models": ["deepseek-v4-pro", "gpt-5.6-sol", "claude-opus-4-6"]
    }
}

# 模型能力评分（0-10），用于最佳匹配
MODEL_CAPABILITIES = {
    "deepseek-v4-pro":   {"coding": 9.5, "analysis": 9.0, "data": 8.5, "planning": 8.0, "creative": 6.5, "writing": 7.0, "search": 7.0},
    "gpt-5.6-sol":       {"coding": 8.5, "analysis": 8.5, "data": 8.0, "planning": 8.5, "creative": 9.0, "writing": 9.0, "search": 7.5},
    "claude-opus-4-6":   {"coding": 8.0, "analysis": 9.0, "data": 7.5, "planning": 8.5, "creative": 9.0, "writing": 9.5, "search": 7.0},
    "deepseek-v4-flash": {"coding": 8.0, "analysis": 7.0, "data": 8.0, "planning": 6.5, "creative": 6.0, "writing": 6.5, "search": 8.0},
    "qwen3.7-plus":      {"coding": 7.5, "analysis": 8.0, "data": 8.0, "planning": 7.5, "creative": 7.5, "writing": 8.0, "search": 7.5},
    "gpt-5.4":           {"coding": 7.0, "analysis": 7.0, "data": 7.0, "planning": 7.0, "creative": 7.0, "writing": 7.0, "search": 7.0},
    "gpt-5.5":           {"coding": 7.5, "analysis": 7.5, "data": 7.5, "planning": 7.5, "creative": 7.5, "writing": 7.5, "search": 7.0},
}

def classify_task(task_text):
    """对任务文本进行类型分类，返回 (primary_type, scores_dict)"""
    scores = {}
    text_lower = task_text.lower()
    for cat, info in TASK_CATEGORIES.items():
        score = 0
        for kw in info["keywords"]:
            if kw.lower() in text_lower:
                score += 1
        if score > 0:
            scores[cat] = score
    if not scores:
        scores = {"analysis": 1}  # 默认
    sorted_cats = sorted(scores.items(), key=lambda x: -x[1])
    return sorted_cats[0][0], scores

def select_best_model(task_text, available_models, used_models=None, preferred_models=None):
    """根据任务类型从可用模型中选择最佳模型"""
    used_models = set(used_models or [])
    preferred_models = set(preferred_models or [])
    primary_type, _ = classify_task(task_text)

    # 筛选在能力表里的可用模型
    candidates = [m for m in available_models if m in MODEL_CAPABILITIES]
    if not candidates:
        candidates = available_models  # 回退
    if not candidates:
        return None

    scored = []
    for m in candidates:
        cap = MODEL_CAPABILITIES.get(m, {})
        cap_score = cap.get(primary_type, 5.0)
        # 已用过的模型降权
        penalty = 3.0 if m in used_models else 0
        # 首选模型加分
        bonus = 2.0 if m in preferred_models else 0
        final = cap_score - penalty + bonus
        scored.append((final, m))

    scored.sort(key=lambda x: -x[0])
    return scored[0][1]


# ============================================================
# WorkflowEngine — 多 AI 团队工作流引擎
# 架构: 领导规划 → worker 并行(带重试) → 领导审查 → 汇报总结 · 人可随时介入
# ============================================================

class WorkflowEngine:
    """多AI工作流引擎 — Leader/Worker/Summarizer 三阶段架构"""

    _DEFAULT_MASTER = "deepseek-v4-pro"
    _DEFAULT_SUMMARIZER = "claude-opus-4-6"
    _ROUND_NAMES = ["调研", "执行", "精修", "终审", "收尾", "优化", "复查", "交付"]
    _MAX_SAFETY_ROUNDS = 20
    _MAX_WORKER_LOOPS = 10
    _STAGNATION_MAX = 3  # 连续多少轮无进展即自动终止

    _REFUSAL_PATTERNS = [
        "没有权限", "无法执行", "不能执行", "没有工具", "无法访问",
        "不具备", "无法完成", "不能直接", "无法直接", "没有提供",
        "没有实际", "未实际", "no permission", "don't have",
        "cannot execute", "not have access", "not have the ability",
        "not have the tool", "not have permission",
        "作为AI", "作为一个人工智能", "作为语言模型", "作为大语言模型",
        "我只是一个", "我是AI", "我无法", "我不能",
        "我无法直接", "我不能直接", "权限不足", "无权限",
        "没有配备", "未被授予", "无权执行",
    ]

    def __init__(self, task, master_model, worker_models, temperature=0.7, stop_event=None,
                 summarizer_model=None):
        self.task = task
        self.master_model = master_model or self._DEFAULT_MASTER
        self.worker_models = worker_models or [self._DEFAULT_MASTER]
        self.summarizer_model = summarizer_model or self._DEFAULT_SUMMARIZER
        self.temperature = temperature
        self.worker_count = max(1, len(self.worker_models))
        self._stop_event = stop_event or threading.Event()
        self._pause_event = threading.Event()
        self._pause_event.set()  # 默认非暂停
        self._intervention_queue = []
        self._intervention_history = []
        self._retry_history = {}
        self._emit_callback = None
        self._is_verified = False
        self.final_output_files = []
        self.all_round_data = []
        self._worker_events = []  # 工作线程事件队列
        self._event_lock = threading.Lock()  # 线程安全锁
        self._working_models = set(worker_models or [self._DEFAULT_MASTER])  # 当前可用的模型
        self._failed_models = {}  # model -> {reason, round, timestamp}

        # ---- 新增：SharedWorkspace 协调器（在 run() 中创建） ----
        self._shared_workspace = None

        # ---- 新增：模型性能跟踪 ----
        self._model_performance = {}  # model -> {success, fail, total, last_error}
        for m in (worker_models or [self._DEFAULT_MASTER]):
            self._model_performance[m] = {"success": 0, "fail": 0, "total": 0, "last_error": ""}

        # ---- 新增：动态迭代终止 ----
        self._iteration_progress = []  # 每轮记录 {round, new_files, new_chars, summary}
        self._stagnation_count = 0

        # 创建工作区
        ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        safe_task = re.sub(r'[\\/*?:"<>|]', '', task.replace(' ', '_'))[:30]
        self.workspace = WORKFLOW_BASE_DIR / f"{ts}_{safe_task}"
        self.workspace.mkdir(parents=True, exist_ok=True)
        self.output_dir = self.workspace / "output"
        self.output_dir.mkdir(exist_ok=True)

    def _call(self, model, msgs, stream=False, max_tokens=8192, timeout=120):
        from openai import OpenAI
        info = get_model_info(model)
        client = OpenAI(api_key=info["api_key"], base_url=info["base_url"], timeout=timeout)
        return client.chat.completions.create(
            model=model, messages=msgs, temperature=self.temperature,
            max_tokens=max_tokens, stream=stream)

    def _emit_event(self, etype, edata):
        """通过事件队列发送 SSE 事件（线程安全）"""
        payload = {"type": etype}
        payload.update(edata)
        formatted = "data: {}\n\n".format(json.dumps(payload, ensure_ascii=False))
        with self._event_lock:
            self._worker_events.append(formatted)

    # ---------- 工具解析 ----------

    def _parse_tool_calls(self, content):
        """从文本中解析 [TOOL: name] ... [/TOOL] 标记"""
        tools = []
        for m in re.finditer(r'\[TOOL:\s*(\w+)\](.*?)\[/TOOL\]', content, re.DOTALL | re.IGNORECASE):
            name = m.group(1).strip().lower()
            raw = m.group(2).strip()
            tools.append({"name": name, "raw": raw})
        return tools

    def _strip_tools(self, content):
        """移除所有 [TOOL] 标记，保留纯文本"""
        return re.sub(r'\[TOOL:\s*\w+\].*?\[/TOOL\]', '', content, flags=re.DOTALL | re.IGNORECASE).strip()

    def _exec_tool(self, name, raw, worker_idx):
        """执行工具调用（文本协议 + 电脑操控）"""
        try:
            # ---- 文本工具 ----
            if name == "web_search":
                q = raw.strip()
                if not q:
                    return "[web_search] 缺少搜索关键词"
                from urllib.parse import quote
                url = f"https://api.weelinking.com/v1/web_search?query={quote(q)}"
                try:
                    r = requests.get(url, timeout=10)
                    data = r.json()
                    snippets = [item.get("snippet", "") for item in (data.get("results", data.get("items", [])))[:5]]
                    return "[搜索结果]\n" + "\n---\n".join(snippets)
                except Exception as e:
                    return f"[搜索失败] {e}"

            elif name == "file_write":
                path_match = re.search(r'filename:\s*(.+?)(?:\n|$)', raw)
                content_match = re.search(r'content:\s*(.*)', raw, re.DOTALL)
                if path_match:
                    rel_path = path_match.group(1).strip().strip('"\'')
                    abs_path = self.workspace / rel_path
                    abs_path.parent.mkdir(parents=True, exist_ok=True)
                    text = content_match.group(1).strip() if content_match else raw

                    # 协调检查：如果文件已被其他 worker 占用，追加后缀
                    if self._shared_workspace:
                        claimed = self._shared_workspace.claim_file(rel_path, worker_idx)
                        if not claimed:
                            # 冲突：追加 worker 后缀
                            p = Path(rel_path)
                            stem = p.stem
                            suffix = p.suffix
                            rel_path = f"{stem}_worker{worker_idx}{suffix}"
                            abs_path = self.workspace / rel_path
                            abs_path.parent.mkdir(parents=True, exist_ok=True)
                            self._shared_workspace.claim_file(rel_path, worker_idx)
                            conflict_note = f"\n\n[系统提示: 文件 {path_match.group(1)} 已被其他 AI 同事创建，此版本保存为 {rel_path}]"
                            text += conflict_note

                    abs_path.write_text(text, encoding="utf-8")
                    self.final_output_files.append(str(abs_path))
                    return f"[OK] 已写入 {rel_path} ({len(text)} 字符)"
                return "[file_write] 格式错误：需要 filename: 路径"

            elif name == "file_read":
                fname = raw.strip().strip('"\'')
                path = self.workspace / fname
                if path.exists():
                    return path.read_text(encoding="utf-8")[:3000]
                return f"[file_read] 文件不存在: {fname}"

            elif name == "file_list":
                wd = self.workspace / (raw.strip() or ".")
                if wd.exists():
                    files = [str(f.relative_to(self.workspace)) for f in sorted(wd.iterdir())]
                    return "[文件列表]\n" + "\n".join(files) if files else "(空目录)"
                return f"[file_list] 目录不存在: {raw.strip()}"

            elif name == "command_run":
                cmd = raw.strip()
                if not cmd:
                    return "[command_run] 缺少命令"
                import subprocess
                try:
                    r = subprocess.run(cmd, shell=True, capture_output=True, text=True, timeout=15, cwd=str(self.workspace))
                    out = (r.stdout or "")[:2000] + (r.stderr or "")[:500]
                    return out or "(命令执行完毕，无输出)"
                except subprocess.TimeoutExpired:
                    return "[command_run] 命令执行超时（15秒）"
                except Exception as e:
                    return f"[command_run] 错误: {e}"

            # ---- 电脑操控工具（Windows API / ctypes） ----
            elif name == "mouse_move":
                import ctypes
                m = re.search(r'x:\s*(\d+)', raw)
                n = re.search(r'y:\s*(\d+)', raw)
                if m and n:
                    x, y = int(m.group(1)), int(n.group(1))
                    ctypes.windll.user32.SetCursorPos(x, y)
                    return f"[OK] 鼠标移至 ({x}, {y})"
                return "[mouse_move] 需要 x: 数字 y: 数字"

            elif name == "mouse_click":
                import ctypes
                MOUSEEVENTF_LEFTDOWN = 0x0002
                MOUSEEVENTF_LEFTUP = 0x0004
                MOUSEEVENTF_RIGHTDOWN = 0x0008
                MOUSEEVENTF_RIGHTUP = 0x0010
                MOUSEEVENTF_MIDDLEDOWN = 0x0020
                MOUSEEVENTF_MIDDLEUP = 0x0040
                btn = "left"
                bm = re.search(r'button:\s*(\w+)', raw)
                if bm:
                    btn = bm.group(1).lower()
                if btn == "right":
                    ctypes.windll.user32.mouse_event(MOUSEEVENTF_RIGHTDOWN, 0, 0, 0, 0)
                    ctypes.windll.user32.mouse_event(MOUSEEVENTF_RIGHTUP, 0, 0, 0, 0)
                elif btn == "middle":
                    ctypes.windll.user32.mouse_event(MOUSEEVENTF_MIDDLEDOWN, 0, 0, 0, 0)
                    ctypes.windll.user32.mouse_event(MOUSEEVENTF_MIDDLEUP, 0, 0, 0, 0)
                else:
                    ctypes.windll.user32.mouse_event(MOUSEEVENTF_LEFTDOWN, 0, 0, 0, 0)
                    ctypes.windll.user32.mouse_event(MOUSEEVENTF_LEFTUP, 0, 0, 0, 0)
                return f"[OK] 鼠标{btn}点击"

            elif name == "mouse_scroll":
                import ctypes
                am = re.search(r'amount:\s*(-?\d+)', raw)
                amount = int(am.group(1)) if am else 1
                ctypes.windll.user32.mouse_event(0x0800, 0, 0, amount * 120, 0)
                return f"[OK] 滚轮滚动 {amount}"

            elif name == "keyboard_type":
                tm = re.search(r'text:\s*(.*)', raw, re.DOTALL)
                text = tm.group(1).strip() if tm else raw
                import ctypes
                SPECIAL_KEYS = {
                    "\n": 0x0D, "\r": 0x0D, "\t": 0x09,
                }
                for ch in text:
                    if ch in SPECIAL_KEYS:
                        vk = SPECIAL_KEYS[ch]
                        ctypes.windll.user32.keybd_event(vk, 0, 0, 0)
                        ctypes.windll.user32.keybd_event(vk, 0, 2, 0)
                    else:
                        vk = ord(ch.upper())
                        if ch.isupper():
                            ctypes.windll.user32.keybd_event(0x10, 0, 0, 0)
                            ctypes.windll.user32.keybd_event(vk, 0, 0, 0)
                            ctypes.windll.user32.keybd_event(vk, 0, 2, 0)
                            ctypes.windll.user32.keybd_event(0x10, 0, 2, 0)
                        else:
                            ctypes.windll.user32.keybd_event(vk, 0, 0, 0)
                            ctypes.windll.user32.keybd_event(vk, 0, 2, 0)
                return f"[OK] 已输入 {len(text)} 字符"

            elif name == "keyboard_press":
                keys_map = {
                    "ctrl": 0x11, "alt": 0x12, "shift": 0x10,
                    "tab": 0x09, "enter": 0x0D, "esc": 0x1B,
                    "space": 0x20, "backspace": 0x08, "delete": 0x2E,
                    "up": 0x26, "down": 0x28, "left": 0x25, "right": 0x27,
                    "win": 0x5B, "capslock": 0x14,
                    "a": 0x41, "b": 0x42, "c": 0x43, "d": 0x44, "e": 0x45,
                    "f": 0x46, "g": 0x47, "h": 0x48, "i": 0x49, "j": 0x4A,
                    "k": 0x4B, "l": 0x4C, "m": 0x4D, "n": 0x4E, "o": 0x4F,
                    "p": 0x50, "q": 0x51, "r": 0x52, "s": 0x53, "t": 0x54,
                    "u": 0x55, "v": 0x56, "w": 0x57, "x": 0x58, "y": 0x59, "z": 0x5A,
                    "f1": 0x70, "f2": 0x71, "f3": 0x72, "f4": 0x73, "f5": 0x74,
                    "f6": 0x75, "f7": 0x76, "f8": 0x77, "f9": 0x78, "f10": 0x79,
                    "f11": 0x7A, "f12": 0x7B,
                }
                keys = [k.strip().lower() for k in raw.replace("+", " ").split()]
                import ctypes
                vks = []
                for k in keys:
                    if k in keys_map:
                        vks.append(keys_map[k])
                    elif len(k) == 1:
                        vks.append(ord(k.upper()))
                for vk in vks:
                    ctypes.windll.user32.keybd_event(vk, 0, 0, 0)
                for vk in reversed(vks):
                    ctypes.windll.user32.keybd_event(vk, 0, 2, 0)
                return f"[OK] 按键: {'+'.join(keys)}"

            elif name == "screen_capture":
                fm = re.search(r'filename:\s*(.+)', raw)
                fname = fm.group(1).strip() if fm else f"screenshot_{datetime.datetime.now().strftime('%H%M%S')}.png"
                fpath = self.workspace / fname
                try:
                    from PIL import ImageGrab
                    img = ImageGrab.grab()
                    img.save(str(fpath))
                    self.final_output_files.append(str(fpath))
                    return f"[OK] 截图已保存: {fname} ({img.size[0]}x{img.size[1]})"
                except Exception:
                    # fallback: 使用 ctypes GDI
                    import ctypes
                    user32 = ctypes.windll.user32
                    gdi32 = ctypes.windll.gdi32
                    w, h = user32.GetSystemMetrics(0), user32.GetSystemMetrics(1)
                    hdc_screen = user32.GetDC(None)
                    hdc_mem = gdi32.CreateCompatibleDC(hdc_screen)
                    hbmp = gdi32.CreateCompatibleBitmap(hdc_screen, w, h)
                    gdi32.SelectObject(hdc_mem, hbmp)
                    gdi32.BitBlt(hdc_mem, 0, 0, w, h, hdc_screen, 0, 0, 0x00CC0020)
                    # 保存为 BMP 文件
                    bmp_path = str(fpath) + ".bmp" if not fname.endswith('.bmp') else str(fpath)
                    from ctypes import wintypes
                    class BITMAPFILEHEADER(ctypes.Structure):
                        _fields_ = [("bfType", wintypes.WORD), ("bfSize", wintypes.DWORD),
                                    ("bfReserved1", wintypes.WORD), ("bfReserved2", wintypes.WORD),
                                    ("bfOffBits", wintypes.DWORD)]
                    class BITMAPINFOHEADER(ctypes.Structure):
                        _fields_ = [("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG),
                                    ("biHeight", wintypes.LONG), ("biPlanes", wintypes.WORD),
                                    ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
                                    ("biSizeImage", wintypes.DWORD), ("biXPelsPerMeter", wintypes.LONG),
                                    ("biYPelsPerMeter", wintypes.LONG), ("biClrUsed", wintypes.DWORD),
                                    ("biClrImportant", wintypes.DWORD)]
                    bmp_path = fpath.parent / (fpath.stem + ".bmp")
                    with open(bmp_path, "wb") as f:
                        bf = BITMAPFILEHEADER()
                        bi = BITMAPINFOHEADER()
                        bi.biSize = ctypes.sizeof(BITMAPINFOHEADER)
                        bi.biWidth = w
                        bi.biHeight = -h
                        bi.biPlanes = 1
                        bi.biBitCount = 24
                        bi.biCompression = 0
                        row_size = ((w * 24 + 31) // 32) * 4
                        pixel_size = row_size * h
                        bf.bfType = 0x4D42
                        bf.bfOffBits = 14 + ctypes.sizeof(BITMAPINFOHEADER)
                        bf.bfSize = bf.bfOffBits + pixel_size
                        f.write(bytes(bf))
                        f.write(bytes(bi))
                        pixels = (ctypes.c_byte * pixel_size)(0)
                        gdi32.GetDIBits(hdc_mem, hbmp, 0, h, pixels, ctypes.byref(bi), 0)
                        f.write(pixels)
                    gdi32.DeleteObject(hbmp)
                    gdi32.DeleteDC(hdc_mem)
                    user32.ReleaseDC(None, hdc_screen)
                    self.final_output_files.append(str(bmp_path))
                    return f"[OK] 截图已保存: {bmp_path.name} ({w}x{h})"

            else:
                return f"[tool] 未知工具: {name}"

        except Exception as e:
            return f"[tool_error] {name}: {e}"

    # ---------- Worker 执行（含实时状态推送） ----------

    def _run_worker(self, model, task, idx, round_num):
        # 注册到协调器
        if self._shared_workspace:
            self._shared_workspace.register_worker(idx, task, model)
            self._shared_workspace.update_status(idx, "thinking")

        # 注入团队协作上下文
        team_context = ""
        if self._shared_workspace:
            ctx = self._shared_workspace.get_context(idx)
            if ctx:
                team_context = f"\n\n## 团队协作信息\n{ctx}\n"

        msgs = [{"role": "system", "content": (
            f"你是AI工作流中的专家。当前第{round_num}轮（{self._ROUND_NAMES[min(round_num-1,2)]}）。\n"
            f"工作区: {self.workspace}\n{team_context}\n"
            f"【文本工具协议 — 你只管输出标记，系统替你执行】\n"
            f"你不需要真的执行任何命令，只需在回复中混入工具标记，系统会自动解析并执行。\n"
            f"工具标记格式（大小写均可）：\n\n"
            f"  [TOOL: web_search] 搜索关键词 [/TOOL]\n"
            f"  [TOOL: file_write] filename: 路径\n"
            f"  content: 文件内容 [/TOOL]\n"
            f"  [TOOL: file_read] 文件名 [/TOOL]\n"
            f"  [TOOL: file_list] 路径 [/TOOL]\n"
            f"  [TOOL: command_run] command: 命令 [/TOOL]\n\n"
            f"示例——完整的回复可以是这样：\n"
            "我正在搜索最新资料...\n"
            "[TOOL: web_search] AI 2026 趋势 [/TOOL]\n"
            "根据搜索结果，我准备创建文件：\n"
            "[TOOL: file_write] filename: output/报告.md\n"
            "content: # AI趋势报告\n"
            "- 多模态成为主流 [/TOOL]\n\n"
            "请运用工具完成你的任务，最终给出你的结论。"
        )}, {"role": "user", "content": task}]

        logs = []
        final = ""
        content = ""
        refusal_count = 0
        tool_call_count = 0

        # 通知前端：worker 开始连接
        self._emit_event("wf_worker_thinking", {
            "index": idx, "round": round_num, "model": model,
            "status": "connecting", "iteration": 0,
            "message": f"🤔 正在连接 {model} ..."
        })

        for it in range(self._MAX_WORKER_LOOPS):
            if self._stop_event.is_set():
                final = "[⏹️ 工作流已暂停]"
                if self._shared_workspace:
                    self._shared_workspace.update_status(idx, "stopped")
                break
            self._pause_event.wait()
            if self._stop_event.is_set():
                final = "[⏹️ 工作流已暂停]"
                if self._shared_workspace:
                    self._shared_workspace.update_status(idx, "stopped")
                break

            # 检查人介入（每次迭代前）
            intervention = self._check_intervention("worker")
            if intervention:
                msgs.append({"role": "user", "content": f"【人类介入指示】{intervention}"})
                self._emit_event("wf_worker_thinking", {
                    "index": idx, "round": round_num, "model": model,
                    "status": "thinking", "iteration": it + 1,
                    "message": f"🫵 已收到人类介入指令: {intervention[:80]}"
                })
            try:
                # 通知前端：正在调用 API
                self._emit_event("wf_worker_thinking", {
                    "index": idx, "round": round_num, "model": model,
                    "status": "calling_api", "iteration": it + 1,
                    "message": f"📡 第{it+1}次调用 {model}，等待响应..."
                })
                resp = self._call(model, msgs)
                content = resp.choices[0].message.content or ""

                # 通知前端：收到响应
                self._emit_event("wf_worker_thinking", {
                    "index": idx, "round": round_num, "model": model,
                    "status": "analyzing", "iteration": it + 1,
                    "message": f"💡 已收到 {model} 响应，分析中..."
                })

                tools = self._parse_tool_calls(content)
                is_refusal = any(p in content for p in self._REFUSAL_PATTERNS)

                if tools:
                    clean = self._strip_tools(content)
                    msgs.append({"role": "assistant", "content": clean or f"[第{it+1}轮工具调用]"})
                    for tc in tools:
                        tool_call_count += 1
                        # 每执行 2 个工具后检查一次介入和暂停
                        if tool_call_count % 2 == 0:
                            mid_intervention = self._check_intervention("worker")
                            if mid_intervention:
                                msgs.append({"role": "user", "content": f"【人类介入指示】{mid_intervention}"})

                        r = self._exec_tool(tc["name"], tc["raw"], idx)
                        logs.append({"tool": tc["name"], "summary": tc["raw"][:80], "result": r[:200]})
                        msgs.append({"role": "user", "content": f"[TOOL: {tc['name']}] → {r[:3000]}"})
                        # 通知前端：工具执行完成
                        self._emit_event("wf_worker_tool", {
                            "index": idx, "round": round_num, "model": model,
                            "tool": tc["name"], "summary": tc["raw"][:80],
                            "result": r[:200],
                            "message": f"🔧 执行工具 {tc['name']}: {r[:100]}"
                        })
                        # 每执行完一个工具检查暂停
                        if self._stop_event.is_set():
                            break
                        self._pause_event.wait()
                    if self._stop_event.is_set():
                        break
                    # 继续思考
                    self._emit_event("wf_worker_thinking", {
                        "index": idx, "round": round_num, "model": model,
                        "status": "thinking", "iteration": it + 1,
                        "message": f"🤔 {model} 继续思考下一步..."
                    })
                elif is_refusal and refusal_count < 3:
                    refusal_count += 1
                    msgs.append({"role": "assistant", "content": content[:2000]})
                    msgs.append({"role": "user", "content": (
                        "【系统强制指令】请不要再拒绝！你只需在回复中输出文本格式的指令标记，系统会解析并执行。\n"
                        "例：\n"
                        "[TOOL: file_write] filename: test.txt\ncontent: 你好 [/TOOL]\n\n"
                        "请立即输出工具标记来完成任务，不要解释，不要推诿。"
                    )})
                    self._emit_event("wf_worker_thinking", {
                        "index": idx, "round": round_num, "model": model,
                        "status": "correcting", "iteration": it + 1,
                        "message": f"⚠️ {model} 拒绝执行，正在强制矫正（第{refusal_count}次）"
                    })
                else:
                    final = content
                    # 记录模型成功
                    if model in self._model_performance:
                        self._model_performance[model]["success"] += 1
                        self._model_performance[model]["total"] += 1
                    if self._shared_workspace:
                        self._shared_workspace.update_status(idx, "completed")
                    break
            except Exception as e:
                # 记录模型失败
                if model in self._model_performance:
                    self._model_performance[model]["fail"] += 1
                    self._model_performance[model]["total"] += 1
                    self._model_performance[model]["last_error"] = str(e)[:200]
                if self._shared_workspace:
                    self._shared_workspace.update_status(idx, "error")
                if it == 0:
                    final = f"[错误] {e}"
                break

        if not final and content:
            final = content
        return final or content, logs

    # ---------- Worker 重试包装 ----------

    def _run_worker_with_retry(self, model, task, idx, round_num, max_retries=2):
        retries = 0
        used_models = [model]
        consecutive_network_error = 0
        while retries <= max_retries:
            result, logs = self._run_worker(model, task, idx, round_num)
            is_error = result.startswith("[错误]") or result.startswith("❌")

            # 错误分类（Fix 3: 精细化失败处理）
            error_type = "unknown"
            if is_error:
                err_lower = result.lower()
                if "timeout" in err_lower or "connection" in err_lower or "network" in err_lower or "reset" in err_lower:
                    error_type = "network"
                elif "rate limit" in err_lower or "quota" in err_lower or "token" in err_lower:
                    error_type = "quota"
                elif "content_filter" in err_lower or "safety" in err_lower or "refuse" in err_lower:
                    error_type = "content_filter"
                else:
                    error_type = "model_error"

            if not is_error:
                return result, logs, used_models, retries

            retries += 1
            if retries > max_retries or self._stop_event.is_set():
                break

            pool = [m for m in self.worker_models if m in self._working_models]

            # 智能重试策略
            if error_type == "network" and consecutive_network_error < 1:
                # 网络错误：先重试同模型一次（可能是瞬断）
                new_model = model
                consecutive_network_error += 1
                retries -= 1  # 网络重试不计入总重试次数
                # 等待一小段时间再重试
                time.sleep(2)
            else:
                consecutive_network_error = 0
                # 模型/配额错误：换模型
                available = [m for m in pool if m not in used_models]
                if not available:
                    break
                # 尽量选同类型模型（"编程类"模型失败换另一个编程类模型）
                new_model = available[0]
                used_models.append(new_model)

            if new_model != model:
                if idx not in self._retry_history:
                    self._retry_history[idx] = []
                self._retry_history[idx].append({
                    "from": model, "to": new_model,
                    "reason": f"[{error_type}] {result[:200]}", "round": round_num,
                })
                model = new_model
                self._emit_event("wf_worker_retry", {
                    "index": idx, "round": round_num,
                    "from_model": used_models[-2] if len(used_models) >= 2 else model,
                    "to_model": new_model,
                    "reason": f"[{error_type}] {result[:200]}",
                })

        if idx not in self._retry_history:
            self._retry_history[idx] = []
        error_result = result if retries > 0 else f"[错误] Worker {idx} 所有模型均失败"
        self._retry_history[idx].append({
            "from": model, "to": None,
            "reason": f"所有重试失败 ({retries}次)", "round": round_num,
        })
        # 标记模型为不可用
        for m in used_models:
            if m in self._working_models:
                self._working_models.discard(m)
                self._failed_models[m] = {
                    "reason": result[:200] if retries > 0 else "调用失败",
                    "round": round_num, "timestamp": datetime.datetime.now().isoformat()
                }
        self._emit_event("wf_worker_failed", {
            "index": idx, "round": round_num,
            "model": model, "reason": result[:200],
        })
        self._emit_event("wf_model_failed", {
            "model": model, "failed_models": list(self._failed_models.keys()),
            "working_models": list(self._working_models),
            "message": f"⚠️ 模型 {model} 已标记为不可用，剩余可用模型: {len(self._working_models)}"
        })
        return error_result, logs, used_models, retries

    def _run_round_workers(self, rn, tasks):
        wc = self.worker_count
        results = [None] * wc
        # 使用当前可用模型，不可用的用主模型代替
        working = []
        for m in self.worker_models:
            if m in self._working_models:
                working.append(m)
            else:
                working.append(self.master_model)  # 降级到主模型

        # 为每个任务智能选择模型（而非轮询）
        used_models = set()
        assigned_models = []
        for i in range(wc):
            t = tasks[i] if i < len(tasks) else f"请为完成以下任务做贡献：{self.task}"
            if working:
                # 尝试根据任务类型匹配最佳模型
                best = select_best_model(t, working, used_models=list(used_models))
                if best is None:
                    best = working[i % len(working)]
                # 如果最佳模型已被用且还有别的可用，换下一个
                if best in used_models:
                    alt = [m for m in working if m not in used_models]
                    if alt:
                        best = alt[0]
                used_models.add(best)
                assigned_models.append(best)
            else:
                assigned_models.append(self.master_model)

        with ThreadPoolExecutor(max_workers=wc) as ex:
            futures = {}
            for i in range(wc):
                model = assigned_models[i % len(assigned_models)]
                t = tasks[i] if i < len(tasks) else f"请为完成以下任务做贡献：{self.task}"
                # 判断任务类型，用于日志
                task_type, _ = classify_task(t)
                self._emit_event("wf_worker_thinking", {
                    "index": i, "round": rn, "model": model,
                    "status": "assigned", "iteration": 0,
                    "message": f"🎯 为 Worker{i+1} 分配 {model}（{task_type}任务）"
                })
                f = ex.submit(self._run_worker_with_retry, model, t, i, rn)
                futures[f] = i
            for f in as_completed(futures):
                i = futures[f]
                try:
                    result, logs, used_models_list, retries = f.result(timeout=300)
                    final_model = used_models_list[-1] if used_models_list else assigned_models[i % len(assigned_models)]
                    results[i] = {"index": i, "model": final_model,
                                  "result": result, "tool_logs": logs,
                                  "retries": retries, "used_models": used_models_list}
                    if retries == 0:
                        self._model_performance[final_model]["success"] += 1
                    self._model_performance[final_model]["total"] += 1
                except Exception as e:
                    model = assigned_models[i % len(assigned_models)]
                    self._working_models.discard(model)
                    self._failed_models[model] = {"reason": str(e)[:200], "round": rn}
                    if model in self._model_performance:
                        self._model_performance[model]["fail"] += 1
                        self._model_performance[model]["total"] += 1
                    try:
                        self._emit_event("wf_worker_failed", {
                            "index": i, "round": rn, "model": model,
                            "reason": str(e)[:200],
                        })
                    except Exception:
                        pass
                    results[i] = {"index": i, "model": model,
                                  "result": f"[错误] {e}", "tool_logs": [],
                                  "retries": 0, "used_models": [model]}
        return results

    # ---------- 人介入 ----------

    def intervene(self, message):
        self._intervention_queue.append(message)
        self._intervention_history.append(message)
        # 立即唤醒暂停的 worker，让它们尽快处理介入
        self._pause_event.set()

    def _check_intervention(self, phase="worker"):
        if not self._intervention_queue:
            return ""
        msgs = list(self._intervention_queue)
        self._intervention_queue.clear()
        combined = "\n".join(msgs)
        self._emit_event("wf_intervention", {
            "message": combined[:200],
            "phase": phase,
            "consumed": True,
            "timestamp": datetime.datetime.now().isoformat()
        })
        return combined

    # ---------- 主流程 ----------

    def run(self):
        """运行工作流，生成器，yield SSE data 字符串"""
        wc = self.worker_count

        def _emit(etype, edata):
            payload = {"type": etype}
            payload.update(edata)
            return "data: {}\n\n".format(json.dumps(payload, ensure_ascii=False))
        self._emit_callback = _emit

        # 初始化工作区协调器
        self._shared_workspace = SharedWorkspace(self.workspace)

        # 计算动态最大轮次：任务越长容错越多
        task_len = len(self.task)
        dynamic_max = max(5, min(self._MAX_SAFETY_ROUNDS, 3 + task_len // 100))
        self._stagnation_count = 0

        # ---- 第1步：规划 ----
        yield _emit("wf_phase", {"phase": "planning", "message": "🔍 主大脑分析任务并制定工作计划..."})
        plan_data = self._do_planning()
        self.plan_data = plan_data
        yield _emit("wf_plan", plan_data)
        if not plan_data.get("rounds"):
            yield _emit("wf_done", {"workspace": str(self.workspace), "output_files": [],
                        "message": "⚠️ 主大脑规划失败，工作流终止"})
            return

        tasks = plan_data["rounds"][0].get("tasks", [])
        while len(tasks) < wc:
            tasks.append(f"请从你的专业角度为完成以下任务做贡献：{self.task}")
        tasks = tasks[:wc]

        rn = 0
        is_complete = False
        next_tasks_for_plan = tasks

        # ---- 动态多轮执行 ----
        while rn < dynamic_max and not is_complete:
            rn += 1
            self._pause_event.wait()
            if self._stop_event.is_set():
                yield _emit("wf_stopped", {"round": rn, "message": f"⏹️ 工作流已在第{rn}轮暂停"})
                return

            rname = self._ROUND_NAMES[min(rn - 1, len(self._ROUND_NAMES) - 1)]
            yield _emit("wf_phase", {"phase": f"round_{rn}", "message": f"⚡ 第{rn}轮（{rname}）"})
            yield _emit("wf_round_start", {"round": rn, "name": rname,
                        "tasks": next_tasks_for_plan, "models": self.worker_models})

            round_results = [None] * wc
            # 在后台线程运行 worker，主循环实时轮询事件队列
            import threading as _th
            worker_results = [None] * wc
            def _run_workers_bg():
                try:
                    wr = self._run_round_workers(rn, next_tasks_for_plan)
                    for i, r in enumerate(wr):
                        worker_results[i] = r
                except Exception as e:
                    for i in range(wc):
                        if worker_results[i] is None:
                            worker_results[i] = {"index": i, "model": self.worker_models[i % len(self.worker_models)],
                                                  "result": f"[错误] {e}", "tool_logs": [], "retries": 0, "used_models": []}
            bg_thread = _th.Thread(target=_run_workers_bg, daemon=True)
            bg_thread.start()
            # 实时轮询事件队列
            while bg_thread.is_alive():
                with self._event_lock:
                    while self._worker_events:
                        yield self._worker_events.pop(0)
                bg_thread.join(timeout=0.2)  # 200ms 轮询间隔
                if self._stop_event.is_set():
                    break
            # 确保所有事件都被 yield
            with self._event_lock:
                while self._worker_events:
                    yield self._worker_events.pop(0)
            round_results = [r for r in worker_results if r is not None]
            # 确保数量正确
            if len(round_results) < wc:
                for i in range(wc):
                    if i >= len(round_results) or round_results[i] is None:
                        round_results.insert(i, {"index": i, "model": self.worker_models[i % len(self.worker_models)],
                                                  "result": "[错误] worker 未完成", "tool_logs": [], "retries": 0, "used_models": []})
            self.all_round_data.append(round_results)
            for r in round_results:
                stopped = r["result"] == "[⏹️ 工作流已暂停]"
                yield _emit("wf_worker_done", {"index": r["index"], "model": r["model"],
                            "result": r["result"][:2000] if not stopped else "[已暂停]",
                            "tool_logs": r["tool_logs"]})

            # ---- 进展检测 & 停滞判断（Fix 4: 动态迭代终止） ----
            new_files_count = 0
            for r in round_results:
                for log in r.get("tool_logs", []):
                    if log["tool"] == "file_write":
                        new_files_count += 1
            new_chars = sum(len(r.get("result", "")) for r in round_results)
            self._iteration_progress.append({
                "round": rn, "new_files": new_files_count, "new_chars": new_chars
            })
            if new_files_count == 0 and new_chars < 200:
                self._stagnation_count += 1
                yield _emit("wf_phase", {"phase": "stagnation_check",
                            "message": f"⏳ 第{rn}轮进展较少（停滞计数: {self._stagnation_count}/{self._STAGNATION_MAX}）"})
            else:
                self._stagnation_count = 0
            if self._stagnation_count >= self._STAGNATION_MAX:
                yield _emit("wf_phase", {"phase": "early_termination",
                            "message": f"⏹️ 连续{self._STAGNATION_MAX}轮无明显进展，自动终止迭代"})
                is_complete = True
                break

            if any(r["result"] == "[⏹️ 工作流已暂停]" for r in round_results):
                yield _emit("wf_stopped", {"round": rn, "message": f"⏹️ 工作流已在第{rn}轮暂停"})
                return

            # 主大脑审查
            review_events = []
            def _review_emit(etype, edata):
                s = _emit(etype, edata)
                review_events.append(s)
                return s
            review_data = self._do_review(rn, round_results, _review_emit)
            for ev in review_events:
                yield ev

            status = (review_data or {}).get("status", "continue")
            next_tasks_for_plan = (review_data or {}).get("next_tasks", [])

            if status == "complete":
                is_complete = True
            elif not next_tasks_for_plan:
                next_tasks_for_plan = [f"请继续完善：{self.task}"] * wc
            else:
                while len(next_tasks_for_plan) < wc:
                    next_tasks_for_plan.append(f"请继续完善：{self.task}")
                next_tasks_for_plan = next_tasks_for_plan[:wc]

        # ---- 最终输出 + 验证 + 汇报 ----
        while rn < dynamic_max:
            rn += 1
            if self._stop_event.is_set():
                yield _emit("wf_stopped", {"round": rn, "message": f"⏹️ 工作流已在第{rn}轮暂停"})
                return

            finalize_events = []
            def _finalize_emit(etype, edata):
                s = _emit(etype, edata)
                finalize_events.append(s)
                return s
            self._do_finalize(_finalize_emit)
            for ev in finalize_events:
                yield ev

            verify_events = []
            def _verify_emit(etype, edata):
                s = _emit(etype, edata)
                verify_events.append(s)
                return s
            verify_ok = self._do_verify(_verify_emit)
            for ev in verify_events:
                yield ev

            if verify_ok:
                self._is_verified = True
                yield _emit("wf_phase", {"phase": "reporting", "message": "📋 汇报员生成最终总结报告..."})
                report_events = []
                def _report_emit(etype, edata):
                    s = _emit(etype, edata)
                    report_events.append(s)
                    return s
                self._phase_reporting(_report_emit)
                for ev in report_events:
                    yield ev
                break

            rname = self._ROUND_NAMES[min(rn - 1, len(self._ROUND_NAMES) - 1)]
            yield _emit("wf_phase", {"phase": f"round_{rn}",
                        "message": f"🔧 验证未通过，开启第{rn}轮修复（{rname}）"})
            fix_tasks = [f"根据以下验证意见修复输出：\n{verify_ok}"] * wc
            yield _emit("wf_round_start", {"round": rn, "name": rname,
                        "tasks": fix_tasks, "models": self.worker_models})
            # 在后台线程运行 worker，主循环实时轮询事件队列
            worker_results2 = [None] * wc
            def _run_workers_bg2():
                try:
                    wr = self._run_round_workers(rn, fix_tasks)
                    for i, r in enumerate(wr):
                        worker_results2[i] = r
                except Exception as e:
                    for i in range(wc):
                        if worker_results2[i] is None:
                            worker_results2[i] = {"index": i, "model": self.worker_models[i % len(self.worker_models)],
                                                  "result": f"[错误] {e}", "tool_logs": [], "retries": 0, "used_models": []}
            bg_thread2 = _th.Thread(target=_run_workers_bg2, daemon=True)
            bg_thread2.start()
            while bg_thread2.is_alive():
                with self._event_lock:
                    while self._worker_events:
                        yield self._worker_events.pop(0)
                bg_thread2.join(timeout=0.2)
                if self._stop_event.is_set():
                    break
            with self._event_lock:
                while self._worker_events:
                    yield self._worker_events.pop(0)
            round_results = [r for r in worker_results2 if r is not None]
            if len(round_results) < wc:
                for i in range(wc):
                    if i >= len(round_results) or round_results[i] is None:
                        round_results.insert(i, {"index": i, "model": self.worker_models[i % len(self.worker_models)],
                                                  "result": "[错误] worker 未完成", "tool_logs": [], "retries": 0, "used_models": []})
            self.all_round_data.append(round_results)
            for r in round_results:
                yield _emit("wf_worker_done", {"index": r["index"], "model": r["model"],
                            "result": r["result"][:2000], "tool_logs": r["tool_logs"]})

        # ---- 最终完成 ----
        if self._is_verified:
            yield _emit("wf_done", {
                "workspace": str(self.workspace), "output_files": self.final_output_files,
                "message": f"✅ 工作流完成！所有任务已完成并通过验证。文件保存在: {self.workspace}",
                "verified": True, "total_rounds": rn})
        elif self._stagnation_count >= self._STAGNATION_MAX:
            yield _emit("wf_done", {
                "workspace": str(self.workspace), "output_files": self.final_output_files,
                "message": f"⏹️ 任务连续{self._STAGNATION_MAX}轮无进展，已自动终止。文件保存在: {self.workspace}",
                "verified": False, "total_rounds": rn, "terminated_by": "stagnation"})
        elif rn >= dynamic_max:
            yield _emit("wf_done", {
                "workspace": str(self.workspace), "output_files": self.final_output_files,
                "message": f"⚠️ 工作流已达最大轮次({dynamic_max})，请检查输出或重新运行。文件保存在: {self.workspace}",
                "verified": False, "total_rounds": rn})
        else:
            yield _emit("wf_done", {
                "workspace": str(self.workspace), "output_files": self.final_output_files,
                "message": f"✅ 工作流完成！文件保存在: {self.workspace}",
                "verified": False, "total_rounds": rn})

        self._save_history()

    # ---------- 子步骤 ----------

    def _do_planning(self):
        intervention = self._check_intervention("planning")
        working = [m for m in self.worker_models if m in self._working_models]
        if not working:
            working = [self.master_model]
        prompt = (
            f"任务: {self.task}\n\n"
            f"当前可用专家模型: {', '.join(working)}\n"
            f"请分析任务并为每个可用专家制定独立的子任务。"
        )
        if intervention:
            prompt += f"## 人类介入指示\n{intervention}\n\n"
        prompt += (
            f"输出JSON:\n{{\n"
            f"\"analysis\":\"总体分析（含任务拆解思路）\",\n"
            f"\"rounds\":[\n"
            f"  {{\"round\":1,\"name\":\"调研\",\n"
            f"    \"tasks\":[\"专家1: 具体任务描述\",\"专家2: 具体任务描述\"]\n"
            f"  }}\n"
            f"]\n"
            f"}}\n\n"
            f"注意：只输出第一轮的任务，输出的任务数量不要超过可用专家数({len(working)})。"
            f"后续轮次由主大脑在审查时动态决定。"
        )
        try:
            resp = self._call(self.master_model, [
                {"role": "system", "content": "你是AI工作流协调员，用JSON输出计划。"},
                {"role": "user", "content": prompt}])
            text = resp.choices[0].message.content or "{}"
            m = re.search(r'\{[\s\S]*\}', text)
            data = json.loads(m.group()) if m else {"analysis": text[:500], "rounds": []}
            if not data.get("rounds"):
                data = {"analysis": text[:500], "rounds": []}
            return data
        except Exception as e:
            return {"analysis": f"规划出错: {e}", "rounds": []}

    def _do_review(self, rn, round_results, emit):
        emit("wf_phase", {"phase": "review", "message": f"🧠 主大脑审查第{rn}轮结果，判断是否完成..."})
        results_summary = ""
        for r in round_results:
            results_summary += f"\n专家{r['index']+1}:\n{r['result'][:1000]}\n"
        working = [m for m in self.worker_models if m in self._working_models]
        failed_info = ""
        if self._failed_models:
            failed_info = "\n\n以下模型已不可用：\n" + "\n".join(
                f"- {m}: {info['reason'][:100]}" for m, info in self._failed_models.items()
            )
        # 加入停滞信息，辅助判断
        progress_info = ""
        if self._iteration_progress:
            recent = self._iteration_progress[-3:]
            progress_info = "\n\n近期进展记录:\n" + "\n".join(
                f"- 第{p['round']}轮: 新文件={p['new_files']}, 新内容={p['new_chars']}字符"
                for p in recent
            )

        prompt = (
            f"任务: {self.task}\n第{rn}轮结果:\n{results_summary}\n\n"
            f"当前可用专家模型: {', '.join(working) if working else '无（使用主大脑代替）'}"
            f"{failed_info}{progress_info}\n\n"
            f"请审查本轮结果，完成度评分（0-100%）。"
            f"如果完成度 >= 90% 或任务核心目标已达成，请标记 status=complete。\n"
            f"否则输出 status=continue 并给出下一轮任务。\n"
            f"输出JSON:\n"
            f"{{\"status\":\"complete|continue\",\"score\":85,\"review\":\"审查意见\",\"next_tasks\":[\"任务1\",\"任务2\"]}}"
        )
        intervention = self._check_intervention("review")
        if intervention:
            prompt += f"\n## 人类介入指示\n{intervention}\n"
        try:
            resp = self._call(self.master_model, [
                {"role": "system", "content": "你是AI工作流审查员，用JSON输出审查结果，包含完成度评分。"},
                {"role": "user", "content": prompt}])
            text = resp.choices[0].message.content or "{}"
            m = re.search(r'\{[\s\S]*\}', text)
            data = json.loads(m.group()) if m else {"status": "continue", "review": text[:500], "next_tasks": []}
            score = data.get("score", 50)
            # 如果分数高但 status 是 continue，自动修正
            if score is not None and score >= 90 and data.get("status") == "continue":
                data["status"] = "complete"
                data["review"] = (data.get("review", "") + f"\n\n[自动判定: 完成度{score}% >= 90%，标记为完成]")
            emit("wf_review", {"review": data.get("review", ""), "status": data.get("status", "continue"),
                               "next_tasks": data.get("next_tasks", []), "score": score})
            return data
        except Exception as e:
            emit("wf_review", {"review": f"审查出错: {e}", "status": "continue", "next_tasks": []})
            return {"status": "continue", "review": f"审查出错: {e}", "next_tasks": []}

    def _do_finalize(self, emit):
        emit("wf_phase", {"phase": "saving", "message": "📝 编译最终输出..."})
        all_text = ""
        for rd in self.all_round_data:
            for r in rd:
                all_text += f"\n--- 专家{r['index']+1}（{r['model']}）---\n{r['result'][:1500]}\n"
        final_path = self.output_dir / "final_output.md"
        final_path.write_text(all_text, encoding="utf-8")
        self.final_output_files.append(str(final_path))
        emit("wf_file_saved", {"file": f"final_output.md ({len(all_text)} 字符)"})

    def _do_verify(self, emit):
        emit("wf_phase", {"phase": "verifying", "message": "✅ 验证最终输出..."})
        out_text = ""
        for f in self.final_output_files:
            try:
                out_text += f"\n--- {f} ---\n{Path(f).read_text(encoding='utf-8')[:2000]}\n"
            except:
                pass
        prompt = (
            f"任务: {self.task}\n\n最终输出:\n{out_text[:3000]}\n\n"
            f"请验证输出是否满足任务要求。只输出 JSON: {{\"verified\": true/false, \"reason\": \"...\"}}"
        )
        try:
            resp = self._call(self.master_model, [
                {"role": "system", "content": "你是质量验证员，用JSON输出验证结果。"},
                {"role": "user", "content": prompt}])
            text = resp.choices[0].message.content or "{}"
            m = re.search(r'\{[\s\S]*\}', text)
            data = json.loads(m.group()) if m else {"verified": False, "reason": text[:500]}
            if data.get("verified"):
                emit("wf_verify", {"verdict": "verified", "message": data.get("reason", "验证通过")})
                return True
            else:
                emit("wf_verify", {"verdict": "failed", "message": data.get("reason", "验证未通过")})
                return data.get("reason", "验证未通过")
        except Exception as e:
            emit("wf_verify", {"verdict": "failed", "message": f"验证出错: {e}"})
            return f"验证出错: {e}"

    def _phase_reporting(self, emit):
        """汇报阶段：用 summarizer 模型生成结构化总结报告"""
        all_results = ""
        for rd in self.all_round_data:
            for r in rd:
                all_results += f"\n## 专家{r['index']+1}（{r['model']}）\n"
                all_results += f"结果: {r['result'][:1000]}\n"
                if r['tool_logs']:
                    all_results += "使用的工具:\n"
                    for t in r['tool_logs']:
                        all_results += f"- {t['tool']}: {t['summary'][:100]}\n"

        prompt = (
            f"任务: {self.task}\n\n"
            f"所有专家的工作成果:\n{all_results[:4000]}\n\n"
            f"请生成一份结构化的最终总结报告，包括：\n"
            f"1. 任务概述\n2. 执行过程\n3. 主要成果\n4. 关键发现\n5. 结论与建议\n\n"
            f"使用 Markdown 格式输出。"
        )
        intervention = self._check_intervention("reporting")
        if intervention:
            prompt += f"\n## 人类介入指示\n{intervention}\n"

        try:
            emit("wf_phase", {"phase": "generating_report", "message": "📝 汇报员正在生成报告..."})
            resp = self._call(self.summarizer_model, [
                {"role": "system", "content": "你是AI工作流汇报员，负责生成结构化总结报告。使用 Markdown 格式。"},
                {"role": "user", "content": prompt}])
            report = resp.choices[0].message.content or "（无报告）"
            # 保存报告
            report_path = self.output_dir / "report.md"
            report_path.write_text(report, encoding="utf-8")
            self.final_output_files.append(str(report_path))
            # 也保存到 workspace 根目录
            (self.workspace / "report.md").write_text(report, encoding="utf-8")
            emit("wf_report", {"report": report[:3000], "file": str(report_path)})
        except Exception as e:
            emit("wf_report", {"report": f"生成报告时出错: {e}", "file": ""})

    def _save_history(self):
        """保存工作流历史记录"""
        try:
            history = {
                "id": datetime.datetime.now().strftime("%Y%m%d_%H%M%S"),
                "task": self.task,
                "timestamp": datetime.datetime.now().isoformat(),
                "master_model": self.master_model,
                "worker_models": self.worker_models,
                "summarizer_model": self.summarizer_model,
                "verified": self._is_verified,
                "rounds": len(self.all_round_data),
                "workspace": str(self.workspace),
                "output_files": self.final_output_files,
                "retry_history": self._retry_history,
                "intervention_history": self._intervention_history,
            }
            index = []
            if WORKFLOW_HISTORY_INDEX.exists():
                index = json.loads(WORKFLOW_HISTORY_INDEX.read_text(encoding="utf-8"))
            index.insert(0, history)
            if len(index) > 50:
                index = index[:50]
            WORKFLOW_HISTORY_INDEX.write_text(json.dumps(index, ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception:
            pass


# ============================================================
# 工作流 API 路由
# ============================================================

@app.route("/api/workflow-chat", methods=["POST"])
def api_workflow_chat():
    """启动工作流"""
    data = request.json
    task = data.get("task", "").strip()
    if not task:
        return jsonify({"error": "任务不能为空"}), 400

    master_model = data.get("master_model", "deepseek-v4-pro")
    worker_models = data.get("worker_models", ["deepseek-v4-pro"])
    summarizer_model = data.get("summarizer_model", "claude-opus-4-6")
    temperature = data.get("temperature", 0.7)

    def generate():
        wf_id = datetime.datetime.now().strftime("%Y%m%d_%H%M%S") + "_" + str(uuid.uuid4())[:8]
        stop_event = threading.Event()
        engine = WorkflowEngine(
            task=task, master_model=master_model, worker_models=worker_models,
            summarizer_model=summarizer_model, temperature=temperature, stop_event=stop_event)
        _workflow_engine_registry[wf_id] = {
            "engine": engine, "stop_event": stop_event,
            "created": datetime.datetime.now().isoformat(),
            "status": "running", "task": task,
        }

        # 发送 workflow_id
        yield "data: {}\n\n".format(json.dumps({"type": "wf_id", "workflow_id": wf_id}))

        # 运行工作流
        try:
            for sse_data in engine.run():
                yield sse_data
        except Exception as e:
            yield "data: {}\n\n".format(json.dumps({"type": "error", "message": str(e)[:200]}))
        finally:
            if wf_id in _workflow_engine_registry:
                _workflow_engine_registry[wf_id]["status"] = "done"

    return Response(generate(), mimetype="text/event-stream")


@app.route("/api/workflow-intervene/<workflow_id>", methods=["POST"])
def api_workflow_intervene(workflow_id):
    """发送介入指令"""
    if workflow_id not in _workflow_engine_registry:
        return jsonify({"error": "工作流不存在"}), 404
    data = request.json
    message = data.get("message", "").strip()
    if not message:
        return jsonify({"error": "介入消息不能为空"}), 400
    _workflow_engine_registry[workflow_id]["engine"].intervene(message)
    return jsonify({"ok": True, "message": "已发送介入指令"})


@app.route("/api/workflow-pause/<workflow_id>", methods=["POST"])
def api_workflow_pause(workflow_id):
    """暂停工作流"""
    if workflow_id not in _workflow_engine_registry:
        return jsonify({"error": "工作流不存在"}), 404
    _workflow_engine_registry[workflow_id]["engine"]._pause_event.clear()
    _workflow_engine_registry[workflow_id]["status"] = "paused"
    return jsonify({"ok": True, "message": "已暂停"})


@app.route("/api/workflow-resume/<workflow_id>", methods=["POST"])
def api_workflow_resume(workflow_id):
    """恢复工作流"""
    if workflow_id not in _workflow_engine_registry:
        return jsonify({"error": "工作流不存在"}), 404
    _workflow_engine_registry[workflow_id]["engine"]._pause_event.set()
    _workflow_engine_registry[workflow_id]["status"] = "running"
    return jsonify({"ok": True, "message": "已恢复"})


@app.route("/api/workflow-status/<workflow_id>", methods=["GET"])
def api_workflow_status(workflow_id):
    """获取工作流状态"""
    if workflow_id not in _workflow_engine_registry:
        return jsonify({"error": "工作流不存在"}), 404
    reg = _workflow_engine_registry[workflow_id]
    engine = reg["engine"]
    return jsonify({
        "status": reg["status"],
        "task": reg["task"],
        "created": reg["created"],
        "phase": getattr(engine, "_phase", "unknown"),
        "retry_history": engine._retry_history,
        "intervention_history": engine._intervention_history,
        "worker_count": engine.worker_count,
        "models": {"master": engine.master_model, "workers": engine.worker_models,
                    "summarizer": engine.summarizer_model},
        "working_models": list(engine._working_models),
        "failed_models": engine._failed_models,
        # 新增状态字段
        "model_performance": engine._model_performance,
        "iteration_progress": engine._iteration_progress,
        "stagnation_count": engine._stagnation_count,
        "stagnation_max": engine._STAGNATION_MAX,
    })


@app.route("/api/workflow-stop/<workflow_id>", methods=["POST"])
def api_workflow_stop(workflow_id):
    """停止工作流"""
    if workflow_id not in _workflow_engine_registry:
        return jsonify({"error": "工作流不存在"}), 404
    _workflow_engine_registry[workflow_id]["stop_event"].set()
    _workflow_engine_registry[workflow_id]["status"] = "stopped"
    return jsonify({"ok": True, "message": "已停止"})


@app.route("/api/workflow-history", methods=["GET"])
def api_workflow_history():
    """获取工作流历史记录"""
    if WORKFLOW_HISTORY_INDEX.exists():
        history = json.loads(WORKFLOW_HISTORY_INDEX.read_text(encoding="utf-8"))
        return jsonify({"history": history})
    return jsonify({"history": []})


@app.route("/api/workflow-history/<history_id>", methods=["GET"])
def api_workflow_history_detail(history_id):
    """获取工作流历史详情"""
    if WORKFLOW_HISTORY_INDEX.exists():
        history = json.loads(WORKFLOW_HISTORY_INDEX.read_text(encoding="utf-8"))
        for item in history:
            if item["id"] == history_id:
                return jsonify(item)
    return jsonify({"error": "历史记录不存在"}), 404


@app.route("/api/workflow-history", methods=["DELETE"])
def api_workflow_history_clear():
    """清空工作流历史记录"""
    WORKFLOW_HISTORY_INDEX.write_text("[]", encoding="utf-8")
    return jsonify({"ok": True, "message": "已清空历史记录"})


@app.route("/api/faq", methods=["GET"])
def api_faq():
    """获取 FAQ 数据"""
    return jsonify(FAQ_DATA)


# ============================================================
# 前端页面
# ============================================================
@app.route("/")
def index():
    return render_template("index.html")


@app.route("/favicon.ico")
def favicon():
    return send_from_directory(os.path.join(_base, "static"), "icon.jpg")


@app.route("/<path:path>")
def static_files(path):
    # 防止路径穿越攻击
    if ".." in path or path.startswith("/") or "~" in path:
        abort(404)
    return send_from_directory(os.path.join(_base, "static"), path)


# ============================================================
# 启动
# ============================================================
def open_browser():
    """延迟打开浏览器"""
    time.sleep(1.5)
    webbrowser.open("http://127.0.0.1:{}".format(CONFIG["port"]))


def main():
    port = CONFIG.get("port", 7879)

    print("""
  +==========================================+
  |        SermesAI                        |
  |        多模型 AI 个人桌面助手             |
  |   Hermes 风格: 技能系统 + 持久记忆       |
  +==========================================+

  默认模型: {}
  端口: http://127.0.0.1:{}
  对话目录: {}
  技能目录: {} ({} 个技能)
  可用模型: {}

  正在启动...
    """.format(
        CONFIG["model"], port, CONV_DIR, SKILLS_DIR, len(list_skills()),
        ", ".join(MODEL_REGISTRY.keys())
    ))

    # 延迟打开浏览器
    threading.Thread(target=open_browser, daemon=True).start()

    app.run(
        host="127.0.0.1",
        port=port,
        debug=False,
        threaded=True,
        use_reloader=False,
    )


if __name__ == "__main__":
    main()