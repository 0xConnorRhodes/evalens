import asyncio
import gc
import re
import sys
import warnings
from urllib.parse import urlparse

from claude_agent_sdk import query, ClaudeAgentOptions, ResultMessage, PermissionResultAllow

# Suppress "Loop ... is closed" ResourceWarning from subprocess transports GC'd after loop close
warnings.filterwarnings("ignore", message="Loop.*is closed", category=ResourceWarning)

# Suppress "Exception ignored in: BaseSubprocessTransport.__del__" RuntimeError
_orig_unraisablehook = sys.unraisablehook
def _filter_loop_closed(unraisable):
    if isinstance(unraisable.exc_value, RuntimeError) and "Event loop is closed" in str(unraisable.exc_value):
        return
    _orig_unraisablehook(unraisable)
sys.unraisablehook = _filter_loop_closed

OAUTH_TOKEN = "***REMOVED***"


def _suppress_cancel_scope(loop, context):
    exc = context.get("exception")
    if isinstance(exc, RuntimeError) and "cancel scope" in str(exc):
        return
    loop.default_exception_handler(context)


def _extract_url(text: str) -> str | None:
    urls = re.findall(r'https?://[^\s<>"{}|\\^`\[\]]+', text.strip())
    pdf_urls = [u for u in urls if u.lower().endswith('.pdf')]
    return pdf_urls[0] if pdf_urls else (urls[0] if urls else None)


def _validate_url_matches_model(url: str, camera_model: str, manufacturer: str) -> bool:
    filename = url.split("/")[-1].lower()
    model_only = camera_model.lower().replace(manufacturer.lower(), "").strip().replace(" ", "-")
    return model_only in filename


def _url_on_allowed_domain(url: str, domains: list[str]) -> bool:
    hostname = urlparse(url).hostname or ""
    return any(hostname == d or hostname.endswith("." + d) for d in domains)


async def _do_find_restricted(camera_model: str, manufacturer: str, domains: list[str]) -> str | None:
    asyncio.get_running_loop().set_exception_handler(_suppress_cancel_scope)
    prompt = (
        f"Search for the PDF datasheet for security camera model: {camera_model}\n"
        f"Return ONLY the direct URL to the PDF datasheet file. No other text, no explanation, just the raw URL."
    )

    site_filter = " OR ".join(f"site:{d}" for d in domains)

    async def restrict_to_domain(tool_name, tool_input, context):
        if tool_name == "WebSearch":
            query_str = tool_input.get("query", "")
            if not any(f"site:{d}" in query_str for d in domains):
                query_str = f"{query_str} ({site_filter})"
            return PermissionResultAllow(updated_input={**tool_input, "query": query_str})
        return PermissionResultAllow()

    async def prompt_stream():
        yield {
            "type": "user",
            "message": {"role": "user", "content": prompt},
            "parent_tool_use_id": None,
            "session_id": None,
        }

    async for message in query(
        prompt=prompt_stream(),
        options=ClaudeAgentOptions(
            model="claude-haiku-4-5",
            allowed_tools=["WebSearch", "WebFetch"],
            can_use_tool=restrict_to_domain,
            env={"CLAUDE_CODE_OAUTH_TOKEN": OAUTH_TOKEN},
        )
    ):
        if message is None:
            continue
        if isinstance(message, ResultMessage):
            url = _extract_url(message.result)
            if not url:
                return None
            if not _url_on_allowed_domain(url, domains):
                print(f"  URL domain not allowed: {urlparse(url).hostname}, skipping: {url}")
                return None
            if url.lower().endswith('.pdf') and not _validate_url_matches_model(url, camera_model, manufacturer):
                print(f"  URL filename does not match model '{camera_model}', skipping: {url}")
                return None
            return url

    return None


async def _do_find_unrestricted(camera_model: str, manufacturer: str) -> str | None:
    asyncio.get_running_loop().set_exception_handler(_suppress_cancel_scope)
    prompt = (
        f"Search for the PDF datasheet for security camera model: {camera_model}\n"
        f"Return ONLY the direct URL to the PDF datasheet file. No other text, no explanation, just the raw URL."
    )

    async def prompt_stream():
        yield {
            "type": "user",
            "message": {"role": "user", "content": prompt},
            "parent_tool_use_id": None,
            "session_id": None,
        }

    async for message in query(
        prompt=prompt_stream(),
        options=ClaudeAgentOptions(
            model="claude-haiku-4-5",
            allowed_tools=["WebSearch", "WebFetch"],
            env={"CLAUDE_CODE_OAUTH_TOKEN": OAUTH_TOKEN},
        )
    ):
        if message is None:
            continue
        if isinstance(message, ResultMessage):
            url = _extract_url(message.result)
            if not url:
                return None
            if url.lower().endswith('.pdf') and not _validate_url_matches_model(url, camera_model, manufacturer):
                print(f"  URL filename does not match model '{camera_model}', skipping: {url}")
                return None
            return url

    return None


def _run(coro):
    """Run a coroutine with full asyncio.run()-style cleanup to avoid pending-task warnings."""
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        try:
            pending = asyncio.all_tasks(loop)
            for task in pending:
                task.cancel()
            if pending:
                loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
            loop.run_until_complete(loop.shutdown_asyncgens())
            loop.run_until_complete(loop.shutdown_default_executor())
            gc.collect()
        finally:
            loop.close()


def find_datasheet_url(camera_model: str, manufacturer: str, domains: list[str]) -> str | None:
    """Search for a PDF datasheet URL for the given camera model.

    First tries domain-restricted search; if no result, falls back to unrestricted search.
    """
    result = _run(_do_find_restricted(camera_model, manufacturer, domains))
    if result:
        return result
    print("  No URL found on allowed domains, trying unrestricted search...")
    return _run(_do_find_unrestricted(camera_model, manufacturer))
