"""终端 UI — 彩色输出、流式显示、交互式提示"""

import sys
import io

# 修复 Windows 编码
if sys.platform == "win32":
    if sys.stdout is not None:
        sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8', errors='replace')
    if sys.stderr is not None:
        sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding='utf-8', errors='replace')

import shutil
from datetime import datetime
from typing import Optional


# ANSI 颜色
class Style:
    BOLD = "\033[1m"
    DIM = "\033[2m"
    ITALIC = "\033[3m"
    RESET = "\033[0m"
    # 前景色
    RED = "\033[31m"
    GREEN = "\033[32m"
    YELLOW = "\033[33m"
    BLUE = "\033[34m"
    MAGENTA = "\033[35m"
    CYAN = "\033[36m"
    WHITE = "\033[37m"
    GRAY = "\033[90m"
    # 亮色
    LRED = "\033[91m"
    LGREEN = "\033[92m"
    LYELLOW = "\033[93m"
    LBLUE = "\033[94m"
    LMAGENTA = "\033[95m"
    LCYAN = "\033[96m"


def _ts() -> str:
    return datetime.now().strftime("%H:%M:%S")


def print_banner():
    """打印启动横幅"""
    width = min(shutil.get_terminal_size().columns, 80)
    print()
    print(Style.CYAN + "╔" + "═" * (width - 2) + "╗" + Style.RESET)
    print(Style.CYAN + "║" + Style.RESET + Style.BOLD + "  SermesAI ".center(width - 4) + Style.RESET + Style.CYAN + "║" + Style.RESET)
    print(Style.CYAN + "║" + Style.RESET + Style.DIM + "  命令行 AI Agent 框架  ".center(width - 4) + Style.RESET + Style.CYAN + "║" + Style.RESET)
    print(Style.CYAN + "╚" + "═" * (width - 2) + "╝" + Style.RESET)
    print()


def print_user_msg(msg: str):
    """打印用户消息"""
    print(f"\n{Style.BOLD}{Style.GREEN}┌─ You [{_ts()}]{Style.RESET}")
    for line in msg.strip().split("\n"):
        print(f"{Style.GREEN}│{Style.RESET} {line}")
    print(f"{Style.GREEN}└─{Style.RESET}\n")


def print_assistant_msg(msg: str):
    """打印助手消息"""
    print(f"\n{Style.BOLD}{Style.BLUE}┌─ SermesAI [{_ts()}]{Style.RESET}")
    for line in msg.strip().split("\n"):
        print(f"{Style.BLUE}│{Style.RESET} {line}")
    print(f"{Style.BLUE}└─{Style.RESET}\n")


def print_streaming_start():
    """开始流式输出"""
    print(f"\n{Style.BOLD}{Style.BLUE}┌─ SermesAI [{_ts()}]{Style.RESET}")


def print_streaming_chunk(chunk: str):
    """打印流式块"""
    sys.stdout.write(chunk)
    sys.stdout.flush()


def print_streaming_end():
    """结束流式输出"""
    print(f"\n{Style.BLUE}└─{Style.RESET}\n")


def print_tool_call(tool_name: str, args_str: str):
    """打印工具调用"""
    print(f"\n{Style.YELLOW}[Tool] 使用工具: {Style.BOLD}{tool_name}{Style.RESET}")
    try:
        import json
        args = json.loads(args_str)
        for k, v in args.items():
            val = str(v)[:200]
            print(f"{Style.YELLOW}   {k}: {Style.DIM}{val}{Style.RESET}")
    except Exception:
        print(f"{Style.YELLOW}   args: {Style.DIM}{args_str[:200]}{Style.RESET}")


def print_tool_result(tool_name: str, result: dict):
    """打印工具结果"""
    if "error" in result:
        print(f"{Style.RED}  !! 错误: {result['error']}{Style.RESET}")
    elif "result" in result:
        r = result["result"]
        if isinstance(r, str):
            r = r[:300]
            print(f"{Style.GREEN}  OK {r}{Style.RESET}")
        elif isinstance(r, list):
            print(f"{Style.GREEN}  OK 返回 {len(r)} 项{Style.RESET}")
        elif isinstance(r, dict):
            print(f"{Style.GREEN}  ✓ {json.dumps(r, ensure_ascii=False)[:200]}{Style.RESET}")
    else:
        print(f"{Style.GRAY}  → {str(result)[:200]}{Style.RESET}")
    print()


def print_skill_match(skill_name: str, step_count: int):
    print(f"\n{Style.MAGENTA}[Skill] 匹配技能: {Style.BOLD}{skill_name}{Style.RESET} ({step_count} 步)")
    print()


def print_skill_step(skill_name: str, step: int, total: int, tool: str):
    print(f"{Style.MAGENTA}  [{step}/{total}] {tool}...{Style.RESET}")


def print_error(msg: str):
    print(f"\n{Style.RED}!! {msg}{Style.RESET}\n")


def print_info(msg: str):
    print(f"\n{Style.CYAN}:: {msg}{Style.RESET}\n")


def print_system(msg: str):
    print(f"\n{Style.DIM}{Style.GRAY}** {msg}{Style.RESET}\n")


def input_prompt() -> str:
    """获取用户输入"""
    try:
        return input(f"\n{Style.BOLD}{Style.GREEN}❯{Style.RESET} ").strip()
    except (EOFError, KeyboardInterrupt):
        return ""


def confirm_tool(tool_name: str, args: dict) -> bool:
    """询问用户是否允许工具调用"""
    arg_str = "  ".join(f"{k}={v}" for k, v in args.items())[:150]
    try:
        resp = input(f"{Style.YELLOW}允许 {tool_name}({arg_str})? [Y/n] {Style.RESET}").strip().lower()
        return resp != "n"
    except (EOFError, KeyboardInterrupt):
        return False


# ═══════════════════════════════════════════════════════════════
# 工作流模式 UI
# ═══════════════════════════════════════════════════════════════

def clear_screen():
    """清屏"""
    sys.stdout.write("\033[2J\033[H")
    sys.stdout.flush()


def print_workflow_header():
    """打印工作流模式标题"""
    width = min(shutil.get_terminal_size().columns, 90)
    print()
    print(Style.CYAN + "╔" + "═" * (width - 2) + "╗" + Style.RESET)
    print(Style.CYAN + "║" + Style.RESET + Style.BOLD + "  SermesAI 工作流模式 ".ljust(width - 4) + Style.RESET + Style.CYAN + "║" + Style.RESET)
    print(Style.CYAN + "║" + Style.RESET + Style.DIM + "  多AI团队协作 · 人类随时介入调控".center(width - 4) + Style.RESET + Style.CYAN + "║" + Style.RESET)
    print(Style.CYAN + "╚" + "═" * (width - 2) + "╝" + Style.RESET)
    print()


def print_workflow_dashboard(status: dict):
    """打印工作流仪表盘"""
    if not status:
        return

    width = min(shutil.get_terminal_size().columns, 90)
    phase = status.get("phase", "?")
    task = status.get("task", "")
    elapsed = status.get("elapsed", 0)
    progress = status.get("progress", 0)
    done = status.get("done_tasks", 0)
    failed = status.get("failed_tasks", 0)
    total = status.get("total_tasks", 0)
    workers = status.get("workers", [])

    # 阶段标签
    phase_labels = {
        "planning": ("规划中", Style.YELLOW),
        "working": ("执行中", Style.LBLUE),
        "reviewing": ("审查中", Style.MAGENTA),
        "reporting": ("汇报中", Style.CYAN),
        "done": ("已完成", Style.GREEN),
        "stopped": ("已停止", Style.RED),
        "paused": ("已暂停", Style.YELLOW),
        "idle": ("等待中", Style.GRAY),
    }
    phase_label, phase_color = phase_labels.get(phase, (phase, Style.WHITE))

    # 任务信息
    print(f"  {Style.BOLD}任务:{Style.RESET} {task[:60]}")
    print(f"  {Style.BOLD}阶段:{Style.RESET} {phase_color}{phase_label}{Style.RESET}  {Style.DIM}|{Style.RESET}  "
          f"{Style.BOLD}进度:{Style.RESET} {progress:.0f}%  {Style.DIM}|{Style.RESET}  "
          f"{Style.BOLD}耗时:{Style.RESET} {elapsed:.1f}s  {Style.DIM}|{Style.RESET}  "
          f"{Style.BOLD}任务:{Style.RESET} {done}/{total} ({Style.RED}{failed}失败{Style.RESET})")

    # 进度条
    bar_width = width - 20
    filled = int(bar_width * progress / 100)
    empty = bar_width - filled
    bar = "█" * filled + "░" * empty
    print(f"  {Style.DIM}进度:{Style.RESET} {Style.GREEN}{bar}{Style.RESET} {progress:.0f}%")

    # 员工状态
    if workers:
        print()
        print(f"  {Style.BOLD}{Style.CYAN}团队状态 ({len(workers)} 人){Style.RESET}")
        worker_status_icons = {
            "idle": ("○", Style.GRAY),
            "busy": ("●", Style.LBLUE),
            "done": ("✓", Style.GREEN),
            "error": ("✗", Style.RED),
        }
        for w in workers:
            icon, wcolor = worker_status_icons.get(w.get("status", "idle"), ("?", Style.GRAY))
            task_name = w.get("task", "")
            if task_name:
                task_info = f"  {Style.DIM}任务:{task_name[:40]}{Style.RESET}"
            else:
                task_info = ""
            print(f"  {wcolor}{icon}{Style.RESET} {Style.BOLD}{w.get('name', '?')}{Style.RESET} "
                  f"({Style.DIM}{w.get('role', '')} | {w.get('model', '')}{Style.RESET}){task_info}")

    print()


def print_workflow_log(logs: list):
    """打印工作流日志"""
    if not logs:
        return

    print(f"  {Style.BOLD}{Style.DIM}日志{Style.RESET}")
    # 显示最近 15 条
    for entry in logs[-15:]:
        print(f"  {Style.GRAY}{entry}{Style.RESET}")
    print()


def print_workflow_shortcuts():
    """打印键盘快捷键"""
    print(f"  {Style.DIM}{'─' * 60}{Style.RESET}")
    print(f"  {Style.BOLD}[P]{Style.RESET}暂停  "
          f"{Style.BOLD}[R]{Style.RESET}恢复  "
          f"{Style.BOLD}[I]{Style.RESET}介入  "
          f"{Style.BOLD}[S]{Style.RESET}停止  "
          f"{Style.BOLD}[Q]{Style.RESET}退出  "
          f"{Style.DIM}| 按 I 后输入指令，Enter 确认{Style.RESET}")
    print()


def print_workflow_report(report: str):
    """打印工作流最终报告"""
    if not report:
        return
    print(f"  {Style.BOLD}{Style.GREEN}══════════════════ 最终报告 ══════════════════{Style.RESET}")
    print()
    for line in report.strip().split("\n"):
        print(f"  {line}")
    print()
    print(f"  {Style.BOLD}{Style.GREEN}═══════════════════════════════════════════════{Style.RESET}")
    print()