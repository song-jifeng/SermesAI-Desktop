"""Agent 循环 — Think → Act → Observe → Repeat"""

import json
from typing import Callable, Optional

from .client import Client
from .tools import execute_tool_call, get_agent_tools
from .skills import Skills
from .memory import Memory


def build_agent_system_prompt(skills: Skills, memory: Memory) -> str:
    """构建 Agent 系统提示词 — 类似 Hermes 的动态 Prompt 组装"""
    user_mem = memory.get_user_memory()
    agent_mem = memory.get_agent_memory()

    prompt = """你是 SermesAI 的智能助手，拥有操作电脑和持续学习的能力。

## 核心工具
1. read_file — 读取电脑上任何文件的内容
2. write_file — 创建或修改文件（自动创建父目录）
3. list_directory — 浏览文件系统目录
4. execute_command — 在终端运行命令（支持任何系统命令）
5. get_file_info — 查看文件或目录的属性
6. open_url — 在系统默认浏览器中打开网址

## 技能系统 (Skill System)
你可以将成功的多步骤操作流程保存为"技能"(Skill)，并在未来遇到类似任务时直接复用。
- save_skill: 完成任务后，将操作步骤保存为可复用的技能
- list_skills: 查看已保存的技能列表
- delete_skill: 删除不再需要的技能

当用户提出请求时，系统会自动匹配已保存的技能。如果匹配成功，将直接执行技能中的步骤。

## 记忆系统 (Persistent Memory)
你有跨会话的持久记忆，能记住用户偏好和环境事实。
- remember: 保存信息到记忆（user=用户偏好，memory=环境事实）
- recall: 读取已保存的记忆

## 工作方式
1. 当用户需要操作电脑、读写文件、运行代码或执行命令时，请主动使用相应工具
2. 每次使用工具后，根据结果决定下一步操作，直到完成用户的需求
3. 完成复杂任务后，考虑是否保存为技能供未来复用
4. 发现重要的用户偏好或环境事实时，使用 remember 保存
"""
    if user_mem:
        prompt += f"\n## 关于用户的记忆\n{user_mem}\n"
    if agent_mem:
        prompt += f"\n## 环境事实与经验\n{agent_mem}\n"

    skills_list = skills.list_skills()
    if skills_list:
        prompt += f"\n## 已保存的技能 (共{len(skills_list)}个，仅显示前10个)\n"
        for s in skills_list[:10]:
            triggers = ", ".join(s["triggers"][:3])
            prompt += f"- {s['name']}: {s['description']} (触发词: {triggers})\n"
        prompt += "使用 list_skills 工具查看全部技能。\n"

    return prompt


def run_agent(
    messages: list,
    client: Client,
    skills: Skills,
    memory: Memory,
    model: Optional[str] = None,
    temperature: Optional[float] = None,
    max_iterations: int = 50,
    on_message: Optional[Callable[[dict], None]] = None,
    on_tool_call: Optional[Callable[[str, dict, str], None]] = None,
    user_message: str = "",
) -> str:
    """运行 Agent 循环

    Args:
        messages: 消息列表
        client: AI 客户端
        skills: 技能管理器
        memory: 记忆管理器
        model: 模型名称
        temperature: 温度
        max_iterations: 最大迭代次数
        on_message: 消息回调，接收 {"type": "text"/"tool"/"error", ...}
        on_tool_call: 工具调用回调，接收 (tool_name, args, result)
        user_message: 用户原始输入（用于技能匹配）

    Returns:
        最终回复文本
    """
    model = model or client.config.model
    temperature = temperature if temperature is not None else client.config.temperature

    # 第一步：尝试匹配技能
    matched_skill = skills.match_skill(user_message)
    if matched_skill:
        steps = matched_skill.get("steps", [])
        skill_name = matched_skill.get("name", "unknown")
        if on_message:
            on_message({"type": "skill_match", "skill": skill_name, "step_count": len(steps)})
        skills.increment_usage(skill_name)

        # 执行技能步骤
        for i, step in enumerate(steps):
            tool_name = step.get("tool", "")
            tool_args = step.get("arguments", {})
            if on_message:
                on_message({"type": "skill_step", "skill": skill_name, "step": i + 1, "total": len(steps), "tool": tool_name})

            # 构造 FakeToolCall
            class FakeFunc: name = tool_name; arguments = json.dumps(tool_args)
            class FakeTC: function = FakeFunc(); id = f"skill_{i}"

            result = execute_tool_call(FakeTC(), skills, memory)
            if on_tool_call:
                on_tool_call(tool_name, tool_args, result)

            messages.append({"role": "assistant", "content": f"(技能 {skill_name} 步骤 {i+1}/{len(steps)})",
                             "tool_calls": [{"id": f"skill_{i}", "type": "function", "function": {"name": tool_name, "arguments": json.dumps(tool_args)}}]})
            messages.append({"role": "tool", "tool_call_id": f"skill_{i}", "content": json.dumps(result, ensure_ascii=False)})

        if on_message:
            on_message({"type": "skill_done", "skill": skill_name})

        # 技能执行完后，让 AI 总结结果
        try:
            tools = [t for t in get_agent_tools() if t["function"]["name"] not in ("save_skill", "list_skills", "delete_skill", "remember", "recall")]
            content, _ = client.chat(messages=messages, model=model, temperature=temperature, stream=False, tools=tools, tool_choice="none")
            summary = content or ""
            messages.append({"role": "assistant", "content": summary})
            return summary
        except Exception:
            return ""

    # 标准 Agent Loop
    tools = get_agent_tools()
    for iteration in range(max_iterations):
        try:
            content, tool_calls = client.chat(
                messages=messages, model=model, temperature=temperature,
                stream=False, tools=tools, tool_choice="auto",
            )
        except Exception as e:
            error_str = str(e).lower()
            if "tool" in error_str or "function" in error_str or "not supported" in error_str:
                # 模型不支持工具调用，回退到普通聊天
                content, _ = client.chat(messages=messages, model=model, temperature=temperature, stream=False)
                messages.append({"role": "assistant", "content": content})
                return content
            raise

        if tool_calls:
            messages.append({"role": "assistant", "content": content or "", "tool_calls": [
                {"id": tc.id, "type": "function", "function": {"name": tc.function.name, "arguments": tc.function.arguments}}
                for tc in tool_calls
            ]})
            for tc in tool_calls:
                if on_message:
                    on_message({"type": "tool_call", "tool": tc.function.name, "args": tc.function.arguments})

                result = execute_tool_call(tc, skills, memory)
                if on_tool_call:
                    on_tool_call(tc.function.name, json.loads(tc.function.arguments), result)

                result_str = json.dumps(result, ensure_ascii=False)
                messages.append({"role": "tool", "tool_call_id": tc.id, "content": result_str})
        else:
            messages.append({"role": "assistant", "content": content})
            return content

    return "已达到最大迭代次数，任务可能未完成。"