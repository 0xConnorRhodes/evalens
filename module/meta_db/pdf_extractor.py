import asyncio
import gc
import re
import sys
import warnings

from pypdf import PdfReader

# Suppress "Loop ... is closed" ResourceWarning from subprocess transports GC'd after loop close
warnings.filterwarnings("ignore", message="Loop.*is closed", category=ResourceWarning)

# Suppress "Exception ignored in: BaseSubprocessTransport.__del__" RuntimeError
_orig_unraisablehook = sys.unraisablehook
def _filter_loop_closed(unraisable):
    if isinstance(unraisable.exc_value, RuntimeError) and "Event loop is closed" in str(unraisable.exc_value):
        return
    _orig_unraisablehook(unraisable)
sys.unraisablehook = _filter_loop_closed
from claude_agent_sdk import query, ClaudeAgentOptions, ResultMessage

OAUTH_TOKEN = "***REMOVED***"

_SIMPLE_MP_PATTERN = re.compile(r"^\d+(\.\d+)?MP$", re.IGNORECASE)


def _suppress_cancel_scope(loop, context):
    exc = context.get("exception")
    if isinstance(exc, RuntimeError) and "cancel scope" in str(exc):
        return
    loop.default_exception_handler(context)


async def _query_agent(text: str) -> str | None:
    asyncio.get_running_loop().set_exception_handler(_suppress_cancel_scope)
    prompt = (
        "Review this camera datasheet text and extract the megapixel resolution of the camera.\n"
        "Respond only with the megapixels in the format '5MP' (e.g. '2MP', '5MP', '8MP', '7.3MP'), "
        "or respond with exactly 'no megapixel information' if it cannot be determined.\n\n"
        f"{text}"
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
            allowed_tools=[],
            env={"CLAUDE_CODE_OAUTH_TOKEN": OAUTH_TOKEN},
        )
    ):
        if message is None:
            continue
        if isinstance(message, ResultMessage):
            result = message.result.strip()
            if "no megapixel" in result.lower():
                return None
            if not _SIMPLE_MP_PATTERN.match(result):
                return None
            return result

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


def extract_resolution_from_pdf(pdf_path: str) -> str | None:
    """Convert PDF to text, then use Claude agent to extract megapixel resolution."""
    reader = PdfReader(pdf_path)
    text = "\n".join(page.extract_text() or "" for page in reader.pages)
    return _run(_query_agent(text))


_ONVIF_VALID_RESPONSES = {"Profile S", "ONVIF listed", "Profile S not listed", "Not supported"}


async def _query_onvif_agent(text: str) -> str | None:
    asyncio.get_running_loop().set_exception_handler(_suppress_cancel_scope)
    prompt = (
        "Review this camera datasheet and determine ONVIF Profile S support.\n"
        "Respond with exactly one of these four options:\n"
        "- 'Profile S' - if ONVIF Profile S is explicitly listed as supported\n"
        "- 'ONVIF listed' - if ONVIF is mentioned/listed but Profile S is not specifically identified\n"
        "- 'Profile S not listed' - if ONVIF is mentioned but Profile S is explicitly absent from the supported profiles\n"
        "- 'Not supported' - if there is no mention of ONVIF support\n"
        "Respond with only one of those four exact strings, nothing else.\n\n"
        f"{text[:20000]}"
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
            allowed_tools=[],
            env={"CLAUDE_CODE_OAUTH_TOKEN": OAUTH_TOKEN},
        )
    ):
        if message is None:
            continue
        if isinstance(message, ResultMessage):
            result = message.result.strip()
            if result in _ONVIF_VALID_RESPONSES:
                return result
            return None

    return None


def extract_onvif_from_pdf(pdf_path: str) -> str | None:
    """Convert PDF to text, then use Claude agent to determine ONVIF Profile S support."""
    reader = PdfReader(pdf_path)
    text = "\n".join(page.extract_text() or "" for page in reader.pages)
    return _run(_query_onvif_agent(text))


def extract_onvif_from_webpage(url: str) -> str | None:
    """Fetch webpage content, then use Claude agent to determine ONVIF Profile S support."""
    from meta_db.http_util import open_url
    try:
        with open_url(url) as resp:
            content = resp.read().decode("utf-8", errors="replace")
    except Exception:
        return None
    return _run(_query_onvif_agent(content))
