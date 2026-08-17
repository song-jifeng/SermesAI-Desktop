#!/usr/bin/env python3
"""
Weelink AI API 命令行工具 - 基于文档的持久化对话系统
========================================================================
每次对话自动保存为文档，重启时从文档读取历史，实现真正的持久记忆。

用法:
  wl                                    # 新建对话（交互模式）
  wl "你好"                             # 快速提问（自动新建对话）
  wl --continue                         # 继续上次对话
  wl --continue "接着说"                # 继续上次对话并提问
  wl --list                             # 查看所有对话
  wl --load 3                           # 加载第3个对话
  wl --load 3 "继续刚才的话题"          # 加载指定对话并提问
  wl --new                              # 强制新建对话
  wl chat "你好"                        # 单次对话（不保存）
  wl models                             # 查看可用模型列表

环境变量:
  WEELINK_API_KEY     API 密钥（默认已内置）
  WEELINK_MODEL       模型名称（默认: gpt-5.6-sol）
  WEELINK_BASE_URL    API 地址
"""

import argparse
import json
import os
import sys
import datetime
import glob
import re

# 修复 Windows 终端编码问题
if sys.platform == "win32":
    import io
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8', errors='replace')
    sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding='utf-8', errors='replace')
    if sys.stdin.encoding and sys.stdin.encoding.lower() not in ('utf-8', 'utf8'):
        try:
            sys.stdin = io.TextIOWrapper(sys.stdin.buffer, encoding='utf-8', errors='replace')
        except Exception:
            pass

try:
    import readline
except ImportError:
    readline = None
from pathlib import Path

# ============================================================
# 配置
# ============================================================
CONFIG = {
    "api_key": os.environ.get("WEELINK_API_KEY", "sk-KUCiQXHzvrpMMBJFArIRIH8Ird6rFDwEL6Y8PQ3PFLQMEgNN"),
    "model": os.environ.get("WEELINK_MODEL", "gpt-5.6-sol"),
    "base_url": os.environ.get("WEELINK_BASE_URL", "https://api.weelinking.com/v1"),
}

CONFIG_FILE = Path.home() / ".weelink_config.json"
CONV_DIR = Path.home() / ".weelink" / "conversations"  # 对话文档目录

# 加载配置文件
if CONFIG_FILE.exists():
    try:
        with open(CONFIG_FILE) as f:
            file_config = json.load(f)
            CONFIG.update({k: v for k, v in file_config.items() if v})
    except Exception:
        pass

# ============================================================
# 对话文档管理（核心功能）
# ============================================================
# 每个对话保存为一个 .md 文件，格式：
# ---
# id: 1
# model: gpt-5.6-sol
# created: 2026-07-27 12:00:00
# updated: 2026-07-27 12:30:00
# title: 对话标题（根据首条消息自动生成）
# ---
# # 对话记录
#
# ## User
# 你好
#
# ## Assistant
# 你好！有什么可以帮助你的？
#
# ...（后续对话继续追加）
#
# <!-- conversation-data
# [{"role": "system", "content": "..."}, {"role": "user", "content": "你好"}, ...]
# conversation-data -->

def get_next_id():
    """获取下一个可用的对话 ID"""
    conv_dir = CONV_DIR
    conv_dir.mkdir(parents=True, exist_ok=True)
    max_id = 0
    for f in conv_dir.glob("*.md"):
        try:
            # 从文件名提取 id: conv_0003.md -> 3
            match = re.search(r'conv_(\d+)', f.stem)
            if match:
                fid = int(match.group(1))
                if fid > max_id:
                    max_id = fid
        except ValueError:
            continue
    return max_id + 1


def parse_frontmatter(text):
    """解析 Markdown 文件的 frontmatter"""
    fm = {}
    remaining = text
    if text.startswith('---'):
        end = text.find('---', 3)
        if end != -1:
            fm_text = text[3:end].strip()
            for line in fm_text.split('\n'):
                if ':' in line:
                    key, _, val = line.partition(':')
                    fm[key.strip()] = val.strip()
            remaining = text[end+3:].strip()
    return fm, remaining


def extract_messages(text):
    """从 Markdown 文档中提取对话消息数组"""
    # 从 HTML 注释中提取 JSON
    match = re.search(r'<!--\s*conversation-data\s*([\s\S]*?)conversation-data\s*-->', text)
    if match:
        try:
            return json.loads(match.group(1).strip())
        except json.JSONDecodeError:
            pass
    return []


def build_document(messages, model, title="对话记录"):
    """根据消息数组构建可读的 Markdown 文档内容"""
    now = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    first_msg = ""
    for m in messages:
        if m["role"] == "user":
            first_msg = m["content"][:50]
            break

    lines = []
    # Frontmatter
    lines.append("---")
    lines.append("title: {}".format(title or first_msg or "对话记录"))
    lines.append("model: {}".format(model))
    lines.append("created: {}".format(now))
    lines.append("updated: {}".format(now))
    lines.append("---")
    lines.append("")
    lines.append("# {}".format(title or first_msg or "对话记录"))
    lines.append("")

    # 对话内容
    role_labels = {"user": "## You", "assistant": "## AI", "system": "## System"}
    for msg in messages:
        role = msg["role"]
        content = msg["content"]
        label = role_labels.get(role, "## {}".format(role.capitalize()))
        lines.append("")
        lines.append(label)
        lines.append("")
        lines.append(content)
        lines.append("")

    # 嵌入 JSON 数据（用于程序读取）
    lines.append("<!-- conversation-data")
    lines.append(json.dumps(messages, ensure_ascii=False))
    lines.append("conversation-data -->")
    lines.append("")

    return "\n".join(lines)


def update_document(conv_path, messages, model):
    """更新文档内容（追加新消息）"""
    if not conv_path.exists():
        # 新文档
        content = build_document(messages, model)
        conv_path.write_text(content, encoding='utf-8')
        return

    text = conv_path.read_text(encoding='utf-8')

    # 更新 updated 时间
    now = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    text = re.sub(r'^updated:.*', 'updated: {}'.format(now), text, flags=re.MULTILINE)

    # 更新对话内容部分和 JSON 数据
    # 重新构建整个文档
    fm, _ = parse_frontmatter(text)
    title = fm.get("title", "对话记录")
    created = fm.get("created", now)

    new_content = build_document(messages, model, title)
    # 保留原始的 created 时间
    new_content = re.sub(r'^created:.*', 'created: {}'.format(created), new_content, flags=re.MULTILINE)

    conv_path.write_text(new_content, encoding='utf-8')


def load_conversation(conv_id):
    """加载指定 ID 的对话，返回 (messages, model, path)"""
    conv_dir = CONV_DIR
    for f in conv_dir.glob("conv_{:04d}*".format(conv_id)):
        text = f.read_text(encoding='utf-8')
        fm, _ = parse_frontmatter(text)
        messages = extract_messages(text)
        model = fm.get("model", CONFIG["model"])
        return messages, model, f

    # 用 glob 更宽松地匹配
    for f in sorted(conv_dir.glob("*.md"), key=lambda x: x.stat().st_mtime, reverse=True):
        try:
            match = re.search(r'conv_(\d+)', f.stem)
            if match and int(match.group(1)) == conv_id:
                text = f.read_text(encoding='utf-8')
                fm, _ = parse_frontmatter(text)
                messages = extract_messages(text)
                model = fm.get("model", CONFIG["model"])
                return messages, model, f
        except ValueError:
            continue
    return None, None, None


def get_last_conversation():
    """获取最近一次的对话"""
    conv_dir = CONV_DIR
    conv_dir.mkdir(parents=True, exist_ok=True)
    md_files = sorted(conv_dir.glob("*.md"), key=lambda x: x.stat().st_mtime, reverse=True)
    if not md_files:
        return None, None, None

    latest = md_files[0]
    text = latest.read_text(encoding='utf-8')
    fm, _ = parse_frontmatter(text)
    messages = extract_messages(text)
    model = fm.get("model", CONFIG["model"])

    # 从文件名提取 ID
    match = re.search(r'conv_(\d+)', latest.stem)
    conv_id = int(match.group(1)) if match else 0
    return messages, model, latest


def list_conversations():
    """列出所有对话"""
    conv_dir = CONV_DIR
    conv_dir.mkdir(parents=True, exist_ok=True)
    conversations = []
    for f in sorted(conv_dir.glob("*.md"), key=lambda x: x.stat().st_mtime, reverse=True):
        try:
            text = f.read_text(encoding='utf-8')
            fm, _ = parse_frontmatter(text)
            match = re.search(r'conv_(\d+)', f.stem)
            conv_id = int(match.group(1)) if match else 0
            title = fm.get("title", "未命名对话")
            created = fm.get("created", "未知时间")
            model = fm.get("model", "?")
            messages = extract_messages(text)
            msg_count = len([m for m in messages if m["role"] in ("user", "assistant")])
            conversations.append({
                "id": conv_id,
                "title": title,
                "created": created,
                "model": model,
                "msg_count": msg_count,
                "path": f,
            })
        except Exception:
            continue
    return conversations


def auto_title(messages):
    """根据首条用户消息自动生成标题"""
    for m in messages:
        if m["role"] == "user":
            content = m["content"].strip()
            # 取前 30 个字符
            title = content[:30]
            if len(content) > 30:
                title += "..."
            return title
    return "对话记录"


# ============================================================
# API 调用
# ============================================================
def get_client():
    """获取 OpenAI 客户端"""
    from openai import OpenAI
    return OpenAI(
        api_key=CONFIG["api_key"],
        base_url=CONFIG["base_url"],
    )


def chat_completion(messages, model=None, temperature=0.7, max_tokens=None, stream=False):
    """调用聊天补全 API"""
    client = get_client()
    kwargs = {
        "model": model or CONFIG["model"],
        "messages": messages,
        "temperature": temperature,
        "stream": stream,
    }
    if max_tokens:
        kwargs["max_tokens"] = max_tokens
    return client.chat.completions.create(**kwargs)


def list_models():
    """获取可用模型列表"""
    import requests
    headers = {"Authorization": "Bearer {}".format(CONFIG['api_key'])}
    resp = requests.get("{}/models".format(CONFIG['base_url']), headers=headers, timeout=30)
    resp.raise_for_status()
    return resp.json()


def generate_image(prompt, model="gpt-image-1", n=1, size="1024x1024"):
    """生成图片"""
    client = get_client()
    return client.images.generate(model=model, prompt=prompt, n=n, size=size)


# ============================================================
# 输出格式化
# ============================================================
def print_response(response, raw=False):
    """打印非流式响应"""
    if raw:
        print(json.dumps(response.model_dump(), ensure_ascii=False, indent=2))
        return
    content = response.choices[0].message.content
    if content:
        print(content)
    if hasattr(response, "usage") and response.usage:
        usage = response.usage
        print("\n--- Tokens: IN={} OUT={} TOTAL={} ---".format(
            usage.prompt_tokens, usage.completion_tokens, usage.total_tokens),
              file=sys.stderr)


def print_stream(response):
    """打印流式响应"""
    collected = []
    for chunk in response:
        if chunk.choices and chunk.choices[0].delta.content:
            content = chunk.choices[0].delta.content
            collected.append(content)
            print(content, end="", flush=True)
    print()
    return "".join(collected)


def read_stdin():
    """读取标准输入（支持管道）"""
    if not sys.stdin.isatty():
        return sys.stdin.read().strip()
    return None


# ============================================================
# 交互模式（基于文档持久化）
# ============================================================
def interactive_mode_with_doc(conv_path=None, initial_messages=None, model=None, temperature=0.7):
    """交互式对话模式 - 自动保存到文档"""
    conv_dir = CONV_DIR
    conv_dir.mkdir(parents=True, exist_ok=True)

    model = model or CONFIG["model"]

    # 如果是新建对话，准备新文件
    if conv_path is None:
        conv_id = get_next_id()
        conv_path = conv_dir / "conv_{:04d}.md".format(conv_id)
        messages = []
        first = True
        print("\n[新对话 #{}] 模型: {}\n".format(conv_id, model))
    else:
        messages = list(initial_messages) if initial_messages else []
        # 提取对话 ID
        match = re.search(r'conv_(\d+)', conv_path.stem)
        conv_id = int(match.group(1)) if match else 0
        first = False
        print("\n[继续对话 #{}] 模型: {} (已有 {} 轮对话)\n".format(
            conv_id, model, len([m for m in messages if m["role"] == "user"])))

    print("  命令: /exit 退出  /help 帮助  /clear 清空  /save 保存  /model 切换模型")
    print()

    while True:
        try:
            user_input = input("You> ").strip()
        except (EOFError, KeyboardInterrupt):
            print("\n再见！")
            break

        if not user_input:
            continue

        # 命令处理
        if user_input.startswith("/"):
            cmd = user_input[1:].lower()
            if cmd in ("exit", "quit", "q"):
                # 退出前保存
                if messages:
                    update_document(conv_path, messages, model)
                    print("对话已保存至: {}".format(conv_path))
                print("再见！")
                break
            elif cmd == "help":
                print("""命令:
  /exit, /quit, /q   退出并保存
  /clear              清除当前对话内容
  /system <prompt>    设置系统提示词
  /model <name>       切换模型
  /temp <n>          设置温度 (0-2)
  /save               立即保存到文档
  /path               显示文档路径
  /info               显示当前配置
  /help               显示帮助
""")
                continue
            elif cmd == "clear":
                messages = []
                print("上下文已清除\n")
                continue
            elif cmd.startswith("system "):
                sp = cmd[7:].strip()
                messages = [m for m in messages if m["role"] != "system"]
                messages.insert(0, {"role": "system", "content": sp})
                print("系统提示词已设置\n")
                continue
            elif cmd.startswith("model "):
                model = cmd[6:].strip()
                print("已切换至模型: {}\n".format(model))
                continue
            elif cmd.startswith("temp "):
                try:
                    temperature = float(cmd[5:].strip())
                    print("温度已设为: {}\n".format(temperature))
                except ValueError:
                    print("无效的温度值\n")
                continue
            elif cmd == "save":
                update_document(conv_path, messages, model)
                print("对话已保存至: {}\n".format(conv_path))
                continue
            elif cmd == "path":
                print("文档路径: {}\n".format(conv_path))
                continue
            elif cmd == "info":
                print("  对话ID: {}".format(conv_id))
                print("  文档:   {}".format(conv_path))
                print("  模型:   {}".format(model))
                print("  温度:   {}".format(temperature))
                print("  消息数: {}".format(len(messages)))
                print()
                continue
            else:
                print("未知命令: {} (输入 /help 查看帮助)\n".format(user_input))
                continue

        # 正常对话
        messages.append({"role": "user", "content": user_input})
        print("AI> ", end="", flush=True)

        try:
            response = chat_completion(messages, model=model, temperature=temperature, stream=True)
            full_response = print_stream(response)
            messages.append({"role": "assistant", "content": full_response})
            # 每次对话后自动保存到文档
            update_document(conv_path, messages, model)
            print()
        except Exception as e:
            print("\n错误: {}\n".format(e))


# ============================================================
# 单次对话模式（带文档保存）
# ============================================================
def chat_with_doc(message, conv_path=None, initial_messages=None, model=None,
                 temperature=0.7, system_prompt=None, stream=False, raw=False):
    """单次问答 - 自动保存到文档"""
    conv_dir = CONV_DIR
    conv_dir.mkdir(parents=True, exist_ok=True)

    model = model or CONFIG["model"]

    if conv_path is None:
        # 新建对话
        conv_id = get_next_id()
        conv_path = conv_dir / "conv_{:04d}.md".format(conv_id)
        messages = []
    else:
        messages = list(initial_messages) if initial_messages else []

    if system_prompt:
        # 如果已有 system prompt，替换
        messages = [m for m in messages if m["role"] != "system"]
        messages.insert(0, {"role": "system", "content": system_prompt})

    messages.append({"role": "user", "content": message})

    try:
        response = chat_completion(
            messages, model=model, temperature=temperature, stream=stream
        )

        if stream:
            full_response = print_stream(response)
        else:
            print_response(response, raw=raw)
            full_response = response.choices[0].message.content

        messages.append({"role": "assistant", "content": full_response})
        # 自动保存到文档
        if conv_path:
            update_document(conv_path, messages, model)
            if not stream:
                print("\n[对话已保存至: {}]".format(conv_path), file=sys.stderr)
        return full_response, messages, conv_path
    except Exception as e:
        print("错误: {}".format(e), file=sys.stderr)
        sys.exit(1)


# ============================================================
# 主函数
# ============================================================
def main():
    parser = argparse.ArgumentParser(
        description="Weelink AI 命令行工具 - 基于文档的持久化对话",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        add_help=False,
    )

    # 全局参数
    parser.add_argument("--help", "-h", action="store_true", help="显示帮助")
    parser.add_argument("--key", "-k", help="API 密钥")
    parser.add_argument("--model", "-m", help="模型名称 (默认: {})".format(CONFIG['model']))
    parser.add_argument("--base-url", "-u", help="API 地址")
    parser.add_argument("--raw", "-r", action="store_true", help="输出原始 JSON 响应")

    # 对话管理参数
    parser.add_argument("--continue", "-c", dest="continue_conv", action="store_true",
                        help="继续上次对话")
    parser.add_argument("--new", "-n", action="store_true", help="强制新建对话")
    parser.add_argument("--list", "-l", action="store_true", help="列出所有对话")
    parser.add_argument("--load", type=int, default=0, help="加载指定对话 ID")
    parser.add_argument("--system", "-s", help="系统提示词")
    parser.add_argument("--temperature", "-t", type=float, default=0.7, help="温度 (0-2)")
    parser.add_argument("--max-tokens", type=int, help="最大生成 token 数")
    parser.add_argument("--config", nargs=2, metavar=("KEY", "VALUE"),
                        help="设置配置项: --config key value")

    # 用 parse_known_args 来捕获剩余参数作为消息
    args, extra = parser.parse_known_args()

    # 显示帮助
    if args.help:
        print("""
Weelink AI 命令行工具 - 基于文档的持久化对话系统
========================================================
每次对话自动保存为 Markdown 文档，重启时从文档读取历史。

用法:
  wl                                    # 新建对话（交互模式）
  wl "你好"                             # 快速提问（自动新建对话）
  wl --continue                         # 继续上次对话（交互模式）
  wl --continue "接着说"                # 继续上次对话并提问
  wl --list                             # 查看所有对话
  wl --load 3                           # 加载第3个对话（交互模式）
  wl --load 3 "继续"                    # 加载指定对话并提问
  wl --new                              # 强制新建对话
  wl models                             # 查看可用模型
  wl image "一只猫"                     # 生成图片
  wl info                               # 查看配置信息
  wl env                                # 查看环境变量
  wl console                            # 打开网页控制台
  wl --config model gpt-5.6-terra       # 设置默认模型

参数:
  -h, --help            显示帮助
  -k, --key KEY         API 密钥
  -m, --model MODEL     模型名称
  -u, --base-url URL    API 地址
  -r, --raw             输出原始 JSON
  -c, --continue        继续上次对话
  -n, --new             强制新建对话
  -l, --list            列出所有对话
  --load ID             加载指定对话
  -s, --system PROMPT   系统提示词
  -t, --temp TEMP       温度 (0-2)
  --max-tokens N        最大生成 token 数
  --config KEY VALUE    设置配置项
""")
        return

    # 更新配置
    if args.key:
        CONFIG["api_key"] = args.key
    if args.model:
        CONFIG["model"] = args.model
    if args.base_url:
        CONFIG["base_url"] = args.base_url

    model = CONFIG["model"]
    temperature = args.temperature
    system_prompt = args.system

    # ---- 检测子命令 ----
    command = extra[0] if extra else None
    if command in ("models", "image", "env", "info", "list", "console", "config"):
        extra = extra[1:]  # 移除命令名
    else:
        command = None  # 没有子命令，extra 全部是消息内容

    # 处理子命令
    if command == "models":
        try:
            data = list_models()
            if "data" in data:
                models = data["data"]
                print("\n可用模型 ({} 个):\n".format(len(models)))
                for m in models:
                    print("  - {}".format(m.get("id", "")))
                print()
            else:
                print(json.dumps(data, ensure_ascii=False, indent=2))
        except Exception as e:
            print("获取模型列表失败: {}".format(e), file=sys.stderr)
            print("\n常见可用模型:")
            print("  GPT:  gpt-4o, gpt-4.1, gpt-4.1-mini, gpt-5.6-sol, gpt-5.6-terra, gpt-5.6-luna")
            print("  Claude: claude-sonnet-4-20250514, claude-opus-4-1-20250805")
            print("  Gemini: gemini-2.5-pro, gemini-2.5-flash")
            print("  DeepSeek: deepseek-chat, deepseek-reasoner")
            print("  国产: qwen-max, qwen-plus, glm-4, kimi-k2")
        return

    elif command == "image":
        prompt = " ".join(extra) if extra else read_stdin()
        if not prompt:
            print("请输入图片描述")
            print("  wl image '一只可爱的橙色小猫'")
            return
        try:
            result = generate_image(prompt)
            for i, img in enumerate(result.data, 1):
                if img.url:
                    print("  [{}] {}".format(i, img.url))
                if img.b64_json:
                    print("  [{}] (base64: {} chars)".format(i, len(img.b64_json)))
        except Exception as e:
            print("生成图片失败: {}".format(e), file=sys.stderr)
        return

    elif command == "env":
        print("# Weelink 环境变量配置")
        print("export WEELINK_API_KEY='{}'".format(CONFIG['api_key']))
        print("export WEELINK_MODEL='{}'".format(CONFIG['model']))
        print("export WEELINK_BASE_URL='{}'".format(CONFIG['base_url']))
        print()
        print("# OpenAI 兼容环境变量")
        print("export OPENAI_API_KEY='{}'".format(CONFIG['api_key']))
        print("export OPENAI_BASE_URL='{}'".format(CONFIG['base_url']))
        return

    elif command == "info":
        print("  WEELINK_API_KEY:  {}...{}".format(CONFIG['api_key'][:8], CONFIG['api_key'][-4:]))
        print("  WEELINK_MODEL:    {}".format(CONFIG['model']))
        print("  WEELINK_BASE_URL: {}".format(CONFIG['base_url']))
        print("  对话文档目录:     {}".format(CONV_DIR))
        print("  配置文件:         {}".format(CONFIG_FILE))

        conversations = list_conversations()
        if conversations:
            print("\n最近对话:")
            for c in conversations[:5]:
                print("  #{:04d} {} [{}]".format(c["id"], c["title"][:40], c["created"]))
        return

    elif command == "list":
        conversations = list_conversations()
        if not conversations:
            print("暂无对话记录")
            return
        print("\n对话列表 ({} 个):\n".format(len(conversations)))
        for c in conversations:
            print("  #{:04d} | {} | {} | {}轮".format(
                c["id"], c["created"][:16], c["title"][:40], c["msg_count"] // 2))
        return

    elif command == "config":
        if args.config:
            key, value = args.config
            config = {}
            if CONFIG_FILE.exists():
                try:
                    with open(CONFIG_FILE) as f:
                        config = json.load(f)
                except Exception:
                    pass
            config[key] = value
            try:
                CONFIG_FILE.parent.mkdir(parents=True, exist_ok=True)
                with open(CONFIG_FILE, "w") as f:
                    json.dump(config, f, ensure_ascii=False, indent=2)
                print("已设置 {}={}".format(key, value))
            except Exception as e:
                print("保存配置失败: {}".format(e))
        else:
            print("用法: wl --config <KEY> <VALUE>")
            print("例如: wl --config model gpt-5.6-terra")
        return

    elif command == "console":
        import webbrowser
        webbrowser.open("https://api.weelinking.com/user-center")
        print("已打开 Weelink 控制台")
        return

    # ---- 处理 --list 参数 ----
    if args.list:
        conversations = list_conversations()
        if not conversations:
            print("暂无对话记录")
            return
        print("\n对话列表 ({} 个):\n".format(len(conversations)))
        for c in conversations:
            print("  #{:04d} | {} | {} | {}轮".format(
                c["id"], c["created"][:16], c["title"][:40], c["msg_count"] // 2))
        return

    # ---- 收集消息内容 ----
    message = " ".join(extra) if extra else None
    stdin_input = read_stdin()
    if stdin_input:
        if message:
            message = "{}\n\n{}".format(message, stdin_input)
        else:
            message = stdin_input

    # ---- 加载对话（默认自动继续上次） ----
    conv_path = None
    initial_messages = None
    loaded_model = None

    if args.load > 0:
        # 加载指定 ID 的对话
        messages, loaded_model, conv_path = load_conversation(args.load)
        if messages is None:
            print("未找到对话 #{}".format(args.load), file=sys.stderr)
            conversations = list_conversations()
            if conversations:
                print("\n可用对话:")
                for c in conversations[:10]:
                    print("  #{}: {}".format(c["id"], c["title"][:50]))
            return
        initial_messages = messages
        model = loaded_model or model
        match = re.search(r'conv_(\d+)', conv_path.stem)
        cid = int(match.group(1)) if match else 0
        print("已加载对话 #{} ({} 轮)".format(cid, len([m for m in messages if m["role"] == "user"])))

    elif args.new:
        # 强制新建对话
        pass  # conv_path 保持 None，下面会新建

    elif args.continue_conv:
        # 显式继续上次对话
        messages, loaded_model, conv_path = get_last_conversation()
        if messages:
            initial_messages = messages
            model = loaded_model or model
            match = re.search(r'conv_(\d+)', conv_path.stem)
            cid = int(match.group(1)) if match else 0
            print("继续对话 #{} ({} 轮)".format(cid, len([m for m in messages if m["role"] == "user"])))
        else:
            print("没有找到已有对话，将新建对话")

    else:
        # === 默认行为：自动继续上次对话 ===
        messages, loaded_model, conv_path = get_last_conversation()
        if messages:
            initial_messages = messages
            model = loaded_model or model
            # 不打印提示，保持简洁（像 Hermes/DClaw 一样静默继续）
        # 没有上次对话则自动新建

    # ---- 有消息内容 → 单次问答模式 ----
    if message:
        if conv_path is None and initial_messages is None:
            chat_with_doc(message, model=model, temperature=temperature,
                          system_prompt=system_prompt, raw=args.raw)
        else:
            chat_with_doc(message, conv_path=conv_path, initial_messages=initial_messages,
                          model=model, temperature=temperature,
                          system_prompt=system_prompt, raw=args.raw)
        return

    # ---- 无消息内容 → 交互模式 ----
    interactive_mode_with_doc(conv_path=conv_path, initial_messages=initial_messages,
                              model=model, temperature=temperature)


if __name__ == "__main__":
    main()