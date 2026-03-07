import asyncio
import gc

from pypdf import PdfReader
from claude_agent_sdk import query, ClaudeAgentOptions, ResultMessage

OAUTH_TOKEN = "***REMOVED***"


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
