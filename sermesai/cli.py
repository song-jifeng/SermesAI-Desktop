"""CLI 入口 — 命令行界面"""

import argparse
import json
import sys
import os
from pathlib import Path
from typing import Optional

from . import __version__
from .config import Config
from .client import Client
from .skills import Skills
from .memory import Memory
from .models import list_models, get_model_info
from .agent import run_agent, build_agent_system_prompt
from .console import (
    print_banner, print_user_msg, print_assistant_msg,
    print_streaming_start, print_streaming_chunk, print_streaming_end,
    print_tool_call, print_tool_result, print_skill_match,
    print_skill_step, print_error, print_info, print_system,
    input_prompt, confirm_tool, Style,
    clear_screen, print_workflow_header, print_workflow_dashboard,
    print_workflow_log, print_workflow_shortcuts, print_workflow_report,
)
from .workflow import WorkflowEngine, run_workflow_interactive


def build_cli() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="sermes",
        description="SermesAI — 命令行 AI Agent 框架",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
示例:
  sermes chat                  # 交互式聊天模式
  sermes ask "中国人口多少"     # 一次性提问
  sermes do "创建 python 脚本"  # Agent 模式执行任务
  sermes workflow              # 多AI团队工作流模式（交互式输入任务）
  sermes workflow "写一个Python Web应用" -w 5  # 5个员工并行执行
  sermes workflow "开发CLI工具" -L gpt-5.6-sol -W deepseek-v4-pro -a  # 自动模式
  sermes config show           # 查看配置
  sermes model list            # 列出可用模型
  sermes conv list             # 列出对话历史
        """,
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument("--config-dir", help="配置目录（包含 .weelink_config.json）")

    sub = parser.add_subparsers(dest="command", help="子命令")

    # chat - 交互式聊天
    chat_p = sub.add_parser("chat", help="交互式聊天模式")
    chat_p.add_argument("--model", "-m", help="模型名称")
    chat_p.add_argument("--no-agent", action="store_true", help="禁用 Agent 模式")
    chat_p.add_argument("--system", "-s", help="系统提示词")

    # ask - 一次性提问
    ask_p = sub.add_parser("ask", help="一次性提问")
    ask_p.add_argument("question", nargs="*", help="问题")
    ask_p.add_argument("--model", "-m", help="模型名称")
    ask_p.add_argument("--system", "-s", help="系统提示词")

    # do - Agent 模式执行任务
    do_p = sub.add_parser("do", help="Agent 模式执行任务")
    do_p.add_argument("task", nargs="*", help="任务描述")
    do_p.add_argument("--model", "-m", help="模型名称")
    do_p.add_argument("--max-iter", type=int, default=50, help="最大迭代次数")
    do_p.add_argument("--yes", "-y", action="store_true", help="自动确认工具调用")

    # config - 配置管理
    config_p = sub.add_parser("config", help="配置管理")
    config_p.add_argument("action", nargs="?", choices=["show", "set", "edit"], default="show")
    config_p.add_argument("key", nargs="?", help="配置键")
    config_p.add_argument("value", nargs="?", help="配置值")

    # model - 模型管理
    model_p = sub.add_parser("model", help="模型管理")
    model_p.add_argument("action", nargs="?", choices=["list", "info"], default="list")
    model_p.add_argument("name", nargs="?", help="模型名称")

    # conv - 对话管理
    conv_p = sub.add_parser("conv", help="对话管理")
    conv_p.add_argument("action", nargs="?", choices=["list", "show", "delete"], default="list")
    conv_p.add_argument("id", nargs="?", type=int, help="对话 ID")

    # workflow - 多AI团队工作流
    wf_p = sub.add_parser("workflow", help="多AI团队工作流模式", aliases=["wf"])
    wf_p.add_argument("task", nargs="*", help="任务描述")
    wf_p.add_argument("--workers", "-w", type=int, default=3, help="员工数量 (默认: 3)")
    wf_p.add_argument("--leader-model", "-L", help="领导模型 (默认: deepseek-v4-pro)")
    wf_p.add_argument("--worker-model", "-W", help="员工模型 (默认: deepseek-v4-flash)")
    wf_p.add_argument("--summarizer-model", "-S", help="汇报模型 (默认: claude-opus-4-6)")
    wf_p.add_argument("--auto", "-a", action="store_true", help="自动模式（无需确认）")
    wf_p.add_argument("--action", choices=["start", "status"], default="start",
                      help="操作 (默认: start)")

    return parser


def main():
    parser = build_cli()
    args = parser.parse_args()

    # 初始化核心组件
    config = Config(Path(args.config_dir) if args.config_dir else None)
    client = Client(config)
    skills = Skills(config.weelink_dir / "skills")
    memory = Memory(config.weelink_dir)

    if args.command == "chat" or args.command is None:
        cmd_chat(config, client, skills, memory, args)
    elif args.command == "ask":
        cmd_ask(config, client, skills, memory, args)
    elif args.command == "do":
        cmd_do(config, client, skills, memory, args)
    elif args.command == "config":
        cmd_config(config, args)
    elif args.command == "model":
        cmd_model(args)
    elif args.command == "conv":
        cmd_conv(config, args)
    elif args.command in ("workflow", "wf"):
        cmd_workflow(config, client, skills, memory, args)
    else:
        parser.print_help()


# ═══════════════════════════════════════════════════════════════════
# 命令实现
# ═══════════════════════════════════════════════════════════════════

def cmd_chat(config, client, skills, memory, args):
    """交互式聊天模式"""
    print_banner()
    model = args.model or config.model
    agent_mode = not args.no_agent and config.agent_mode
    system_prompt = args.system

    model_info = get_model_info(model, config)
    print_info(f"模型: {model_info['label']}  |  Agent: {'开' if agent_mode else '关'}  |  输入 /help 查看命令")

    messages = []
    if agent_mode:
        system_prompt = build_agent_system_prompt(skills, memory)
        messages.append({"role": "system", "content": system_prompt})
    elif system_prompt:
        messages.append({"role": "system", "content": system_prompt})

    while True:
        user_input = input_prompt()
        if not user_input:
            continue

        # 内置命令
        if user_input.startswith("/"):
            handle_slash_command(user_input, config, messages, model)
            continue

        print_user_msg(user_input)
        messages.append({"role": "user", "content": user_input})

        if agent_mode:
            _run_agent_chat(config, client, skills, memory, messages, model, user_input)
        else:
            _run_simple_chat(client, messages, model, config.temperature)


def cmd_ask(config, client, skills, memory, args):
    """一次性提问"""
    question = " ".join(args.question) if args.question else ""
    if not question:
        # 尝试从管道读取
        if not sys.stdin.isatty():
            question = sys.stdin.read().strip()
    if not question:
        print_error("请输入问题")
        return

    model = args.model or config.model
    system_prompt = args.system

    print_user_msg(question)
    messages = []
    if system_prompt:
        messages.append({"role": "system", "content": system_prompt})
    messages.append({"role": "user", "content": question})

    _run_simple_chat(client, messages, model, config.temperature)


def cmd_do(config, client, skills, memory, args):
    """Agent 模式执行任务"""
    task = " ".join(args.task) if args.task else ""
    if not task:
        if not sys.stdin.isatty():
            task = sys.stdin.read().strip()
    if not task:
        print_error("请输入任务描述")
        return

    model = args.model or config.model
    auto_confirm = args.yes

    print_info(f"Agent 模式执行任务 (模型: {model}, 最大迭代: {args.max_iter})")
    print_user_msg(task)

    # 构建 Agent 系统提示
    system_prompt = build_agent_system_prompt(skills, memory)
    messages = [{"role": "system", "content": system_prompt}]
    messages.append({"role": "user", "content": task})

    def on_msg(msg):
        if msg["type"] == "skill_match":
            print_skill_match(msg["skill"], msg["step_count"])
        elif msg["type"] == "skill_step":
            print_skill_step(msg["skill"], msg["step"], msg["total"], msg["tool"])
        elif msg["type"] == "tool_call":
            print_tool_call(msg["tool"], msg["args"])
        elif msg["type"] == "tool_result":
            print_tool_result(msg["tool"], msg.get("result", {}))

    def on_tool(name, args_dict, result):
        if not auto_confirm:
            if not confirm_tool(name, args_dict):
                print_system("用户取消")
                # 注入取消消息
                messages.append({"role": "tool", "tool_call_id": "cancelled", "content": json.dumps({"error": "用户取消操作"})})
                return

    try:
        print_streaming_start()
        summary = run_agent(
            messages=messages, client=client, skills=skills, memory=memory,
            model=model, temperature=config.temperature,
            max_iterations=args.max_iter,
            on_message=on_msg, on_tool_call=on_tool,
            user_message=task,
        )
        if summary:
            print_streaming_end()
            print_assistant_msg(summary)
        else:
            print_streaming_end()
    except KeyboardInterrupt:
        print_system("已停止")
    except Exception as e:
        print_error(f"执行错误: {e}")


def cmd_config(config, args):
    """配置管理"""
    if args.action == "show":
        print_info("当前配置")
        print(f"  配置目录: {config.config_dir}")
        print(f"  模型: {config.model}")
        print(f"  API地址: {config.base_url}")
        print(f"  温度: {config.temperature}")
        print(f"  最大Token: {config.max_tokens}")
        print(f"  Agent模式: {'开' if config.agent_mode else '关'}")
        # 隐藏完整 API Key
        for key in ["api_key", "image_api_key", "claude_api_key", "deepseek_api_key", "qwen_api_key"]:
            val = config.get(key, "")
            masked = val[:8] + "..." if len(val) > 12 else "(空)"
            print(f"  {key}: {masked}")
    elif args.action == "set":
        if not args.key or not args.value:
            print_error("请指定 key 和 value")
            return
        config.set(args.key, args.value)
        print_info(f"已设置 {args.key} = {args.value}")
    elif args.action == "edit":
        # 用记事本打开配置文件
        os.startfile(config.config_file)
        print_info("已打开配置文件")


def cmd_model(args):
    """模型管理"""
    if args.action == "list":
        models = list_models()
        print_info(f"可用模型 ({len(models)} 个)")
        for m in models:
            print(f"  {Style.BOLD}{m['id']}{Style.RESET}  {Style.DIM}{m['label']} ({m['provider']}, {m['category']}){Style.RESET}")
    elif args.action == "info":
        if not args.name:
            print_error("请指定模型名称")
            return
        info = get_model_info(args.name, None)
        if info:
            print_info(f"模型: {args.name}")
            for k, v in info.items():
                print(f"  {k}: {v}")
        else:
            print_error(f"未知模型: {args.name}")


def cmd_conv(config, args):
    """对话管理"""
    conv_dir = config.weelink_dir / "conversations"
    if args.action == "list":
        if not conv_dir.exists():
            print_info("暂无对话")
            return
        convs = []
        for f in sorted(conv_dir.glob("conv_*.md"), key=lambda x: x.stat().st_mtime, reverse=True):
            try:
                text = f.read_text(encoding="utf-8")
                fm = {}
                if text.startswith("---"):
                    end = text.find("---", 3)
                    if end != -1:
                        for line in text[3:end].strip().split("\n"):
                            if ":" in line:
                                k, _, v = line.partition(":")
                                fm[k.strip()] = v.strip()
                import re
                match = re.search(r"conv_(\d+)", f.stem)
                conv_id = int(match.group(1)) if match else 0
                convs.append({"id": conv_id, "title": fm.get("title", "无标题"), "created": fm.get("created", ""), "model": fm.get("model", "")})
            except Exception:
                continue
        if convs:
            print_info(f"对话历史 ({len(convs)} 个)")
            for c in convs[:20]:
                print(f"  #{c['id']:04d}  {c['title'][:50]}  {Style.DIM}{c['model']}  {c['created'][:10]}{Style.RESET}")
        else:
            print_info("暂无对话")
    elif args.action == "show":
        if not args.id:
            print_error("请指定对话 ID")
            return
        f = conv_dir / f"conv_{args.id:04d}.md"
        if f.exists():
            print_info(f"对话 #{args.id:04d}")
            print(f.read_text(encoding="utf-8")[:2000])
        else:
            print_error(f"对话 #{args.id:04d} 不存在")
    elif args.action == "delete":
        if not args.id:
            print_error("请指定对话 ID")
            return
        f = conv_dir / f"conv_{args.id:04d}.md"
        if f.exists():
            f.unlink()
            print_info(f"已删除对话 #{args.id:04d}")
        else:
            print_error(f"对话 #{args.id:04d} 不存在")


# ═══════════════════════════════════════════════════════════════════
# 内部辅助
# ═══════════════════════════════════════════════════════════════════

def _run_simple_chat(client, messages, model, temperature):
    """简单聊天（非 Agent）"""
    try:
        print_streaming_start()
        content, _ = client.chat(
            messages=messages, model=model, temperature=temperature,
            stream=True,
            on_chunk=print_streaming_chunk,
        )
        print_streaming_end()
        messages.append({"role": "assistant", "content": content})
    except KeyboardInterrupt:
        print_system("已停止")
    except Exception as e:
        print_error(f"请求失败: {e}")


def _run_agent_chat(config, client, skills, memory, messages, model, user_input):
    """Agent 聊天"""
    try:
        print_streaming_start()

        def on_msg(msg):
            if msg["type"] == "skill_match":
                print_skill_match(msg["skill"], msg["step_count"])
            elif msg["type"] == "skill_step":
                print_skill_step(msg["skill"], msg["step"], msg["total"], msg["tool"])

        def on_tool(name, args_dict, result):
            print_tool_call(name, json.dumps(args_dict))
            print_tool_result(name, result)

        summary = run_agent(
            messages=messages, client=client, skills=skills, memory=memory,
            model=model, temperature=config.temperature,
            on_message=on_msg, on_tool_call=on_tool,
            user_message=user_input,
        )
        print_streaming_end()
        if summary:
            print_assistant_msg(summary)
    except KeyboardInterrupt:
        print_system("已停止")
    except Exception as e:
        print_error(f"Agent 错误: {e}")


def handle_slash_command(cmd: str, config, messages, model):
    """处理斜杠命令"""
    cmd = cmd.lower().strip()

    if cmd == "/help" or cmd == "/h":
        print_info("命令列表")
        print(f"  {Style.BOLD}/help{Style.RESET} 或 /h      显示帮助")
        print(f"  {Style.BOLD}/clear{Style.RESET} 或 /c     清除对话")
        print(f"  {Style.BOLD}/model{Style.RESET} 或 /m     切换模型 (如: /model gpt-5.6-sol)")
        print(f"  {Style.BOLD}/exit{Style.RESET} 或 /q      退出")
        print(f"  {Style.BOLD}/save [name]{Style.RESET}     保存对话")
        print(f"  {Style.BOLD}/system{Style.RESET}          查看系统提示词")
        print(f"  {Style.BOLD}/models{Style.RESET}          列出可用模型")
    elif cmd == "/clear" or cmd == "/c":
        # 保留 system prompt
        system_msgs = [m for m in messages if m["role"] == "system"]
        messages.clear()
        messages.extend(system_msgs)
        print_system("对话已清除")
    elif cmd.startswith("/model") or cmd.startswith("/m "):
        parts = cmd.split(maxsplit=1)
        if len(parts) > 1:
            config.set("model", parts[1])
            print_system(f"模型已切换为: {parts[1]}")
        else:
            print_system(f"当前模型: {config.model}")
    elif cmd == "/exit" or cmd == "/q":
        print_system("再见！")
        sys.exit(0)
    elif cmd.startswith("/save"):
        # 保存对话到文件
        from . import console
        conv_dir = config.weelink_dir / "conversations"
        conv_dir.mkdir(parents=True, exist_ok=True)
        parts = cmd.split(maxsplit=1)
        name = parts[1] if len(parts) > 1 else f"conv_{len(list(conv_dir.glob('conv_*.md'))) + 1:04d}"
        path = conv_dir / f"{name}.md"
        # 简单保存
        content = f"---\ntitle: {name}\nmodel: {model}\ncreated: {__import__('datetime').datetime.now().isoformat()}\n---\n\n"
        for m in messages:
            if m["role"] != "system":
                content += f"## {m['role']}\n\n{m.get('content', '')}\n\n"
        path.write_text(content, encoding="utf-8")
        print_system(f"对话已保存: {path}")
    elif cmd == "/system":
        for m in messages:
            if m["role"] == "system":
                print_info("系统提示词")
                print(m["content"][:1000])
                break
    elif cmd == "/models":
        print_info("可用模型")
        for m in list_models():
            print(f"  {m['id']}  {Style.DIM}({m['label']}){Style.RESET}")
    else:
        print_error(f"未知命令: {cmd}  (输入 /help 查看帮助)")


# ═══════════════════════════════════════════════════════════════
# 工作流模式
# ═══════════════════════════════════════════════════════════════

def cmd_workflow(config, client, skills, memory, args):
    """多AI团队工作流模式"""
    task = " ".join(args.task) if args.task else ""
    if not task:
        # 尝试从管道读取
        if not sys.stdin.isatty():
            task = sys.stdin.read().strip()
    if not task:
        # 交互式输入任务
        print_banner()
        print_info("SermesAI 工作流模式 — 多AI团队协作")
        print(f"  领导模型: {args.leader_model or 'deepseek-v4-pro'}")
        print(f"  员工模型: {args.worker_model or 'deepseek-v4-flash'}")
        print(f"  员工数量: {args.workers}")
        print(f"  汇报模型: {args.summarizer_model or 'claude-opus-4-6'}")
        print(f"  自动模式: {'开' if args.auto else '关'}")
        print()
        try:
            task = input(f"{Style.BOLD}{Style.GREEN}请输入任务描述:{Style.RESET} ").strip()
        except (EOFError, KeyboardInterrupt):
            print_error("已取消")
            return
        if not task:
            print_error("任务描述不能为空")
            return

    # 创建引擎并运行
    engine = WorkflowEngine(config, client, skills, memory)
    result = run_workflow_interactive(
        engine=engine,
        task=task,
        num_workers=args.workers,
        leader_model=args.leader_model,
        worker_model=args.worker_model,
        summarizer_model=args.summarizer_model,
        auto_mode=args.auto,
    )

    # 保存工作流结果到文件
    try:
        report_dir = config.weelink_dir / "workflow_reports"
        report_dir.mkdir(parents=True, exist_ok=True)
        import datetime
        ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        report_file = report_dir / f"workflow_{ts}.md"
        report_content = f"""---
title: 工作流报告
task: {result['task']}
phase: {result['phase']}
elapsed: {result['elapsed']:.1f}s
workers: {result['worker_count']}
interventions: {result['interventions']}
created: {datetime.datetime.now().isoformat()}
---

## 任务
{result['task']}

## 执行情况
- 阶段: {result['phase']}
- 耗时: {result['elapsed']:.1f}秒
- 员工数: {result['worker_count']}
- 人类介入: {result['interventions']}次

## 子任务
"""
        for t in result['plan']:
            report_content += f"- [{t['status']}] {t['title']} ({t.get('assigned_to', '未分配')})\n"

        if result.get('review'):
            report_content += f"\n## 审查意见\n\n{result['review']}\n"

        if result.get('report'):
            report_content += f"\n## 最终报告\n\n{result['report']}\n"

        report_file.write_text(report_content, encoding="utf-8")
        print_info(f"报告已保存: {report_file}")
    except Exception as e:
        pass  # 保存失败不影响主流程


if __name__ == "__main__":
    main()