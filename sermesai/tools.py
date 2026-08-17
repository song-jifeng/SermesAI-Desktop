"""工具系统 — 让 AI 能操作电脑和读写文件"""

import json
import os
import subprocess
import sys
import datetime
from typing import Any


# ============================================================
# 工具定义（OpenAI Tool Call 格式）
# ============================================================
TOOL_DEFINITIONS = [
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
                "required": ["path"],
            },
        },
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
                    "content": {"type": "string", "description": "要写入的文件内容"},
                },
                "required": ["path", "content"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_directory",
            "description": "列出指定目录下的所有文件和文件夹",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "要列出的目录绝对路径"},
                },
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "execute_command",
            "description": "在系统终端中执行命令并返回输出结果。注意：禁止执行危险命令（格式化、删除系统文件、关机等）",
            "parameters": {
                "type": "object",
                "properties": {
                    "command": {"type": "string", "description": "要执行的系统命令，如 dir、python script.py、npm install 等"},
                    "cwd": {"type": "string", "description": "可选，命令执行的工作目录"},
                },
                "required": ["command"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_file_info",
            "description": "获取文件或目录的详细信息（大小、修改时间、类型等）",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "文件或目录的绝对路径"},
                },
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "open_url",
            "description": "在系统默认浏览器中打开指定网址",
            "parameters": {
                "type": "object",
                "properties": {
                    "url": {"type": "string", "description": "要打开的网址，如 https://www.baidu.com"},
                },
                "required": ["url"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "save_skill",
            "description": "将当前成功的操作步骤保存为一个可复用的技能",
            "parameters": {
                "type": "object",
                "properties": {
                    "name": {"type": "string", "description": "技能名称，简短英文"},
                    "description": {"type": "string", "description": "技能描述"},
                    "triggers": {"type": "array", "items": {"type": "string"}, "description": "触发关键词列表"},
                    "steps": {"type": "array", "items": {"type": "object"}, "description": "操作步骤列表"},
                },
                "required": ["name", "description", "triggers", "steps"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_skills",
            "description": "列出所有已保存的可复用技能",
            "parameters": {
                "type": "object",
                "properties": {
                    "filter": {"type": "string", "description": "可选，按关键词过滤技能"},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "delete_skill",
            "description": "删除指定的技能",
            "parameters": {
                "type": "object",
                "properties": {
                    "name": {"type": "string", "description": "要删除的技能名称"},
                },
                "required": ["name"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "remember",
            "description": "记住一条关于用户偏好或环境事实的信息，将写入持久记忆",
            "parameters": {
                "type": "object",
                "properties": {
                    "target": {"type": "string", "enum": ["user", "memory"], "description": "user=用户偏好，memory=环境事实"},
                    "content": {"type": "string", "description": "要记住的内容"},
                },
                "required": ["target", "content"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "recall",
            "description": "读取持久记忆中的信息，包括用户偏好和环境事实",
            "parameters": {
                "type": "object",
                "properties": {
                    "target": {"type": "string", "enum": ["user", "memory", "all"], "description": "user=用户偏好，memory=环境事实，all=全部"},
                },
                "required": ["target"],
            },
        },
    },
]

# 危险命令黑名单
DANGEROUS_COMMANDS = [
    "format", "del /f", "rd /s", "rmdir /s",
    "rm -rf /", "rm -r /", "shutdown",
    "diskpart",
]


def execute_tool_call(tool_call: Any, skills_module=None, memory_module=None) -> dict:
    """执行工具调用并返回结果"""
    name = tool_call.function.name
    try:
        args = json.loads(tool_call.function.arguments)
    except json.JSONDecodeError:
        return {"error": "参数解析失败"}

    try:
        if name == "read_file":
            return _tool_read_file(args)
        elif name == "write_file":
            return _tool_write_file(args)
        elif name == "list_directory":
            return _tool_list_directory(args)
        elif name == "execute_command":
            return _tool_execute_command(args)
        elif name == "get_file_info":
            return _tool_get_file_info(args)
        elif name == "open_url":
            return _tool_open_url(args)
        elif name == "save_skill" and skills_module:
            return _tool_save_skill(args, skills_module)
        elif name == "list_skills" and skills_module:
            return _tool_list_skills(args, skills_module)
        elif name == "delete_skill" and skills_module:
            return _tool_delete_skill(args, skills_module)
        elif name == "remember" and memory_module:
            return _tool_remember(args, memory_module)
        elif name == "recall" and memory_module:
            return _tool_recall(args, memory_module)
        else:
            return {"error": f"未知工具: {name}"}
    except subprocess.TimeoutExpired:
        return {"error": "命令执行超时（30秒限制）"}
    except FileNotFoundError as e:
        return {"error": f"文件或目录不存在: {e}", "error_type": "not_found"}
    except PermissionError as e:
        return {"error": f"权限不足: {e}", "error_type": "permission_denied"}
    except Exception as e:
        return {"error": f"执行错误: {e}"}


def _tool_read_file(args: dict) -> dict:
    path = args["path"]
    if not os.path.exists(path):
        return {"error": f"文件不存在: {path}"}
    if os.path.isdir(path):
        return {"error": f"路径是目录: {path}"}
    max_size = 10 * 1024 * 1024
    if os.path.getsize(path) > max_size:
        return {"error": f"文件过大 ({round(os.path.getsize(path)/1024/1024, 1)} MB)，超过 10MB 限制"}
    with open(path, "r", encoding="utf-8", errors="replace") as f:
        content = f.read()
    return {"result": content, "path": path, "size": len(content)}


def _tool_write_file(args: dict) -> dict:
    path = args["path"]
    content = args["content"]
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(content)
    return {"result": f"文件已写入: {path}", "path": path, "size": len(content)}


def _tool_list_directory(args: dict) -> dict:
    path = args["path"]
    if not os.path.exists(path):
        return {"error": f"目录不存在: {path}"}
    if not os.path.isdir(path):
        return {"error": f"路径不是目录: {path}"}
    items = []
    for item in sorted(os.listdir(path)):
        item_path = os.path.join(path, item)
        try:
            is_dir = os.path.isdir(item_path)
            size = os.path.getsize(item_path) if not is_dir else 0
            mtime = datetime.datetime.fromtimestamp(os.path.getmtime(item_path)).isoformat()
        except Exception:
            is_dir = False; size = 0; mtime = ""
        items.append({"name": item, "type": "directory" if is_dir else "file", "size": size, "modified": mtime})
    return {"result": items, "path": path, "count": len(items)}


def _tool_execute_command(args: dict) -> dict:
    command = args["command"]
    cmd_lower = command.lower()
    for d in DANGEROUS_COMMANDS:
        if d in cmd_lower:
            return {"error": f"命令被安全策略拦截: '{d}'", "returncode": -1}
    cwd = args.get("cwd", None)
    result = subprocess.run(command, shell=True, capture_output=True, text=True, timeout=30, cwd=cwd)
    output = result.stdout or ""
    if result.stderr:
        output += "\nSTDERR: " + result.stderr if result.stderr else ""
    max_output = 100 * 1024
    if len(output) > max_output:
        output = output[:max_output] + f"\n...(输出已截断，原始 {len(output)} 字符)"
    return {"result": output or "(命令执行完成，无输出)", "returncode": result.returncode, "command": command}


def _tool_get_file_info(args: dict) -> dict:
    path = args["path"]
    if not os.path.exists(path):
        return {"error": f"路径不存在: {path}"}
    st = os.stat(path)
    return {"result": {
        "path": path, "type": "directory" if os.path.isdir(path) else "file",
        "size": st.st_size,
        "modified": datetime.datetime.fromtimestamp(st.st_mtime).isoformat(),
        "created": datetime.datetime.fromtimestamp(st.st_ctime).isoformat(),
    }}


def _tool_open_url(args: dict) -> dict:
    import webbrowser
    url = args.get("url", "https://www.baidu.com")
    try:
        if sys.platform == "win32":
            os.startfile(url)
        else:
            webbrowser.open(url)
        return {"result": f"已在浏览器中打开: {url}"}
    except Exception as e:
        return {"error": f"打开失败: {e}"}


def _tool_save_skill(args: dict, skills_module) -> dict:
    skill = skills_module.save_skill(
        args["name"], args["description"], args["triggers"], args.get("steps", [])
    )
    return {"result": f"技能已保存: {args['name']} (v{skill['version']})"}


def _tool_list_skills(args: dict, skills_module) -> dict:
    skills = skills_module.list_skills()
    filter_text = args.get("filter", "").lower()
    if filter_text:
        skills = [s for s in skills if filter_text in s["name"].lower() or filter_text in s["description"].lower()]
    return {"result": skills, "count": len(skills)}


def _tool_delete_skill(args: dict, skills_module) -> dict:
    if skills_module.delete_skill(args["name"]):
        return {"result": f"技能已删除: {args['name']}"}
    return {"error": f"技能不存在: {args['name']}"}


def _tool_remember(args: dict, memory_module) -> dict:
    target = args.get("target", "memory")
    content = args.get("content", "")
    memory_module.remember(target, content)
    return {"result": "已记住", "target": target}


def _tool_recall(args: dict, memory_module) -> dict:
    target = args.get("target", "all")
    result = memory_module.recall(target)
    return {"result": result}


def get_agent_tools() -> list:
    """获取 Agent 模式下的工具列表"""
    return TOOL_DEFINITIONS