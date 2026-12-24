"""Read and verify a device snapshot without activating or uploading it."""

import asyncio
import hashlib
import json
from uuid import uuid4

from fastapi import HTTPException
from websockets.exceptions import WebSocketException

from backend.core import DirectConnection
from backend.detectors.websocket import StreamTarget


MAX_CONFIG_BYTES = 262144


async def read_snapshot(target, system):
    if not isinstance(target, StreamTarget):
        raise HTTPException(409, "设备未启用 WebSocket")
    stream = uuid4().hex
    identity = dict(stream_id=stream, protocol=1, algorithm_id=system["algorithm"],
                    system_version=system["version"])
    try:
        async with asyncio.timeout(10):
            async with DirectConnection(target.url, proxy=None, compression=None,
                                        open_timeout=5, close_timeout=2) as ws:
                await ws.send(json.dumps(dict(type="get_configuration", **identity)))
                msg = json.loads(await ws.recv())
        if (not isinstance(msg, dict) or msg.get("type") != "configuration"
                or any(msg.get(k) != v for k, v in identity.items()) or msg.get("format") != "json"):
            raise ValueError
        content = msg["content"]
        if not isinstance(content, str) or len(content.encode()) > MAX_CONFIG_BYTES or not isinstance(json.loads(content), dict):
            raise ValueError
        digest = hashlib.sha256(content.encode()).hexdigest()
        if msg["sha256"] != digest:
            raise ValueError
    except (OSError, WebSocketException, KeyError, ValueError, TypeError, RecursionError):
        raise HTTPException(502, "读取失败，请检查设备连接、算法版本及配置读取协议")
    return content, digest
