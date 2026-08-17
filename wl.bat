@echo off
REM ⚠️ 请先设置环境变量 WEELINK_API_KEY，或复制 .weelink_config.json.example 为 .weelink_config.json
set WEELINK_MODEL=gpt-5.6-sol
set WEELINK_BASE_URL=https://api.weelinking.com/v1
set WEELINK_IMAGE_MODEL=gpt-image-2
python "%~dp0weelink.py" %*