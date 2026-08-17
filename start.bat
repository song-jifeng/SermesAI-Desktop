@echo off
title Weelink AI Desktop - 多模型AI助手
cd /d "D:\WeelinkAI"

set WEELINK_API_KEY=sk-KUCiQXHzvrpMMBJFArIRIH8Ird6rFDwEL6Y8PQ3PFLQMEgNN
set WEELINK_MODEL=gpt-5.6-sol
set WEELINK_BASE_URL=https://api.weelinking.com/v1
set WEELINK_IMAGE_API_KEY=sk-nWnmdLrDdU2YCUdy5MLgIs1tc40THT6V0mZ16N4m2JumFyWA
set WEELINK_IMAGE_MODEL=gpt-image-2

echo.
echo   ===========================================
echo     Weelink AI Desktop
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
"C:\Users\18704\AppData\Local\DClaude\python\python" "D:\WeelinkAI\app.py"
pause