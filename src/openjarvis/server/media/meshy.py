"""Meshy 3D: text-to-3D and image-to-3D through Meshy's API v2 (https://docs.meshy.ai/api/v2).

The key is read from MESHY_API_KEY only, sent only in the Authorization header, and never logged or returned.
A task runs on Meshy's side: we create it, poll GET /openapi/v2/tasks/{id} until it succeeds, then download the GLB.
Costs are in Meshy credits (a textured model is about 30); MESHY_USD_PER_CREDIT turns them into dollars for the media spend cap
(default 0.02, the Pro plan's $20 for 1,000 credits).
"""
from __future__ import annotations

import asyncio
import base64
import logging
import os
import time
from dataclasses import dataclass
from typing import Any, Dict, Optional, Tuple

import httpx

from openjarvis.server.media.base import MediaError, MediaNotConfigured

logger = logging.getLogger(__name__)

API_BASE = "https://api.meshy.ai/openapi/v2"
GLB_MIME = "model/gltf-binary"
REQUEST_TIMEOUT_S = 60.0
POLL_EVERY_S = 6.0
MAX_WAIT_S = 12 * 60                       # Meshy usually takes 1 to 4 minutes; give up after 12
MAX_GLB_BYTES = 200 * 1024 * 1024
CREDITS_TEXTURED = 30                      # 20 for the mesh + 10 for the texture (Meshy's pricing page, checked 2026-12-06)
DEFAULT_USD_PER_CREDIT = 0.02
MAX_PROMPT_CHARS = 800                     # Meshy refuses longer prompts with a 400


@dataclass
class ModelResult:
    data: bytes                            # the GLB
    thumbnail: Optional[bytes]             # Meshy's preview picture (PNG), when it sent one
    task_id: str
    provider: str = "meshy"


def api_key(env: Optional[dict] = None) -> str:
    return ((os.environ if env is None else env).get("MESHY_API_KEY") or "").strip()


def configured(env: Optional[dict] = None) -> bool:
    return bool(api_key(env))


def usd_per_credit(env: Optional[dict] = None) -> float:
    raw = ((os.environ if env is None else env).get("MESHY_USD_PER_CREDIT") or "").strip()
    try:
        return max(0.0, float(raw)) if raw else DEFAULT_USD_PER_CREDIT
    except ValueError:
        return DEFAULT_USD_PER_CREDIT


def estimate_cost_usd(**_: Any) -> float:
    return round(CREDITS_TEXTURED * usd_per_credit(), 4)


def clean_prompt(text: Any) -> str:
    return " ".join(str(text or "").split())[:MAX_PROMPT_CHARS]


def _headers() -> Dict[str, str]:
    key = api_key()
    if not key:
        raise MediaNotConfigured("Meshy 3D")
    return {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}


def _fail(status: int, what: str) -> MediaError:
    if status in (401, 403):
        return MediaError("Meshy refused the API key. Check MESHY_API_KEY on Render.", 503)
    if status == 402:
        return MediaError("The Meshy account is out of API credits. Add credits in Meshy's settings.", 402)
    if status == 429:
        return MediaError("Meshy is busy (rate limit). Try again in a minute.", 429)
    if status == 400:
        return MediaError(f"Meshy could not accept that {what}. Try a simpler description or another picture.", 422)
    return MediaError("Meshy could not make the model right now. Please try again.", 502)


def _task_id(body: Dict[str, Any]) -> str:
    return str(body.get("id") or body.get("result") or "")


def _output(task: Dict[str, Any]) -> Dict[str, Any]:
    out = task.get("output")
    return out if isinstance(out, dict) else task          # v2 keeps results in output; older shapes kept them at the top


async def _create(client: httpx.AsyncClient, path: str, payload: Dict[str, Any], what: str) -> str:
    try:
        r = await client.post(f"{API_BASE}/{path}", json=payload, headers=_headers(), timeout=REQUEST_TIMEOUT_S)
    except httpx.HTTPError as exc:
        logger.error("Meshy create request failed (%s)", type(exc).__name__)
        raise MediaError("Meshy could not be reached. Please try again.", 502) from None
    if r.status_code >= 400:
        logger.warning("Meshy create %s answered HTTP %s", path, r.status_code)
        raise _fail(r.status_code, what)
    tid = _task_id(r.json())
    if not tid:
        raise MediaError("Meshy did not return a task. Please try again.", 502)
    return tid


async def _wait(client: httpx.AsyncClient, task_id: str, clock=time.monotonic, sleep=asyncio.sleep) -> Dict[str, Any]:
    start = clock()
    while True:
        try:
            r = await client.get(f"{API_BASE}/tasks/{task_id}", headers=_headers(), timeout=REQUEST_TIMEOUT_S)
        except httpx.HTTPError as exc:
            logger.warning("Meshy poll failed (%s); retrying", type(exc).__name__)
            r = None
        if r is not None and r.status_code >= 400 and r.status_code not in (429, 500, 502, 503, 504):
            raise _fail(r.status_code, "request")
        if r is not None and r.status_code < 400:
            task = r.json()
            status = str(task.get("status") or "").upper()
            if status == "SUCCEEDED":
                return task
            if status in ("FAILED", "EXPIRED", "CANCELED", "CANCELLED"):
                err = task.get("error") or task.get("task_error") or {}
                logger.warning("Meshy task %s ended %s: %s", task_id, status, (err.get("code") if isinstance(err, dict) else "") or "")
                raise MediaError("Meshy could not make that model. Try a different description or picture.", 502)
        if clock() - start > MAX_WAIT_S:
            raise MediaError(f"Meshy is still working on it after {MAX_WAIT_S // 60} minutes. It will finish in your Meshy account (task {task_id}).", 504)
        await sleep(POLL_EVERY_S)


async def _download(client: httpx.AsyncClient, url: str, limit: int) -> bytes:
    async with client.stream("GET", url, timeout=REQUEST_TIMEOUT_S * 3) as r:          # a signed asset URL: no Authorization header
        if r.status_code >= 400:
            raise MediaError("The finished model could not be downloaded from Meshy. Please try again.", 502)
        chunks, size = [], 0
        async for chunk in r.aiter_bytes():
            size += len(chunk)
            if size > limit:
                raise MediaError("The model Meshy made is too large to save.", 413)
            chunks.append(chunk)
    return b"".join(chunks)


async def generate(*, prompt: str = "", image: Optional[Tuple[bytes, str]] = None, client: Optional[httpx.AsyncClient] = None) -> ModelResult:
    """A textured GLB from a prompt (text-to-3D) or from a picture (image-to-3D; the prompt is then ignored by Meshy)."""
    if not configured():
        raise MediaNotConfigured("Meshy 3D")
    own = client is None
    c = client or httpx.AsyncClient()
    try:
        if image is not None:
            data, mime = image
            if len(data) > 20 * 1024 * 1024:
                raise MediaError("That picture is too large for Meshy (20 MB at most).", 413)
            uri = f"data:{mime};base64,{base64.b64encode(data).decode('ascii')}"
            tid = await _create(c, "image-to-3d", {"image_url": uri, "should_texture": True, "texture_model": "meshy-7", "target_formats": ["glb"]}, "picture")
        else:
            p = clean_prompt(prompt)
            if not p:
                raise MediaError("Describe the 3D model you want.", 422)
            tid = await _create(c, "text-to-3d", {"prompt": p, "should_texture": True, "texture_model": "meshy-7", "target_formats": ["glb"]}, "description")
        task = await _wait(c, tid)
        out = _output(task)
        urls = out.get("model_urls") or {}
        glb_url = urls.get("glb") if isinstance(urls, dict) else None
        if not glb_url:
            raise MediaError("Meshy finished but sent no GLB file. Please try again.", 502)
        glb = await _download(c, glb_url, MAX_GLB_BYTES)
        thumb = None
        if out.get("thumbnail_url"):
            try:
                thumb = await _download(c, out["thumbnail_url"], 20 * 1024 * 1024)
            except MediaError:
                thumb = None                                  # the model matters; the preview picture is a nicety
        return ModelResult(data=glb, thumbnail=thumb, task_id=tid)
    finally:
        if own:
            await c.aclose()
