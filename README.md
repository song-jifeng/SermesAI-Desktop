# SermesAI — 多模型 AI 桌面助手

> **多模型 AI 桌面助手** — 支持 GPT、Claude、DeepSeek、Qwen 等多种模型，集成交互式对话、文件操作、代码执行、图像生成、多Agent 工作流

<div align="center">

[![License](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
[![Python](https://img.shields.io/badge/python-3.10+-green.svg)]()
[![Flask](https://img.shields.io/badge/Flask-3.0-red.svg)]()

</div>

---

## ✨ 功能特性

### 🧠 多模型支持
- **GPT-5.6-Sol / GPT-5.5 / GPT-5.4** 系列 — 通用对话与推理
- **Claude Opus 4.8** / **DeepSeek V4 Pro** / **Qwen 3.7 Plus** — 多模型混合调用
- **GPT-Image-2** — 文生图 + 图生图
- 每个模型可配置独立的 API Key 和 Base URL

### 💬 智能对话
- 基于文档的持久化对话系统，自动延续上下文
- 支持流式输出（打字机效果）
- Agent 自动识别意图：文件操作、代码执行、网页搜索、图像生成
- 对话历史管理（查看、加载、删除）

### 🔧 Agent 工具系统
- **文件操作** — 读写文件、目录管理、搜索替换
- **代码执行** — 安全沙箱中运行 Python/Shell 代码
- **网页搜索** — 实时获取网络信息
- **图像生成** — 调用 GPT-Image-2 生成/编辑图片
- **电脑操控** — 鼠标移动、点击、键盘输入、屏幕截图（Windows）

### 👥 多Agent 工作流
- **领导+员工+汇报** 三阶段架构
- 多模型并行执行，自动重试
- 人可随时介入指令
- 模型容错：失败自动降级，不阻塞整体流程
- 实时进度展示（SSE 推送）

### 🎨 界面
- Hermes 风格深色主题
- 响应式布局，适配桌面与移动端
- 图片画廊预览
- 快捷键支持（Ctrl+Enter 发送）
- 首次使用引导

---

## 🚀 快速开始

### 前置要求
- Python 3.10+
- 一个或多个 AI 模型的 API Key

### 安装

```bash
# 1. 克隆仓库
git clone https://github.com/song-jifeng/SermesAI-Desktop.git
cd SermesAI-Desktop

# 2. 安装依赖
pip install -r requirements.txt

# 3. 配置 API Key
cp .weelink_config.json.example .weelink_config.json
# 编辑 .weelink_config.json 填入你的 API Key

# 4. 启动
python app.py
```

打开浏览器访问 `http://127.0.0.1:7879` 即可开始使用。

### 配置

复制 `.weelink_config.json.example` 为 `.weelink_config.json`，填入你的 API Key：

```json
{
  "api_key": "sk-your-api-key-here",
  "base_url": "https://api.weelinking.com/v1",
  "image_api_key": "sk-your-image-api-key",
  "claude_api_key": "sk-your-claude-api-key",
  "deepseek_api_key": "sk-your-deepseek-api-key",
  "qwen_api_key": "sk-your-qwen-api-key",
  "model": "gpt-5.6-sol",
  "temperature": 0.7,
  "max_tokens": 4096,
  "port": 7879,
  "theme": "dark"
}
```

也可通过环境变量配置：

```bash
export WEELINK_API_KEY="sk-your-api-key"
export WEELINK_MODEL="gpt-5.6-sol"
export WEELINK_BASE_URL="https://api.weelinking.com/v1"
```

---

## 📖 使用指南

### 基础对话
在输入框输入问题，按 Enter 或点击发送。支持：
- 普通对话 / 流式输出
- 文件上传（拖拽或点击上传）
- 图片识别（自动调用视觉模型）

### Agent 命令
在对话中，AI 会自动使用工具：
- `[TOOL: write_file]` — 写入文件
- `[TOOL: read_file]` — 读取文件
- `[TOOL: bash]` — 执行命令
- `[TOOL: web_search]` — 搜索网页
- `[TOOL: generate_image]` — 生成图片
- `[TOOL: mouse_move]` — 移动鼠标（Windows）
- `[TOOL: keyboard_type]` — 模拟键盘输入（Windows）

### 多Agent 工作流
1. 点击右上角 "🔄 工作流" 按钮
2. 选择模型（领导模型 + 员工模型 + 汇报模型）
3. 输入任务描述
4. 点击 "🚀 开始"
5. 实时观察各模型执行进度
6. 可随时 "🫵 介入" 发送指令给 AI 团队
7. 完成后自动生成汇报总结

---

## 🏗️ 项目结构

```
SermesAI/
├── app.py                     # 主应用（Flask + 工作流引擎）
├── weelink.py                 # CLI 命令行工具
├── sermesai/                  # Python 模块
│   ├── config.py              # 配置管理
│   ├── console.py             # 终端界面
│   ├── cli.py                 # CLI 命令
│   └── workflow.py            # 工作流引擎（CLI 版本）
├── templates/                 # 前端模板
│   └── index.html             # 主界面
├── static/                    # 静态资源
│   └── style.css              # 样式
├── .weelink_config.json       # 配置文件（不提交）
├── .weelink_config.json.example  # 配置模板
├── requirements.txt           # Python 依赖
├── start.bat                  # Windows 启动脚本
├── weelink.sh                 # Linux/Mac 快捷命令
└── LICENSE                    # MIT 许可证
```

---

## ⚙️ 工作流引擎架构

```
  👑 领导规划 → 👷 员工并行执行 → 👑 领导审查 → 📋 汇报总结
                      ↑
                🫵 人可随时介入
```

- **Leader（领导）** — 分析任务、制定计划、审查结果、判断完成
- **Workers（员工）** — 多模型并行执行具体任务，自动重试，失败降级
- **Summarizer（汇报）** — 汇总所有成果，生成结构化报告

### 最近改进（2026-08）
- **SharedWorkspace 协调器** — 员工之间文件冲突检测与状态共享
- **智能模型路由** — 根据任务类型（coding/writing/analysis...）自动匹配最佳模型
- **错误分类重试** — network / quota / content_filter / model_error 分别处理
- **动态迭代终止** — 连续 3 轮停滞自动结束，完成度 ≥ 90% 自动判定完成
- **即时人类介入** — 暂停/恢复/介入消息即时唤醒 worker

---

## 🔒 安全

- API Key 通过 `.weelink_config.json` 或环境变量配置，**不会提交到仓库**
- 代码执行在安全沙箱中运行
- 文件操作限定在项目目录内
- 所有敏感配置均在 `.gitignore` 中排除

---

## 📄 许可证

本项目基于 [MIT License](LICENSE) 开源。

---

## 🙏 致谢

- 灵感来自 [Hermes](https://github.com/NickTomlin/Hermes) 和 DClaw
- 感谢所有贡献者的支持