"""多AI团队工作流模式 — 模拟人类团队协作

架构:
  Leader (经理)     → 规划任务、分配、审查 (强模型)
  Workers (员工)   → 执行子任务、可并行 (经济模型)
  Summarizer (汇报) → 汇总结果、生成报告 (平衡模型)
  Human (你)       → 随时介入调控、暂停/恢复/停止

工作流:
  PLANNING → WORKING → REVIEWING → REPORTING → DONE
     ↑          ↑          ↑            ↑
     └── 人类可随时介入 ──┘
"""

import json
import re
import time
import threading
import sys
from enum import Enum
from dataclasses import dataclass, field
from typing import Optional, Callable, Any

from .client import Client
from .tools import execute_tool_call, get_agent_tools
from . import models as model_registry


class WorkflowPhase(Enum):
    """工作流阶段"""
    IDLE = "idle"
    PLANNING = "planning"       # 领导规划阶段
    WORKING = "working"         # 员工执行阶段
    REVIEWING = "reviewing"     # 领导审查阶段
    REPORTING = "reporting"     # 总结汇报阶段
    DONE = "done"              # 完成
    STOPPED = "stopped"        # 已停止
    PAUSED = "paused"          # 已暂停


@dataclass
class SubTask:
    """子任务"""
    id: int
    title: str
    description: str
    assigned_to: str = ""
    status: str = "pending"  # pending | running | done | failed
    result: str = ""
    error: str = ""
    started_at: float = 0.0
    completed_at: float = 0.0


@dataclass
class WorkerInfo:
    """员工信息"""
    id: int
    name: str
    model: str
    role: str
    current_task: Optional[SubTask] = None
    total_tasks: int = 0
    completed_tasks: int = 0
    status: str = "idle"  # idle | busy | done | error


class WorkflowEngine:
    """多AI团队工作流引擎 — 模拟人类团队协作"""

    # 默认角色与模型配置 — 多模型家族混编团队
    ROLE_CONFIG = {
        "leader": {
            "model": "deepseek-v4-pro",
            "title": "技术经理",
            "temperature": 0.7,
            "system_prompt": (
                "你是技术经理/架构师，是整个团队的负责人。"
                "你的职责是：\n"
                "1. 理解用户需求，将任务分解为具体的子任务\n"
                "2. 分配子任务给团队成员\n"
                "3. 审查团队的工作成果\n"
                "4. 确保质量和进度\n\n"
                "你经验丰富、决策果断，能够准确把握项目方向。"
            ),
        },
        "worker": {
            "model": "deepseek-v4-pro",
            "title": "开发者",
            "temperature": 0.5,
            "system_prompt": (
                "你是团队中的一名AI开发者，负责执行具体的开发任务。"
                "你拥有完整的工具使用能力，可以读写文件、执行命令、浏览目录等。\n\n"
                "你的工作方式：\n"
                "1. 收到任务后直接开始执行\n"
                "2. 使用工具完成实际工作\n"
                "3. 完成后输出执行结果摘要\n"
                "4. 遇到问题主动报告\n\n"
                "你效率高、执行力强，专注于完成任务。"
            ),
        },
        "summarizer": {
            "model": "claude-opus-4-6",
            "title": "技术文档工程师",
            "temperature": 0.6,
            "system_prompt": (
                "你是技术文档工程师，负责将团队的工作成果整理为结构清晰、内容完整的报告。\n\n"
                "你的工作方式：\n"
                "1. 收集所有已完成的工作成果\n"
                "2. 分析工作质量和完成度\n"
                "3. 生成结构化的最终报告\n"
                "4. 提出后续改进建议\n\n"
                "你注重细节、条理清晰，擅长将复杂信息整理为易于理解的文档。"
            ),
        },
    }

    # 员工模型池 — 每个员工用不同模型，发挥各家所长
    # 所有模型均为 Weelink 可调用，价格 ≤ 25 元/百万token
    WORKER_MODEL_POOL = [
        "deepseek-v4-pro",           # DeepSeek 编程强
        "qwen3.7-plus",              # Qwen 中文理解强
        "deepseek-v4-flash",         # DeepSeek 快速经济
        "gpt-5.6-sol",               # GPT 旗舰通用
        "gpt-5.6-terra",             # GPT 旗舰推理
        "claude-opus-4-8",           # Claude 旗舰
        "claude-opus-4-7",           # Claude 强推理
        "claude-opus-4-6",           # Claude 均衡
        "claude-opus-4-8-thinking",  # Claude 深度思考
        "claude-opus-4-7-thinking",  # Claude 深度思考
    ]

    def __init__(self, config: Any, client: Client, skills=None, memory=None):
        self.config = config
        self.client = client
        self.skills = skills
        self.memory = memory

        # 工作流状态
        self.phase = WorkflowPhase.IDLE
        self.task = ""
        self.plan: list[SubTask] = []
        self.workers: list[WorkerInfo] = []
        self.review_result = ""
        self.final_report = ""
        self.start_time = 0.0
        self.logs: list[str] = []
        self.num_workers = 3
        self.auto_mode = False
        self.intervention_history: list[str] = []

        # 模型配置
        self.leader_model = ""
        self.worker_model = ""
        self.summarizer_model = ""

        # 控制事件
        self._pause_event = threading.Event()
        self._pause_event.set()
        self._stop_event = threading.Event()
        self._intervention_msg: Optional[str] = None
        self._lock = threading.Lock()

        # 回调
        self.on_update: Optional[Callable[[dict], None]] = None
        self.on_log: Optional[Callable[[str], None]] = None

    # ──────────────────────────────────────────────
    # 公共接口
    # ──────────────────────────────────────────────

    def start(self, task: str, num_workers: int = 3,
              leader_model: str = None, worker_model: str = None,
              summarizer_model: str = None, auto_mode: bool = False) -> dict:
        """启动工作流

        Args:
            task: 任务描述
            num_workers: 员工数量
            leader_model: 领导模型
            worker_model: 员工模型
            summarizer_model: 总结模型
            auto_mode: 自动模式（无需人工确认）

        Returns:
            最终结果字典
        """
        self.task = task
        self.num_workers = num_workers
        self.auto_mode = auto_mode
        self.start_time = time.time()
        self._stop_event.clear()
        self._pause_event.set()
        self.logs = []
        self.plan = []
        self.intervention_history = []

        # 解析模型配置
        self.leader_model = leader_model or self.ROLE_CONFIG["leader"]["model"]
        self.worker_model = worker_model or self.ROLE_CONFIG["worker"]["model"]
        self.summarizer_model = summarizer_model or self.ROLE_CONFIG["summarizer"]["model"]

        # 创建员工 — 每个员工用不同模型，发挥各家所长
        self.workers = []
        role_names = ["前端开发", "后端开发", "全栈开发", "数据库开发", "测试开发", "DevOps", "安全工程师", "UI开发"]
        for i in range(num_workers):
            # 从模型池轮询分配，确保多样性
            w_model = self.WORKER_MODEL_POOL[i % len(self.WORKER_MODEL_POOL)]
            # 如果用户指定了统一的 worker_model，则全部使用该模型
            if worker_model:
                w_model = worker_model
            role = role_names[i % len(role_names)]
            self.workers.append(WorkerInfo(
                id=i + 1,
                name=f"员工{i+1}",
                model=w_model,
                role=f"{role}",
            ))

        self._log(f"工作流启动: {task}")
        self._log(f"领导: {self.leader_model} | 员工: {num_workers}x {self.worker_model} | 汇报: {self.summarizer_model}")
        self._notify()

        # 执行四个阶段
        try:
            self._phase_planning()
            if self._stop_event.is_set():
                return self._finalize()

            self._phase_working()
            if self._stop_event.is_set():
                return self._finalize()

            self._phase_reviewing()
            if self._stop_event.is_set():
                return self._finalize()

            self._phase_reporting()
        except Exception as e:
            self._log(f"工作流异常: {e}")
            import traceback
            self._log(traceback.format_exc())

        return self._finalize()

    def pause(self):
        """暂停工作流"""
        self._pause_event.clear()
        self._log("已暂停 | 按 R 恢复 | 按 I 介入")
        self._notify()

    def resume(self):
        """恢复工作流"""
        self._pause_event.set()
        self._log("已恢复")
        self._notify()

    def stop(self):
        """停止工作流"""
        self._stop_event.set()
        self._pause_event.set()
        self._log("正在停止...")
        self._notify()

    def intervene(self, message: str):
        """人类介入调控"""
        with self._lock:
            self._intervention_msg = message
            self.intervention_history.append(message)
        self._log(f"人类介入: {message}")
        self._notify()

    def get_status(self) -> dict:
        """获取当前状态"""
        elapsed = time.time() - self.start_time if self.start_time else 0
        total = len(self.plan)
        done = sum(1 for t in self.plan if t.status == "done")
        failed = sum(1 for t in self.plan if t.status == "failed")

        return {
            "phase": self.phase.value,
            "task": self.task,
            "elapsed": elapsed,
            "total_tasks": total,
            "done_tasks": done,
            "failed_tasks": failed,
            "progress": (done / total * 100) if total > 0 else 0,
            "workers": [
                {
                    "name": w.name,
                    "model": w.model,
                    "role": w.role,
                    "status": w.status,
                    "task": w.current_task.title if w.current_task else "",
                    "done": w.completed_tasks,
                    "total": w.total_tasks,
                }
                for w in self.workers
            ],
            "plan": [{"title": t.title, "status": t.status, "assigned_to": t.assigned_to} for t in self.plan],
            "logs": self.logs[-15:],
            "review": self.review_result[:200] if self.review_result else "",
            "interventions": len(self.intervention_history),
        }

    # ──────────────────────────────────────────────
    # 阶段1: 领导规划 (PLANNING)
    # ──────────────────────────────────────────────

    def _phase_planning(self):
        """领导规划阶段 — 将任务分解为子任务"""
        self.phase = WorkflowPhase.PLANNING
        self._notify()

        # 检查是否有用户介入
        intervention = self._check_intervention()

        prompt = self.ROLE_CONFIG["leader"]["system_prompt"] + "\n\n"

        if intervention:
            prompt += f"## 人类介入指示\n{intervention}\n\n"

        prompt += f"""## 当前任务
{self.task}

## 要求
请将上述任务分解为具体的子任务，每个子任务应该是独立的、可执行的。

## 输出格式（只输出JSON，不要其他内容）
```json
[
  {{"title": "子任务标题（简短）", "description": "子任务详细描述，包括具体要做什么、用什么工具、预期产出"}},
  ...
]
```

子任务数量建议在 3-8 个之间，不要太多也不要太少。"""

        content, _ = self.client.chat(
            messages=[{"role": "user", "content": prompt}],
            model=self.leader_model,
            temperature=self.ROLE_CONFIG["leader"]["temperature"],
            stream=False,
        )

        # 解析 JSON 规划
        tasks = self._parse_json_list(content)
        if not tasks:
            self._log("规划解析失败，使用默认分解")
            tasks = [{"title": self.task, "description": self.task}]

        self.plan = []
        for i, t in enumerate(tasks):
            if isinstance(t, str):
                t = {"title": t, "description": t}
            self.plan.append(SubTask(
                id=i + 1,
                title=t.get("title", f"子任务 {i+1}"),
                description=t.get("description", t.get("title", f"子任务 {i+1}")),
            ))

        self._log(f"规划完成: {len(self.plan)} 个子任务")
        for t in self.plan:
            self._log(f"  [{t.id}] {t.title}")

    # ──────────────────────────────────────────────
    # 阶段2: 员工执行 (WORKING)
    # ──────────────────────────────────────────────

    def _phase_working(self):
        """员工执行阶段 — 并行执行子任务"""
        self.phase = WorkflowPhase.WORKING
        self._notify()

        if not self.plan:
            self._log("没有子任务需要执行")
            return

        # 分配任务
        self._assign_tasks()

        # 启动员工线程（并行执行）
        threads = []
        for worker in self.workers:
            if worker.current_task:
                t = threading.Thread(target=self._run_worker, args=(worker,), daemon=True)
                threads.append(t)
                t.start()

        # 等待所有员工完成
        while any(t.is_alive() for t in threads):
            self._pause_event.wait()  # 暂停检查
            if self._stop_event.is_set():
                self._log("正在等待员工停止...")
                break
            time.sleep(0.1)

        self._log("所有子任务执行完毕")
        self._notify()

    def _assign_tasks(self):
        """分配任务给员工"""
        free_workers = list(self.workers)
        task_queue = list(self.plan)

        # 轮询分配
        while task_queue and free_workers:
            worker = free_workers.pop(0)
            task = task_queue.pop(0)
            worker.current_task = task
            task.status = "running"
            task.assigned_to = worker.name
            worker.total_tasks += 1
            self._log(f"分配 [{task.id}] {task.title} -> {worker.name}")

        # 多余的 workers 保持空闲
        for w in free_workers:
            w.status = "idle"

        # 如果还有剩余任务
        if task_queue:
            self._log(f"注意: 还有 {len(task_queue)} 个任务未分配（员工数不足）")

    def _run_worker(self, worker: WorkerInfo):
        """运行单个员工的 Agent 循环（线程目标函数）"""
        task = worker.current_task
        if not task:
            return

        worker.status = "busy"
        task.started_at = time.time()
        self._log(f"{worker.name} 开始执行: {task.title}")

        # 构建系统提示
        system_prompt = self.ROLE_CONFIG["worker"]["system_prompt"] + "\n\n"
        system_prompt += f"""## 你的身份
你是 {worker.name}，团队中的{worker.role}。

## 当前任务
{task.title}

## 任务详情
{task.description}

## 可用工具
你可以使用以下工具来完成任务:
- read_file: 读取文件内容
- write_file: 创建或修改文件（自动创建目录）
- list_directory: 浏览文件系统
- execute_command: 执行命令（Python、Git、npm等）
- get_file_info: 查看文件属性
- open_url: 在浏览器中打开网址

## 要求
1. 直接执行，不要长篇规划
2. 使用工具完成实际工作
3. 完成后输出 "任务完成: <结果摘要>"
4. 遇到无法解决的问题时输出 "任务失败: <原因>"
5. 保持专注，一个任务一个任务完成"""

        # 检查是否有介入消息
        intervention = self._check_intervention()
        if intervention:
            system_prompt += f"\n\n## 人类介入指示\n{intervention}"

        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": f"请执行任务: {task.title}\n\n{task.description}"},
        ]

        tools = get_agent_tools()
        max_iter = 20

        for iteration in range(max_iter):
            # 检查停止
            if self._stop_event.is_set():
                task.status = "failed"
                task.error = "工作流被停止"
                worker.status = "error"
                return

            # 检查暂停
            self._pause_event.wait()

            try:
                content, tool_calls = self.client.chat(
                    messages=messages,
                    model=worker.model,
                    temperature=self.ROLE_CONFIG["worker"]["temperature"],
                    stream=False,
                    tools=tools,
                    tool_choice="auto",
                )
            except Exception as e:
                task.status = "failed"
                task.error = str(e)
                worker.status = "error"
                self._log(f"{worker.name} 出错: {e}")
                return

            if tool_calls:
                messages.append({
                    "role": "assistant",
                    "content": content or "",
                    "tool_calls": [
                        {"id": tc.id, "type": "function", "function": {"name": tc.function.name, "arguments": tc.function.arguments}}
                        for tc in tool_calls
                    ],
                })
                for tc in tool_calls:
                    result = execute_tool_call(tc, self.skills, self.memory)
                    result_str = json.dumps(result, ensure_ascii=False)
                    messages.append({"role": "tool", "tool_call_id": tc.id, "content": result_str})
                    self._notify()
            else:
                task.result = content or ""
                task.status = "done"
                task.completed_at = time.time()
                worker.status = "done"
                worker.completed_tasks += 1
                self._log(f"{worker.name} 完成: {task.title}")
                self._notify()
                return

        # 达到最大迭代次数
        task.status = "failed"
        task.error = "达到最大迭代次数(20)"
        worker.status = "error"
        self._log(f"{worker.name} 未完成: {task.title} (迭代超限)")

    # ──────────────────────────────────────────────
    # 阶段3: 领导审查 (REVIEWING)
    # ──────────────────────────────────────────────

    def _phase_reviewing(self):
        """领导审查阶段 — 审查工作成果"""
        self.phase = WorkflowPhase.REVIEWING
        self._notify()

        done_tasks = [t for t in self.plan if t.status == "done"]
        failed_tasks = [t for t in self.plan if t.status == "failed"]

        if not done_tasks:
            self._log("没有成功完成的任务可供审查")
            self.review_result = "无任务完成"
            return

        results_summary = []
        for t in done_tasks:
            result_preview = (t.result or "")[:500]
            results_summary.append(f"### {t.id}. {t.title} (由{t.assigned_to}完成)\n\n{result_preview}")

        intervention = self._check_intervention()

        # 构建失败任务部分
        failed_section = ""
        if failed_tasks:
            failed_items = "\n".join(f"- {t.title}: {t.error}" for t in failed_tasks)
            failed_section = f"## 失败的任务\n以下任务未能完成:\n{failed_items}\n"

        # 构建介入部分
        intervention_section = ""
        if intervention:
            intervention_section = f"## 人类介入指示\n{intervention}\n"

        prompt = self.ROLE_CONFIG["leader"]["system_prompt"] + "\n\n"
        prompt += f"""## 审查任务
原始需求: {self.task}

## 已完成的工作
{chr(10).join(results_summary)}

{failed_section}
{intervention_section}
## 审查要求
请从以下方面审查工作成果:
1. 完成度: 是否满足原始需求？
2. 质量: 代码/文档质量如何？
3. 完整性: 是否有遗漏？
4. 整体评价: 1-10分

请给出简洁、具体的审查意见。"""

        content, _ = self.client.chat(
            messages=[{"role": "user", "content": prompt}],
            model=self.leader_model,
            temperature=self.ROLE_CONFIG["leader"]["temperature"],
            stream=False,
        )

        self.review_result = content
        self._log("审查完成")
        self._notify()

    # ──────────────────────────────────────────────
    # 阶段4: 总结汇报 (REPORTING)
    # ──────────────────────────────────────────────

    def _phase_reporting(self):
        """总结汇报阶段 — 生成最终报告"""
        self.phase = WorkflowPhase.REPORTING
        self._notify()

        done_tasks = [t for t in self.plan if t.status == "done"]
        failed_tasks = [t for t in self.plan if t.status == "failed"]
        elapsed = time.time() - self.start_time

        results_detail = []
        for t in done_tasks:
            results_detail.append(f"### {t.id}. {t.title}\n\n执行人: {t.assigned_to}\n耗时: {t.completed_at - t.started_at:.1f}s\n\n{(t.result or '')[:1000]}")

        intervention = self._check_intervention()

        # 构建失败任务部分
        failed_section = ""
        if failed_tasks:
            failed_items = "\n".join(f"- {t.title}: {t.error}" for t in failed_tasks)
            failed_section = f"## 失败任务\n{failed_items}\n"

        # 构建人类反馈部分
        intervention_section = ""
        if intervention:
            intervention_section = f"## 人类反馈\n{intervention}\n"

        prompt = self.ROLE_CONFIG["summarizer"]["system_prompt"] + "\n\n"
        prompt += f"""## 项目信息
项目: {self.task}
执行时间: {elapsed:.1f} 秒
团队规模: {self.num_workers} 名员工
完成子任务: {len(done_tasks)}/{len(self.plan)}

## 完成详情
{chr(10).join(results_detail)}

{failed_section}
## 审查意见
{self.review_result if self.review_result else '无'}

{intervention_section}
## 报告要求
请生成一份结构化的最终报告，包含:
1. 项目概述 — 任务背景和执行概要
2. 完成情况 — 每个子任务的完成状态
3. 成果展示 — 关键产出物
4. 质量评估 — 整体质量评分和改进建议
5. 总结与建议 — 后续工作建议

使用 Markdown 格式，清晰易读。"""

        content, _ = self.client.chat(
            messages=[{"role": "user", "content": prompt}],
            model=self.summarizer_model,
            temperature=self.ROLE_CONFIG["summarizer"]["temperature"],
            stream=False,
        )

        self.final_report = content
        self.phase = WorkflowPhase.DONE
        self._log("报告生成完成")
        self._notify()

    # ──────────────────────────────────────────────
    # 内部辅助方法
    # ──────────────────────────────────────────────

    def _check_intervention(self) -> str:
        """检查是否有新的介入消息，返回消息内容（消费掉）"""
        with self._lock:
            msg = self._intervention_msg
            self._intervention_msg = None
        return msg or ""

    def _parse_json_list(self, text: str) -> list:
        """从文本中解析 JSON 列表"""
        # 尝试从 ```json ``` 块中提取
        json_match = re.search(r'```(?:json)?\s*([\s\S]*?)\s*```', text)
        if json_match:
            json_str = json_match.group(1).strip()
        else:
            json_str = text.strip()

        # 尝试直接解析
        try:
            result = json.loads(json_str)
            if isinstance(result, dict):
                # 尝试常见的键名
                for key in ("tasks", "subtasks", "items", "plan", "steps"):
                    if key in result:
                        result = result[key]
                        break
            if isinstance(result, list):
                return result
        except json.JSONDecodeError:
            pass

        # 尝试从文本中提取 [ ... ] 数组
        array_match = re.search(r'\[[\s\S]*?\]', json_str)
        if array_match:
            try:
                result = json.loads(array_match.group(0))
                if isinstance(result, list):
                    return result
            except json.JSONDecodeError:
                pass

        # 最后的尝试：按行分割
        lines = []
        for line in text.split("\n"):
            line = line.strip()
            if line and not line.startswith(("#", "```", "-", "`", "|", "//")):
                # 去掉行号
                line = re.sub(r'^\d+[\.\)、]\s*', '', line)
                if line and len(line) > 5:
                    lines.append({"title": line[:80], "description": line})

        if lines:
            return lines

        # 全都失败，返回一个默认任务
        return [{"title": self.task, "description": self.task}]

    def _log(self, msg: str):
        """记录日志"""
        ts = time.strftime("%H:%M:%S")
        entry = f"[{ts}] {msg}"
        self.logs.append(entry)
        if self.on_log:
            self.on_log(entry)

    def _notify(self):
        """通知 UI 更新"""
        if self.on_update:
            self.on_update(self.get_status())

    def _finalize(self) -> dict:
        """结束工作流，返回最终结果"""
        if self._stop_event.is_set():
            self.phase = WorkflowPhase.STOPPED
            self._log("工作流已停止")

        elapsed = time.time() - self.start_time if self.start_time else 0
        return {
            "task": self.task,
            "phase": self.phase.value,
            "elapsed": elapsed,
            "plan": [
                {
                    "id": t.id,
                    "title": t.title,
                    "status": t.status,
                    "assigned_to": t.assigned_to,
                    "error": t.error if t.status == "failed" else "",
                }
                for t in self.plan
            ],
            "results": {t.title: (t.result or "")[:500] for t in self.plan if t.result},
            "review": self.review_result,
            "report": self.final_report,
            "logs": self.logs,
            "interventions": len(self.intervention_history),
            "worker_count": self.num_workers,
        }


# ──────────────────────────────────────────────
# 便捷函数 — 交互式运行工作流
# ──────────────────────────────────────────────

def run_workflow_interactive(
    engine: WorkflowEngine,
    task: str,
    num_workers: int = 3,
    leader_model: str = None,
    worker_model: str = None,
    summarizer_model: str = None,
    auto_mode: bool = False,
) -> dict:
    """交互式运行工作流（带实时仪表盘和键盘控制）

    Args:
        engine: 工作流引擎
        task: 任务描述
        num_workers: 员工数量
        leader_model: 领导模型
        worker_model: 员工模型
        summarizer_model: 总结模型
        auto_mode: 自动模式

    Returns:
        最终结果字典
    """
    from .console import (
        clear_screen, print_workflow_header, print_workflow_dashboard,
        print_workflow_log, print_workflow_shortcuts, print_workflow_report,
        Style,
    )

    # 状态存储
    status = {}

    def on_update(s):
        nonlocal status
        status.clear()
        status.update(s)

    engine.on_update = on_update

    # 启动工作流（在后台线程运行）
    def _run():
        try:
            engine.start(task, num_workers, leader_model, worker_model, summarizer_model, auto_mode)
        except Exception as e:
            engine._log(f"工作流异常: {e}")

    thread = threading.Thread(target=_run, daemon=True)
    thread.start()

    # 主循环 — 显示仪表盘 + 处理键盘
    try:
        while engine.phase not in (WorkflowPhase.DONE, WorkflowPhase.STOPPED, WorkflowPhase.IDLE):
            clear_screen()
            print_workflow_header()
            if status:
                print_workflow_dashboard(status)
                print_workflow_log(status.get("logs", []))
            print_workflow_shortcuts()

            # 非阻塞键盘输入
            key = _get_key_nonblocking()
            if key:
                if key == "p":
                    engine.pause()
                elif key == "r":
                    engine.resume()
                elif key == "i":
                    msg = _read_intervention()
                    if msg:
                        engine.intervene(msg)
                elif key == "s":
                    engine.stop()
                    break
                elif key == "q":
                    engine.stop()
                    break

            time.sleep(0.2)
    except KeyboardInterrupt:
        engine.stop()

    # 等待工作流线程结束
    thread.join(timeout=10)

    # 显示最终结果
    result = engine._finalize()
    clear_screen()
    print_workflow_header()

    if result["phase"] == "done":
        print(f"\n{Style.BOLD}{Style.GREEN}  🎉 工作流完成!{Style.RESET}")
        print(f"  {Style.DIM}耗时: {result['elapsed']:.1f}s | 子任务: {len(result['plan'])} | 介入: {result['interventions']} 次{Style.RESET}\n")
        if result["report"]:
            print_workflow_report(result["report"])
        if result["review"]:
            print(f"\n{Style.BOLD}{Style.CYAN}  📋 审查意见{Style.RESET}\n")
            print(result["review"][:500])
    elif result["phase"] == "stopped":
        print(f"\n{Style.BOLD}{Style.YELLOW}  ⏹ 工作流已停止{Style.RESET}\n")
        print(f"  {Style.DIM}已完成: {sum(1 for t in result['plan'] if t['status'] == 'done')}/{len(result['plan'])} 个子任务{Style.RESET}\n")

    return result


def _get_key_nonblocking() -> Optional[str]:
    """非阻塞获取键盘输入"""
    if sys.platform == "win32":
        try:
            import msvcrt
            if msvcrt.kbhit():
                key = msvcrt.getch()
                if isinstance(key, bytes):
                    return key.decode("latin-1").lower()
                return chr(key[0]).lower()
        except (ImportError, ValueError):
            pass
    return None


def _read_intervention() -> str:
    """读取人类介入指令"""
    import sys
    print()
    try:
        if sys.platform == "win32":
            import msvcrt
            # 使用 msvcrt 读取一行
            chars = []
            while True:
                c = msvcrt.getch()
                if c == b"\r":
                    print()
                    break
                elif c == b"\x08":  # backspace
                    if chars:
                        chars.pop()
                        print("\b \b", end="", flush=True)
                else:
                    try:
                        char = c.decode("latin-1")
                        chars.append(char)
                        print(char, end="", flush=True)
                    except:
                        pass
            return "".join(chars).strip()
        else:
            # 非 Windows 平台
            import termios
            import tty
            fd = sys.stdin.fileno()
            old_settings = termios.tcgetattr(fd)
            try:
                tty.setraw(fd)
                chars = []
                while True:
                    c = sys.stdin.read(1)
                    if c == "\r" or c == "\n":
                        print()
                        break
                    elif c == "\x7f":
                        if chars:
                            chars.pop()
                            print("\b \b", end="", flush=True)
                    else:
                        chars.append(c)
                        print(c, end="", flush=True)
                return "".join(chars).strip()
            finally:
                termios.tcsetattr(fd, termios.TCSADRAIN, old_settings)
    except Exception:
        return input("  > ").strip()