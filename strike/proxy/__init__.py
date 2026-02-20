"""Embedded Anthropic-to-OpenAI translation proxy."""

import asyncio
import uvicorn
from strike.common.llm_settings import DEFAULT_PROXY_MODEL
from strike.proxy.api.app import create_app


async def start_proxy(port: int = 8082, nvidia_api_key: str = "", model: str = DEFAULT_PROXY_MODEL):
    """Start the translation proxy as an in-process async server."""
    import os
    if nvidia_api_key:
        os.environ["NVIDIA_NIM_API_KEY"] = nvidia_api_key
    if model:
        os.environ["PROXY_MODEL"] = model

    app = create_app()
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning")
    server = uvicorn.Server(config)
    await server.serve()
