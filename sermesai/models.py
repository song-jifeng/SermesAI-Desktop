"""模型注册表 — 多模型支持（Weelink 实际价格筛选）"""

from typing import Optional


# 模型注册表 — 用户确认的 Weelink 可调用模型
# 筛选标准：每 Mtoken 输出价格 ≤ 25 元人民币（用户确认）
# 生图模型无条件保留
MODEL_REGISTRY = {
    # ========== GPT 系列 (使用 api_key) ==========
    "gpt-5.6-sol":     {"provider": "weelink", "type": "chat", "category": "language", "label": "GPT-5.6-Sol", "tier": "旗舰"},
    "gpt-5.6-terra":   {"provider": "weelink", "type": "chat", "category": "language", "label": "GPT-5.6-Terra", "tier": "旗舰"},

    # ========== 生图模型 (保留，使用 image_api_key) ==========
    "gpt-image-2":     {"provider": "weelink", "type": "image", "category": "image", "label": "GPT-Image-2", "tier": "高级"},

    # ========== Claude 系列 (使用 deepseek_api_key / claude_api_key) ==========
    "claude-opus-4-8": {"provider": "weelink", "type": "chat", "category": "language", "label": "Claude Opus 4.8", "tier": "旗舰"},
    "claude-opus-4-8-thinking": {"provider": "weelink", "type": "chat", "category": "language", "label": "Claude Opus 4.8 (思考)", "tier": "旗舰"},
    "claude-opus-4-7": {"provider": "weelink", "type": "chat", "category": "language", "label": "Claude Opus 4.7", "tier": "旗舰"},
    "claude-opus-4-7-thinking": {"provider": "weelink", "type": "chat", "category": "language", "label": "Claude Opus 4.7 (思考)", "tier": "旗舰"},
    "claude-opus-4-6": {"provider": "weelink", "type": "chat", "category": "language", "label": "Claude Opus 4.6", "tier": "高级"},
    "claude-opus-4-6-thinking": {"provider": "weelink", "type": "chat", "category": "language", "label": "Claude Opus 4.6 (思考)", "tier": "高级"},

    # ========== DeepSeek 系列 (使用 deepseek_api_key) ==========
    "deepseek-v4-pro":   {"provider": "weelink", "type": "chat", "category": "language", "label": "DeepSeek V4 Pro", "tier": "高级"},
    "deepseek-v4-flash": {"provider": "weelink", "type": "chat", "category": "language", "label": "DeepSeek V4 Flash", "tier": "经济"},

    # ========== Qwen 系列 (使用 deepseek_api_key / qwen_api_key) ==========
    "qwen3.7-plus":     {"provider": "weelink", "type": "chat", "category": "language", "label": "Qwen 3.7 Plus", "tier": "高级"},
}

# 模型类别兼容性
CATEGORY_COMPAT = {
    "language": {"chat": True, "agent": True, "vision": False, "image_gen": False},
    "image":    {"chat": False, "agent": False, "vision": False, "image_gen": True},
}

# 模型按梯队分组的标签
TIER_GROUPS = {
    "旗舰": "flag",
    "高级": "high",
    "中级": "mid",
    "经济": "low",
}


def check_compat(model: str, feature: str) -> tuple:
    """检查模型是否支持某个功能，返回 (ok, reason)"""
    info = MODEL_REGISTRY.get(model, {"category": "language"})
    cat = info.get("category", "language")
    rules = CATEGORY_COMPAT.get(cat, CATEGORY_COMPAT["language"])
    if rules.get(feature, False):
        return True, ""
    hints = {
        "agent": "该模型不支持 Agent 模式（工具调用），请切换为语言模型",
        "vision": "该模型不支持图片识别",
        "image_gen": "该模型不是生图模型",
    }
    return False, hints.get(feature, "该模型不支持此功能")


def get_model_info(model: str, config) -> dict:
    """获取模型配置（API Key、地址、类型、标签）"""
    info = dict(MODEL_REGISTRY.get(model, {"category": "language", "label": model, "type": "chat", "tier": "中级"}))
    info["api_key"] = config.get_model_api_key(model) if config else ""
    info["base_url"] = config.base_url if config else ""
    return info


def list_models(category: Optional[str] = None, tier: Optional[str] = None) -> list:
    """列出可用模型

    Args:
        category: 按类别过滤 (language/image)
        tier: 按梯队过滤 (旗舰/高级/中级/经济)
    """
    models = []
    for mid, info in MODEL_REGISTRY.items():
        if category and info.get("category") != category:
            continue
        if tier and info.get("tier") != tier:
            continue
        models.append({
            "id": mid,
            "label": info["label"],
            "provider": info["provider"],
            "type": info["type"],
            "category": info["category"],
            "tier": info.get("tier", ""),
        })
    return models