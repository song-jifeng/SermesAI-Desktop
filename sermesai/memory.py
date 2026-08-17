"""持久记忆系统 (Memory) — USER.md & MEMORY.md"""

from pathlib import Path


class Memory:
    """跨会话持久记忆管理器"""

    def __init__(self, memory_dir: Path):
        self.memory_dir = memory_dir
        self.memory_dir.mkdir(parents=True, exist_ok=True)
        self.user_file = memory_dir / "USER.md"
        self.memory_file = memory_dir / "MEMORY.md"
        for f in [self.user_file, self.memory_file]:
            if not f.exists():
                f.write_text("", encoding="utf-8")

    def _read(self, filepath: Path) -> str:
        try:
            return filepath.read_text(encoding="utf-8").strip()
        except Exception:
            return ""

    def _write(self, filepath: Path, content: str) -> bool:
        try:
            filepath.write_text(content.strip(), encoding="utf-8")
            return True
        except Exception:
            return False

    def _truncate(self, text: str, max_len: int) -> str:
        """按句子边界截断"""
        if len(text) <= max_len:
            return text
        cut = text[-max_len:]
        dot = cut.find("。")
        nl = cut.find("\n")
        boundary = dot if dot > 0 else (nl if nl > 0 else 0)
        return cut[boundary:] if boundary > 0 else cut

    def remember(self, target: str, content: str):
        """保存信息到记忆"""
        filepath = self.user_file if target == "user" else self.memory_file
        max_len = 1500 if target == "user" else 2500
        current = self._read(filepath)
        new_content = (current + "\n" + content).strip() if current else content
        new_content = self._truncate(new_content, max_len)
        self._write(filepath, new_content)

    def recall(self, target: str = "all") -> dict:
        """读取记忆"""
        result = {}
        if target in ("user", "all"):
            result["user"] = self._read(self.user_file) or "暂无用户记忆"
        if target in ("memory", "all"):
            result["memory"] = self._read(self.memory_file) or "暂无环境记忆"
        return result

    def get_user_memory(self) -> str:
        return self._read(self.user_file)

    def get_agent_memory(self) -> str:
        return self._read(self.memory_file)