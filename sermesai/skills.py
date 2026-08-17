"""技能系统 (Skills) — 可复用的操作流程"""

import datetime
import json
import re
from pathlib import Path
from typing import Optional


class Skills:
    """技能管理器"""

    def __init__(self, skills_dir: Path):
        self.skills_dir = skills_dir
        self.skills_dir.mkdir(parents=True, exist_ok=True)

    def list_skills(self) -> list:
        """列出所有技能"""
        skills = []
        for f in sorted(self.skills_dir.glob("*.json"), key=lambda x: x.stat().st_mtime, reverse=True):
            try:
                skill = json.loads(f.read_text(encoding="utf-8"))
                skills.append({
                    "name": skill.get("name", f.stem),
                    "description": skill.get("description", ""),
                    "triggers": skill.get("triggers", []),
                    "usage_count": skill.get("usage_count", 0),
                    "version": skill.get("version", 1),
                    "created": skill.get("created", ""),
                    "step_count": len(skill.get("steps", [])),
                })
            except Exception:
                continue
        return skills

    def load_skill(self, name: str) -> Optional[dict]:
        """加载指定技能"""
        path = self.skills_dir / f"{name}.json"
        if path.exists():
            try:
                return json.loads(path.read_text(encoding="utf-8"))
            except Exception:
                return None
        # 尝试匹配文件名
        for f in self.skills_dir.glob("*.json"):
            if f.stem == name:
                try:
                    return json.loads(f.read_text(encoding="utf-8"))
                except Exception:
                    return None
        return None

    def save_skill(self, name: str, description: str, triggers: list, steps: list) -> dict:
        """保存技能"""
        now = datetime.datetime.now().isoformat()
        path = self.skills_dir / f"{name}.json"
        skill = {
            "name": name, "description": description, "triggers": triggers,
            "steps": steps, "created": now, "updated": now,
            "usage_count": 0, "version": 1,
        }
        if path.exists():
            try:
                existing = json.loads(path.read_text(encoding="utf-8"))
                skill["version"] = existing.get("version", 0) + 1
                skill["usage_count"] = existing.get("usage_count", 0)
                skill["created"] = existing.get("created", now)
            except Exception:
                pass
        path.write_text(json.dumps(skill, ensure_ascii=False, indent=2), encoding="utf-8")
        return skill

    def increment_usage(self, name: str):
        """增加技能使用次数"""
        path = self.skills_dir / f"{name}.json"
        if path.exists():
            try:
                skill = json.loads(path.read_text(encoding="utf-8"))
                skill["usage_count"] = skill.get("usage_count", 0) + 1
                skill["updated"] = datetime.datetime.now().isoformat()
                path.write_text(json.dumps(skill, ensure_ascii=False, indent=2), encoding="utf-8")
            except Exception:
                pass

    def delete_skill(self, name: str) -> bool:
        """删除技能"""
        path = self.skills_dir / f"{name}.json"
        if path.exists():
            path.unlink()
            return True
        for f in self.skills_dir.glob("*.json"):
            if f.stem == name:
                f.unlink()
                return True
        return False

    def match_skill(self, user_message: str) -> Optional[dict]:
        """匹配用户输入与技能触发词，返回最匹配的技能"""
        user_lower = user_message.lower()
        best_skill = None
        best_score = 0
        for f in self.skills_dir.glob("*.json"):
            try:
                skill = json.loads(f.read_text(encoding="utf-8"))
                triggers = skill.get("triggers", [])
                score = 0
                for trigger in triggers:
                    if re.search(
                        r'(?:^|[\s,，。.！!？?、；;：:])' + re.escape(trigger.lower()) + r'(?:$|[\s,，。.！!？?、；;：:])',
                        user_lower
                    ):
                        score += 1
                if score > 0 and score > best_score:
                    best_score = score
                    best_skill = skill
            except Exception:
                continue
        return best_skill