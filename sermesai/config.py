"""配置管理 — 加载/保存 .weelink_config.json"""

import json
import os
from pathlib import Path
from typing import Optional


def find_config_dir() -> Path:
    """从当前目录向上查找包含 .weelink_config.json 的目录"""
    cwd = Path.cwd()
    for parent in [cwd] + list(cwd.parents):
        if (parent / ".weelink_config.json").exists():
            return parent
    # 回退到当前目录
    return cwd


def get_default_config() -> dict:
    return {
        "api_key": os.environ.get("WEELINK_API_KEY", ""),
        "model": os.environ.get("WEELINK_MODEL", "deepseek-v4-pro"),
        "base_url": os.environ.get("WEELINK_BASE_URL", "https://api.weelinking.com/v1"),
        "image_api_key": os.environ.get("WEELINK_IMAGE_API_KEY", ""),
        "image_model": "gpt-image-2",
        "claude_api_key": os.environ.get("WEELINK_CLAUDE_API_KEY", ""),
        "deepseek_api_key": os.environ.get("WEELINK_DEEPSEEK_API_KEY", ""),
        "qwen_api_key": os.environ.get("WEELINK_QWEN_API_KEY", ""),
        "temperature": 0.7,
        "max_tokens": 100000,
        "port": 7879,
        "theme": "dark",
        "agent_mode": True,
        "custom_model": "",
        "qq_bot_url": "http://127.0.0.1:5700",
    }


class Config:
    """全局配置管理器"""

    def __init__(self, config_dir: Optional[Path] = None):
        self.config_dir = Path(config_dir) if config_dir else find_config_dir()
        self.config_file = self.config_dir / ".weelink_config.json"
        self.weelink_dir = self.config_dir / ".weelink"
        self._data = get_default_config()
        self._load()

    def _load(self):
        if self.config_file.exists():
            try:
                with open(self.config_file, encoding="utf-8") as f:
                    file_config = json.load(f)
                    self._data.update({k: v for k, v in file_config.items() if v})
            except Exception:
                pass
        # 环境变量覆盖
        env_map = {
            "WEELINK_API_KEY": "api_key",
            "WEELINK_MODEL": "model",
            "WEELINK_BASE_URL": "base_url",
            "WEELINK_IMAGE_API_KEY": "image_api_key",
            "WEELINK_CLAUDE_API_KEY": "claude_api_key",
            "WEELINK_DEEPSEEK_API_KEY": "deepseek_api_key",
            "WEELINK_QWEN_API_KEY": "qwen_api_key",
        }
        for env_key, config_key in env_map.items():
            val = os.environ.get(env_key)
            if val:
                self._data[config_key] = val

        # 确保目录存在
        self.weelink_dir.mkdir(parents=True, exist_ok=True)
        (self.weelink_dir / "conversations").mkdir(parents=True, exist_ok=True)
        (self.weelink_dir / "skills").mkdir(parents=True, exist_ok=True)
        (self.weelink_dir / "generated_images").mkdir(parents=True, exist_ok=True)

    def save(self):
        """保存当前配置到文件"""
        self.config_file.parent.mkdir(parents=True, exist_ok=True)
        with open(self.config_file, "w", encoding="utf-8") as f:
            json.dump(self._data, f, ensure_ascii=False, indent=2)

    def get(self, key: str, default=None):
        return self._data.get(key, default)

    def set(self, key: str, value):
        self._data[key] = value
        self.save()

    @property
    def api_key(self) -> str:
        return self._data.get("api_key", "")

    @property
    def model(self) -> str:
        return self._data.get("model", "deepseek-v4-pro")

    @property
    def base_url(self) -> str:
        return self._data.get("base_url", "https://api.weelinking.com/v1")

    @property
    def temperature(self) -> float:
        return float(self._data.get("temperature", 0.7))

    @property
    def max_tokens(self) -> int:
        return int(self._data.get("max_tokens", 100000))

    @property
    def agent_mode(self) -> bool:
        return bool(self._data.get("agent_mode", True))

    def get_model_api_key(self, model: str) -> str:
        """获取指定模型的 API Key"""
        # GPT 系列 (默认 api_key)
        gpt_models = ("gpt-5.6-sol", "gpt-5.6-terra")
        if model in gpt_models:
            return self._data.get("api_key", "")

        # 生图模型 (image_api_key)
        if model == "gpt-image-2":
            return self._data.get("image_api_key", "")

        # Claude 基础系列 (claude_api_key → deepseek_api_key 回退)
        claude_models = ("claude-opus-4-8", "claude-opus-4-7", "claude-opus-4-6")
        if model in claude_models:
            return self._data.get("claude_api_key", self._data.get("deepseek_api_key", ""))

        # Claude 思考系列 (仅 deepseek_api_key 可用)
        claude_thinking_models = ("claude-opus-4-8-thinking", "claude-opus-4-7-thinking", "claude-opus-4-6-thinking")
        if model in claude_thinking_models:
            return self._data.get("deepseek_api_key", "")

        # DeepSeek 系列 (deepseek_api_key)
        deepseek_models = ("deepseek-v4-pro", "deepseek-v4-flash")
        if model in deepseek_models:
            return self._data.get("deepseek_api_key", "")

        # Qwen 系列 (qwen_api_key → deepseek_api_key 回退)
        qwen_models = ("qwen3.7-plus",)
        if model in qwen_models:
            return self._data.get("qwen_api_key", self._data.get("deepseek_api_key", ""))

        # 回退
        return self._data.get("api_key", "")

    def __repr__(self):
        return f"Config(dir={self.config_dir}, model={self.model})"