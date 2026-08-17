@echo off
title SermesAI 工作流模式
color 0A

:: SermesAI 工作流一键启动器（参数版）
:: 支持自定义参数，适合高级用户

set "PYTHON=C:\Users\18704\AppData\Local\DClaude\python\python.exe"
set "DIR=C:\Users\18704\Desktop\朋朋\SermesAI"

cd /d "%DIR%"

echo  SermesAI 工作流模式启动中...

"%PYTHON%" -c "
import sys, os
sys.path.insert(0, os.getcwd())

from sermesai.console import Style

print()
print(Style.CYAN + '╔' + '═' * 60 + '╗' + Style.RESET)
print(Style.CYAN + '║' + Style.RESET + Style.BOLD + '  SermesAI 工作流模式 — 多AI团队协作'.ljust(60) + Style.RESET + Style.CYAN + '║' + Style.RESET)
print(Style.CYAN + '╚' + '═' * 60 + '╝' + Style.RESET)
print()
print(f'  {Style.BOLD}领导:{Style.RESET} deepseek-v4-pro')
print(f'  {Style.BOLD}员工:{Style.RESET} 3-10人 (GPT / Claude / DeepSeek / Qwen 混编)')
print(f'  {Style.BOLD}汇报:{Style.RESET} claude-opus-4-6')
print(f'  {Style.BOLD}控制:{Style.RESET} [P]暂停 [R]恢复 [I]介入 [S]停止')
print(f'  {Style.DIM}12 个经济模型 | GPT / Claude / DeepSeek / Qwen{Style.RESET}')
print()

task = input('  ' + Style.BOLD + Style.GREEN + '请输入任务描述:' + Style.RESET + ' ').strip()
if task:
    print(f'  {Style.DIM}正在加载工作流引擎...{Style.RESET}')
    from sermesai.config import Config
    from sermesai.client import Client
    from sermesai.skills import Skills
    from sermesai.memory import Memory
    from sermesai.workflow import WorkflowEngine, run_workflow_interactive
    config = Config()
    client = Client(config)
    skills = Skills(config.weelink_dir / 'skills')
    memory = Memory(config.weelink_dir)
    engine = WorkflowEngine(config, client, skills, memory)
    run_workflow_interactive(engine, task=task, num_workers=3, auto_mode=True)
else:
    print('  已取消')
" 2>&1

echo.
echo 工作流已结束，按任意键关闭...
pause >nul