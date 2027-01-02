"""模型无关的最小 AI 客户端（OpenAI 兼容 / Anthropic 两种协议，只用标准库）。

配置全走环境变量（每次调用时读取，方便测试和切换）：
    OAK_AI_PROTOCOL   openai（默认）| anthropic
    OAK_AI_BASE_URL   端点根地址，如 http://127.0.0.1:11434/v1（Ollama）、
                      https://api.deepseek.com/v1、https://api.anthropic.com
    OAK_AI_MODEL      模型名，如 qwen2.5:7b / deepseek-chat / claude-sonnet-5-5
    OAK_AI_API_KEY    API key（本地模型可空）
    OAK_AI_TIMEOUT    超时秒数（默认 60）

只做一件事：给 system + user 两段文字，拿回一段文字。
不发聊天历史、不重试（重试由上层决定）、不碰任何计算。
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any, Dict, Mapping, Optional

DEFAULT_TIMEOUT = 60.0
PROTOCOLS = ("openai", "anthropic")


class AIError(RuntimeError):
    """AI 端点调用失败（网络 / HTTP / 返回格式不对）。"""


class AINotConfigured(AIError):
    """还没有配置 AI 端点（环境变量没设）。"""


@dataclass
class AIConfig:
    protocol: str
    base_url: str
    model: str
    api_key: str = ""
    timeout: float = DEFAULT_TIMEOUT


def config_from_env(environ: Optional[Mapping[str, str]] = None) -> AIConfig:
    env = os.environ if environ is None else environ
    protocol = (env.get("OAK_AI_PROTOCOL") or "openai").strip().lower()
    if protocol not in PROTOCOLS:
        raise AINotConfigured("OAK_AI_PROTOCOL 只能是 openai 或 anthropic（现在是 %r）" % protocol)
    base_url = (env.get("OAK_AI_BASE_URL") or "").strip().rstrip("/")
    model = (env.get("OAK_AI_MODEL") or "").strip()
    if not base_url or not model:
        raise AINotConfigured(
            "还没有配置 AI 端点：请设置环境变量 OAK_AI_BASE_URL 和 OAK_AI_MODEL"
            "（可选 OAK_AI_API_KEY；OAK_AI_PROTOCOL 默认 openai，兼容任意 OpenAI 接口）"
        )
    api_key = (env.get("OAK_AI_API_KEY") or "").strip()
    try:
        timeout = float(env.get("OAK_AI_TIMEOUT") or DEFAULT_TIMEOUT)
    except ValueError:
        timeout = DEFAULT_TIMEOUT
    return AIConfig(protocol=protocol, base_url=base_url, model=model, api_key=api_key, timeout=timeout)


def describe(environ: Optional[Mapping[str, str]] = None) -> Dict[str, Any]:
    """给工作台 /api/health 用：AI 配没配好（不返回 api_key）。"""
    env = os.environ if environ is None else environ
    info: Dict[str, Any] = {
        "configured": False,
        "protocol": (env.get("OAK_AI_PROTOCOL") or "openai").strip().lower(),
        "model": (env.get("OAK_AI_MODEL") or "").strip(),
        "base_url": (env.get("OAK_AI_BASE_URL") or "").strip(),
    }
    try:
        config_from_env(env)
    except AIError as exc:
        info["error"] = str(exc)
        return info
    info["configured"] = True
    return info


def _endpoint(config: AIConfig) -> str:
    base = config.base_url.rstrip("/")
    if config.protocol == "anthropic":
        return base + "/messages" if base.endswith("/v1") else base + "/v1/messages"
    return base + "/chat/completions"


def _post_json(url: str, payload: dict, headers: Dict[str, str], timeout: float) -> Any:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(url, data=data, method="POST")
    request.add_header("Content-Type", "application/json")
    for key, value in headers.items():
        if value:
            request.add_header(key, value)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read()
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            detail = exc.read().decode("utf-8", "replace")[:400]
        except Exception:  # pragma: no cover - 读错误体失败不影响报错
            pass
        raise AIError("AI 接口返回 HTTP %s：%s" % (exc.code, detail or exc.reason)) from exc
    except urllib.error.URLError as exc:
        raise AIError("连不上 AI 接口 %s：%s" % (url, exc.reason)) from exc
    except TimeoutError as exc:
        raise AIError("AI 接口超时（%s 秒）：%s" % (timeout, url)) from exc
    try:
        return json.loads(raw.decode("utf-8", "replace"))
    except json.JSONDecodeError as exc:
        raise AIError("AI 接口返回的不是 JSON：%s" % raw[:200]) from exc


def _openai_text(data: Any) -> str:
    choices = data.get("choices") if isinstance(data, dict) else None
    if not isinstance(choices, list) or not choices:
        raise AIError("AI 返回里没有 choices：%s" % str(data)[:200])
    message = choices[0].get("message") if isinstance(choices[0], dict) else None
    content = message.get("content") if isinstance(message, dict) else None
    if isinstance(content, list):  # 有些端点返回分段 content
        content = "".join(str(part.get("text") or "") for part in content if isinstance(part, dict))
    if not isinstance(content, str) or not content.strip():
        raise AIError("AI 返回里没有内容：%s" % str(data)[:200])
    return content


def _anthropic_text(data: Any) -> str:
    blocks = data.get("content") if isinstance(data, dict) else None
    if isinstance(blocks, list):
        text = "".join(
            str(block.get("text") or "")
            for block in blocks
            if isinstance(block, dict) and block.get("type") == "text"
        )
        if text.strip():
            return text
    raise AIError("AI 返回里没有文本内容：%s" % str(data)[:200])


def chat(config: AIConfig, system: str, user: str, *, max_tokens: int = 1500,
         temperature: float = 0.0) -> str:
    """一次独立调用：system + user → 模型输出文本。不发聊天历史。"""
    url = _endpoint(config)
    if config.protocol == "anthropic":
        payload = {
            "model": config.model,
            "max_tokens": int(max_tokens),
            "temperature": temperature,
            "system": system,
            "messages": [{"role": "user", "content": user}],
        }
        headers = {"x-api-key": config.api_key, "anthropic-version": "2023-06-01"}
        data = _post_json(url, payload, headers, config.timeout)
        return _anthropic_text(data)

    payload = {
        "model": config.model,
        "temperature": temperature,
        "stream": False,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
    }
    headers = {"Authorization": "Bearer " + config.api_key if config.api_key else ""}
    data = _post_json(url, payload, headers, config.timeout)
    return _openai_text(data)
