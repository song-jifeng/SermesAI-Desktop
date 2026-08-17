#!/usr/bin/env bash
# SermesAI Desktop - 启动桌面应用
#
# 使用前请设置环境变量:
#   export WEELINK_API_KEY="your-api-key-here"

export WEELINK_MODEL="${WEELINK_MODEL:-gpt-5.6-sol}"
export WEELINK_BASE_URL="${WEELINK_BASE_URL:-https://api.weelinking.com/v1}"

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

echo ""
echo "  ╔══════════════════════════════════════════╗"
echo "  ║     SermesAI Desktop                     ║"
echo "  ║     多模型 AI 个人桌面助手               ║"
echo "  ╚══════════════════════════════════════════╝"
echo ""
echo "  模型: $WEELINK_MODEL"
echo "  地址: http://127.0.0.1:7879"
echo ""

python3 "$SCRIPT_DIR/app.py"