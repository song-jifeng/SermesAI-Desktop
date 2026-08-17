@echo off
REM ============================================================
REM SermesAI 快捷命令 - Windows CMD 版本
REM ============================================================
REM 用法: wl chat "你好"
REM       wl stream "你好"
REM 请先设置 WEELINK_API_KEY 环境变量
REM ============================================================

set WEELINK_MODEL=gpt-5.6-sol
set WEELINK_BASE_URL=https://api.weelinking.com/v1

set OPENAI_BASE_URL=%WEELINK_BASE_URL%

python "%~dp0weelink.py" %*