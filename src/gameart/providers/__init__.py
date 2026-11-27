"""Provider registry. Credentials remain in process environment only."""

import os
from pathlib import Path

from .base import GenerationRequest, GenerationResult, ReferenceImage, ProviderError
from .comfyui import ComfyUIProvider
from .external import ExternalProvider
from .openai import OpenAIProvider
from .procedural import ProceduralProvider, RECIPES

__all__ = ["GenerationRequest", "GenerationResult", "ReferenceImage", "ProviderError", "get_provider", "provider_status"]


def get_provider(name: str):
    providers = {"procedural": ProceduralProvider, "external": ExternalProvider,
                 "openai": OpenAIProvider, "comfyui": ComfyUIProvider}
    try:
        return providers[name]()
    except KeyError as exc:
        raise ProviderError("Unknown generation provider.") from exc


def provider_status() -> list[dict]:
    key_configured = bool(os.environ.get("OPENAI_API_KEY", "").strip())
    workflow = os.environ.get("AIGA_COMFYUI_WORKFLOW", "").strip()
    comfy_configured = bool(os.environ.get("AIGA_COMFYUI_URL", "").strip()) and bool(workflow) and Path(workflow).is_file()
    return [
        {"id": "procedural", "name": "程序化示例", "available": True,
         "capabilities": ["deterministic", "transparent", "palette", "pixel-art"],
         "recipes": list(RECIPES), "reason": "本地固定配方绘制，无 AI 调用；不支持参考图条件生成。"},
        {"id": "external", "name": "外部工具 / 手动导入", "available": True,
         "capabilities": ["reference-packet", "manual-import"],
         "reason": "生成可执行简报及参考图包，由外部工具出图后上传到同一次尝试。"},
        {"id": "openai", "name": "OpenAI Images", "available": key_configured,
         "capabilities": ["text-to-image", "reference-edit", "transparent"],
         "reason": "已配置密钥；仍需显式选择可用模型。" if key_configured else "在服务端设置 OPENAI_API_KEY 和 OPENAI_IMAGE_MODEL。"},
        {"id": "comfyui", "name": "ComfyUI", "available": comfy_configured,
         "capabilities": ["workflow", "reference-upload", "async-poll", "seed"],
         "reason": "已配置服务地址及工作流；可用性须以实际任务回执为准。" if comfy_configured else "在服务端设置 AIGA_COMFYUI_URL 及 AIGA_COMFYUI_WORKFLOW。"},
    ]
