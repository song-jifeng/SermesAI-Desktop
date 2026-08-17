@echo off
title SermesAI - 多模型AI助手
cd /d "%~dp0"

REM ⚠️ 请先设置环境变量，或复制 .weelink_config.json.example 为 .weelink_config.json 并填入你的 API Key

set WEELINK_MODEL=gpt-5.6-sol
set WEELINK_BASE_URL=https://api.weelinking.com/v1
set WEELINK_IMAGE_MODEL=gpt-image-2

echo.
echo   ===========================================
echo     SermesAI
echo     多模型 AI 个人桌面助手
echo     支持 GPT-5.6-Sol / Claude Opus 4.8
echo     DeepSeek V4 Pro / Qwen 3.7 Plus
echo     GPT-Image-2 文生图 + 图生图
echo     Agent 文件操作 + 命令执行
echo   ===========================================
echo.
echo   正在启动服务...
echo   浏览器将在 2 秒后自动打开
echo   如果浏览器未打开，请手动访问:
echo   http://127.0.0.1:7879
echo.
echo   按 Ctrl+C 停止服务
echo.
python "app.py"
pause