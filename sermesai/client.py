"""OpenAI 兼容 API 客户端 — 多模型流式调用"""

import json
from typing import Callable, Optional

from openai import OpenAI
from . import models as model_registry


class Client:
    """AI 模型客户端，支持流式输出和工具调用"""

    def __init__(self, config):
        self.config = config

    def _get_client(self, model: str) -> OpenAI:
        info = model_registry.get_model_info(model, self.config)
        return OpenAI(api_key=info["api_key"], base_url=info["base_url"], timeout=60.0)

    def chat(
        self,
        messages: list,
        model: Optional[str] = None,
        temperature: Optional[float] = None,
        max_tokens: Optional[int] = None,
        stream: bool = True,
        tools: Optional[list] = None,
        tool_choice: str = "auto",
        on_chunk: Optional[Callable[[str], None]] = None,
        timeout: Optional[float] = None,
    ) -> tuple:
        """发送聊天请求

        Args:
            messages: 消息列表
            model: 模型名称
            temperature: 温度
            max_tokens: 最大 token 数
            stream: 是否流式输出
            tools: 工具定义列表
            tool_choice: 工具选择策略
            on_chunk: 流式回调，接收每个文本块
            timeout: 超时秒数（默认 60s）

        Returns:
            (content, tool_calls) 元组
        """
        model = model or self.config.model
        temperature = temperature if temperature is not None else self.config.temperature
        max_tokens = max_tokens or self.config.max_tokens

        client = self._get_client(model)
        kwargs = dict(
            model=model,
            messages=messages,
            temperature=temperature,
            max_tokens=max_tokens,
            timeout=timeout or 60.0,
        )
        if tools:
            kwargs["tools"] = tools
            kwargs["tool_choice"] = tool_choice

        if stream and not tools:
            kwargs["stream"] = True
            return self._stream_chat(client, kwargs, on_chunk)
        else:
            return self._sync_chat(client, kwargs)

    def _stream_chat(self, client: OpenAI, kwargs: dict, on_chunk: Optional[Callable] = None) -> tuple:
        """流式聊天"""
        response = client.chat.completions.create(**kwargs)
        content = ""
        for chunk in response:
            if chunk.choices and chunk.choices[0].delta.content:
                delta = chunk.choices[0].delta.content
                content += delta
                if on_chunk:
                    on_chunk(delta)
        return content, None

    def _sync_chat(self, client: OpenAI, kwargs: dict) -> tuple:
        """同步聊天（支持工具调用）"""
        response = client.chat.completions.create(**kwargs)
        msg = response.choices[0].message
        tool_calls = msg.tool_calls
        content = msg.content or ""
        return content, tool_calls

    def chat_stream_tools(
        self,
        messages: list,
        model: Optional[str] = None,
        temperature: Optional[float] = None,
        max_tokens: Optional[int] = None,
        tools: Optional[list] = None,
        tool_choice: str = "auto",
    ):
        """流式聊天 + 工具调用支持（单次请求）"""
        model = model or self.config.model
        temperature = temperature if temperature is not None else self.config.temperature
        max_tokens = max_tokens or self.config.max_tokens

        client = self._get_client(model)
        kwargs = dict(
            model=model,
            messages=messages,
            temperature=temperature,
            max_tokens=max_tokens,
            stream=True,
        )
        if tools:
            kwargs["tools"] = tools
            kwargs["tool_choice"] = tool_choice

        response = client.chat.completions.create(**kwargs)
        return response  # 返回原始流式迭代器