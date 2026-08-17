#!/usr/bin/env bash
# SermesAI 快捷命令 - 基于文档的持久化对话系统
# 默认自动继续上次对话，像 Hermes/DClaw 一样自然
#
# 使用前请设置环境变量:
#   export WEELINK_API_KEY="your-api-key-here"
# 或复制 .weelink_config.json.example 为 .weelink_config.json

export WEELINK_MODEL="${WEELINK_MODEL:-gpt-5.6-sol}"
export WEELINK_BASE_URL="${WEELINK_BASE_URL:-https://api.weelinking.com/v1}"

# OpenAI 兼容变量（让其他工具也能用）
export OPENAI_API_KEY="$WEELINK_API_KEY"
export OPENAI_BASE_URL="$WEELINK_BASE_URL"

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PYTHON_SCRIPT="$SCRIPT_DIR/weelink.py"

# 主命令
wl() {
    python3 "$PYTHON_SCRIPT" "$@"
}

# 快捷方式
wq() {
    python3 "$PYTHON_SCRIPT" "$@"
}

# 别名
alias wl='wl'
alias wq='wq'

echo "SermesAI 工具已加载!"
echo "  模型: $WEELINK_MODEL"
echo ""
echo "用法:"
echo "  wl \"你好\"         快速提问（自动继续上次对话）"
echo "  wl                 进入交互模式"
echo "  wl --new \"你好\"   强制新建对话"
echo "  wl --list          查看所有对话"
echo "  wl --load 3 \"继续\" 加载指定对话"
echo "  wl models          查看模型列表"
echo "  wl info            查看配置"
echo "  echo \"文本\" | wl \"总结\"  管道输入"
echo ""