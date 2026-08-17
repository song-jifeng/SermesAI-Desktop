#!/usr/bin/env bash
# ============================================================
# SermesAI 工具安装脚本 - 自动配置环境变量和快捷命令
# ============================================================
# 用法: bash setup.sh
#       或者直接 source 本文件
# 注意: 请先设置 WEELINK_API_KEY 环境变量
# ============================================================

WEELINK_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BASH_CONFIG="$HOME/.bashrc"

# 1. 创建 weelink 可执行脚本
WEELINK_BIN="/usr/local/bin/wl"
if [ -d "/usr/local/bin" ]; then
    cat > "$WEELINK_BIN" << 'EXEC'
#!/usr/bin/env bash
PYTHON_SCRIPT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/weelink.py"
export WEELINK_MODEL="${WEELINK_MODEL:-gpt-5.6-sol}"
export WEELINK_BASE_URL="${WEELINK_BASE_URL:-https://api.weelinking.com/v1}"
export OPENAI_API_KEY="$WEELINK_API_KEY"
export OPENAI_BASE_URL="$WEELINK_BASE_URL"
exec python3 "$PYTHON_SCRIPT" "$@"
EXEC
    chmod +x "$WEELINK_BIN"
    echo "已创建: $WEELINK_BIN"
else
    echo "提示: /usr/local/bin 不存在，将使用别名方式"
fi

# 2. 添加到 ~/.bashrc
BASHRC_ENTRY='
# === SermesAI 工具配置 ===
export WEELINK_MODEL="gpt-5.6-sol"
export WEELINK_BASE_URL="https://api.weelinking.com/v1"
export OPENAI_API_KEY="$WEELINK_API_KEY"
export OPENAI_BASE_URL="$WEELINK_BASE_URL"

# 快捷命令
alias wl="python3 /usr/local/bin/wl"
alias wq="wl chat"
alias ws="wl stream"
alias wi="wl interactive"
alias wm="wl models"
alias wh="wl history"
alias we="wl env"
# ================================
'

if grep -q "WEELINK_API_KEY" "$BASH_CONFIG" 2>/dev/null; then
    echo "环境变量已存在于 $BASH_CONFIG，跳过"
else
    echo "$BASHRC_ENTRY" >> "$BASH_CONFIG"
    echo "已添加到 $BASH_CONFIG"
fi

# 3. 立即生效
echo ""
echo "=========================================="
echo "  SermesAI 工具安装完成！"
echo "=========================================="
echo ""
echo "使用方法:"
echo "  wl chat \"你好\"          # 单次对话"
echo "  wl stream \"你好\"        # 流式输出"
echo "  wl interactive          # 交互模式"
echo "  wl models               # 查看模型列表"
echo "  wl info                 # 查看配置信息"
echo "  wl env                  # 查看环境变量"
echo ""
echo "  wq \"你好\"               # 快速提问"
echo "  ws \"你好\"               # 快速流式"
echo "  wi                      # 交互模式"
echo "  wm                      # 模型列表"
echo "  wh                      # 历史记录"
echo ""
echo "或者: python3 weelink.py --help"
echo ""

# 尝试加载到当前 shell
export WEELINK_MODEL="gpt-5.6-sol"
export WEELINK_BASE_URL="https://api.weelinking.com/v1"
export OPENAI_API_KEY="$WEELINK_API_KEY"
export OPENAI_BASE_URL="$WEELINK_BASE_URL"

alias wl="python3 /usr/local/bin/wl"
alias wq="wl chat"
alias ws="wl stream"
alias wi="wl interactive"
alias wm="wl models"
alias wh="wl history"
alias we="wl env"

echo "环境变量和别名已加载到当前 shell"
echo "请执行: source ~/.bashrc   (永久生效)"