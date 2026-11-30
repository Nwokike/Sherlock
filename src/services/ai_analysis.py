"""Router-only AI analysis client.

`maigret.ai.get_ai_analysis` cannot read its packaged prompt on Android: the
app ships site-packages inside `sitepackages.zip`, and the upstream loader
opens `maigret/resources/ai_prompt.txt` as a plain filesystem path
(`Errno 20: Not a directory`). It also writes every token to `sys.stdout`.

Sherlock therefore keeps maigret's prompt (read through importlib.resources,
which understands zipimport) and performs the same streaming chat-completions
request itself with httpx. No upstream code is patched, no token is printed,
and the call works in a windowed build with no stdout.
"""

from __future__ import annotations

import json
import logging
import time
from functools import lru_cache

import httpx

logger = logging.getLogger("ai_analysis")

__all__ = ["analyse", "analyse_with_fallback"]

# A wedged free tier must not turn one export into an hour-long wait. The
# total budget is checked between attempts; each httpx read has its own
# 120 s timeout, so a slow-but-continuing stream can finish its current read.
AI_TOTAL_BUDGET_S = 300.0
AI_ATTEMPT_TIMEOUT_S = 120.0
AI_MAX_ATTEMPTS = 5


@lru_cache(maxsize=1)
def _load_prompt() -> str:
    """maigret's analyst prompt, readable from a normal tree or a zip."""
    try:
        from importlib.resources import files

        return (
            files("maigret")
            .joinpath("resources/ai_prompt.txt")
            .read_text(encoding="utf-8")
        )
    except Exception as exc:
        logger.warning("Prompt resource lookup failed: %s", exc)

    # Android ships site-packages as a zip on sys.path. Read the resource
    # directly, because the upstream filesystem loader cannot open it.
    try:
        import sys
        import zipfile

        for entry in sys.path:
            if not str(entry).endswith(".zip"):
                continue
            try:
                with zipfile.ZipFile(entry) as archive:
                    return archive.read(
                        "maigret/resources/ai_prompt.txt"
                    ).decode("utf-8")
            except (KeyError, OSError, zipfile.BadZipFile):
                continue
    except Exception as exc:
        logger.warning("Prompt zip lookup failed: %s", exc)

    from maigret.ai import load_ai_prompt

    return load_ai_prompt()


def _status_error(status: int, body: str) -> RuntimeError:
    if status == 401:
        return RuntimeError("The router rejected the request (HTTP 401).")
    if status == 429:
        return RuntimeError(
            "The selected model is rate limited (HTTP 429)."
        )
    return RuntimeError(f"AI error (HTTP {status}): {body[:300]}")


def _content_of(chunk: dict) -> str:
    choices = chunk.get("choices") or []
    if not choices:
        return ""
    choice = choices[0] or {}
    delta = choice.get("delta")
    if isinstance(delta, dict):
        content = delta.get("content")
        if isinstance(content, str):
            return content
    message = choice.get("message")
    if isinstance(message, dict):
        content = message.get("content")
        if isinstance(content, str):
            return content
    return ""


async def _request(markdown_report: str, model: str, base_url: str) -> str:
    """POST the report and return the model's full streamed answer."""
    url = f"{base_url.rstrip('/')}/chat/completions"
    timeout = httpx.Timeout(AI_ATTEMPT_TIMEOUT_S, connect=10.0)
    try:
        system_prompt = _load_prompt()
    except Exception as exc:
        raise RuntimeError(
            f"Couldn't load the analyst prompt: {exc}"
        ) from exc
    payload = {
        "model": model,
        "stream": True,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": markdown_report},
        ],
    }
    try:
        async with httpx.AsyncClient(trust_env=False, timeout=timeout) as client:
            async with client.stream(
                "POST",
                url,
                json=payload,
                headers={
                    "Authorization": "Bearer any",
                    "Content-Type": "application/json",
                },
            ) as response:
                if response.status_code != 200:
                    body = (await response.aread()).decode("utf-8", "replace")
                    raise _status_error(response.status_code, body)

                content_type = response.headers.get("content-type", "")
                if "text/event-stream" not in content_type:
                    # A non-streaming gateway still returns a valid answer.
                    body = (await response.aread()).decode("utf-8", "replace")
                    try:
                        return _content_of(json.loads(body))
                    except json.JSONDecodeError:
                        return ""

                chunks: list[str] = []
                async for line in response.aiter_lines():
                    if not line.startswith("data:"):
                        continue
                    data = line[len("data:") :].strip()
                    if data == "[DONE]":
                        break
                    try:
                        chunk = json.loads(data)
                    except json.JSONDecodeError:
                        continue
                    text = _content_of(chunk)
                    if text:
                        chunks.append(text)
                return "".join(chunks)
    except RuntimeError:
        raise
    except httpx.TimeoutException as exc:
        raise RuntimeError(
            "The model took too long to answer. Try again or choose another model."
        ) from exc
    except httpx.RequestError as exc:
        raise RuntimeError(f"Could not reach the Kiri Router: {exc}") from exc
    except Exception as exc:
        logger.warning("AI analysis request failed: %s", exc)
        raise RuntimeError(f"AI analysis failed: {exc}") from exc

async def analyse(markdown_report: str, model: str, base_url: str) -> str:
    """Run the analyst prompt against the local router's chat endpoint."""
    if not base_url:
        raise RuntimeError(
            "The Kiri Router is not running yet — open Settings → AI Analysis."
        )
    if not model:
        raise RuntimeError(
            "No AI model is selected — pick one in Settings → AI Analysis."
        )
    return await _request(markdown_report, model, base_url)


async def analyse_with_fallback(
    markdown_report: str,
    models: list[str],
    base_url: str,
    on_attempt=None,
    refresh=None,
) -> tuple[str, str]:
    """Ask the ranked models in order until one answers.

    The gateway's free tiers rate-limit independently, so a 429 from the
    fastest model is normal — the next candidate gets the same report. The
    first non-empty answer wins. If every cached id fails, `refresh()` is
    called once to re-read `/models` (a router restart can rename ids), and
    the new ids are tried. A total budget keeps one wedged tier from turning
    the export into an unbounded wait.
    """
    ordered: list[str] = []
    for model in models:
        if model and model not in ordered:
            ordered.append(model)
    if not ordered:
        raise RuntimeError(
            "The router reported no models — refresh the model list in "
            "Settings → AI Analysis."
        )

    failures: list[str] = []
    tried: set[str] = set()
    queue = list(ordered)
    refreshed = False
    attempts = 0
    deadline = time.monotonic() + AI_TOTAL_BUDGET_S

    while queue:
        if time.monotonic() >= deadline:
            failures.append("time budget reached")
            break
        if attempts >= AI_MAX_ATTEMPTS:
            failures.append(f"attempt limit ({AI_MAX_ATTEMPTS}) reached")
            break
        model = queue.pop(0)
        if model in tried:
            continue
        tried.add(model)
        attempts += 1
        if on_attempt is not None:
            try:
                on_attempt(model)
            except Exception:
                pass
        try:
            text = await analyse(markdown_report, model, base_url)
        except RuntimeError as exc:
            failures.append(f"{model}: {exc}")
            logger.warning("AI model %s failed: %s", model, exc)
        else:
            if text.strip():
                return text, model
            failures.append(f"{model}: empty response")
            logger.warning("AI model %s returned no text", model)

        # Cached ids exhausted: re-read the router's catalog once and try
        # anything new before giving up.
        if not queue and refresh is not None and not refreshed:
            refreshed = True
            try:
                fresh = await refresh()
            except Exception as exc:
                logger.warning("AI catalog refresh failed: %s", exc)
                fresh = []
            queue = [m for m in fresh if m and m not in tried]

    raise RuntimeError(
        "No model answered the analysis. " + " | ".join(failures[-4:])
    )
