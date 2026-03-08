import asyncio
import gc
import os
import re
import sys
import tempfile
import urllib.request
import warnings
from urllib.parse import urlparse

from claude_agent_sdk import query, ClaudeAgentOptions, ResultMessage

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

MANUFACTURER_RULES: dict[str, dict] = {
    "panasonic": {
        "url_strip_prefixes": ["wv-"],
        "validate_pdf_contains_model": True,
    },
}

BROKEN_DOMAINS = [
    "bizpartner.panasonic.net",
    "security.us.panasonic.com",
    "advidia.com",
]

BROKEN_URL_PREFIXES = [
    "https://surveillance.i-pro.com/wp-content/uploads/",
]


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
    model_no_hyphens = model_only.replace("-", "")
    if model_only in filename or model_no_hyphens in filename:
        return True
    rules = MANUFACTURER_RULES.get(manufacturer.lower(), {})
    for prefix in rules.get("url_strip_prefixes", []):
        if model_only.startswith(prefix):
            stripped = model_only[len(prefix):]
            stripped_no_hyphens = stripped.replace("-", "")
            if stripped in filename or stripped_no_hyphens in filename:
                return True
    return False


def _pdf_contains_model(url: str, camera_model: str) -> bool:
    try:
        import pypdf
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=30) as resp:
            pdf_data = resp.read()
        with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as tmp:
            tmp.write(pdf_data)
            tmp_path = tmp.name
        try:
            reader = pypdf.PdfReader(tmp_path)
            text = "".join(page.extract_text() or "" for page in reader.pages)
        finally:
            os.unlink(tmp_path)
        model_token = camera_model.split()[-1].upper()
        return model_token in text.upper()
    except Exception:
        return False


def _url_on_allowed_domain(url: str, domains: list[str]) -> bool:
    hostname = urlparse(url).hostname or ""
    return any(hostname == d or hostname.endswith("." + d) for d in domains)


def _url_on_broken_domain(url: str) -> bool:
    hostname = urlparse(url).hostname or ""
    if any(hostname == d or hostname.endswith("." + d) for d in BROKEN_DOMAINS):
        return True
    return any(url.startswith(prefix) for prefix in BROKEN_URL_PREFIXES)


async def _do_find(
    camera_model: str,
    manufacturer: str,
    excluded_domains: list[str] = [],
    excluded_prefixes: list[str] = [],
    excluded_urls: list[str] = [],
    model: str = "claude-haiku-4-5",
) -> str | None:
    asyncio.get_running_loop().set_exception_handler(_suppress_cancel_scope)
    prompt = (
        f"Search for the PDF datasheet for security camera model: {camera_model}\n"
        f"Return ONLY the direct URL to the PDF datasheet file. No other text, no explanation, just the raw URL."
    )
    if excluded_domains:
        prompt += f"\nDo not use results from these domains: {', '.join(excluded_domains)}"
    if excluded_prefixes:
        prompt += f"\nDo not use URLs that start with: {', '.join(excluded_prefixes)}"
    if excluded_urls:
        prompt += f"\nDo not use these specific URLs: {', '.join(excluded_urls)}"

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
            model=model,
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

    Performs up to 3 attempts. If a returned URL is from a broken domain, retries
    with that domain excluded. If domains is non-empty and the result URL is not on
    an approved domain, a warning is printed but the URL is still returned.
    """
    excluded_domains: list[str] = []
    excluded_prefixes: list[str] = []
    excluded_urls: list[str] = []
    rules = MANUFACTURER_RULES.get(manufacturer.lower(), {})
    validate_pdf = rules.get("validate_pdf_contains_model", False)

    for attempt in range(3):
        llm_model = "claude-haiku-4-5" if attempt == 0 else "claude-sonnet-4-6"
        url = _run(_do_find(camera_model, manufacturer, excluded_domains, excluded_prefixes, excluded_urls, llm_model))
        if url and _url_on_broken_domain(url):
            broken_prefix = next((p for p in BROKEN_URL_PREFIXES if url.startswith(p)), None)
            if broken_prefix:
                print(f"  [{camera_model}] [{llm_model}] URL from broken path ({broken_prefix}), retrying...")
                excluded_prefixes.append(broken_prefix)
            else:
                hostname = urlparse(url).hostname or ""
                print(f"  [{camera_model}] [{llm_model}] URL from broken domain ({hostname}), retrying...")
                excluded_domains.append(hostname)
            continue
        if url and validate_pdf:
            print(f"  [{camera_model}] Validating PDF contains model name...")
            if not _pdf_contains_model(url, camera_model):
                print(f"  [{camera_model}] PDF does not contain model name, rejecting: {url}")
                excluded_urls.append(url)
                continue
        break
    else:
        return None

    if url and domains and not _url_on_allowed_domain(url, domains):
        hostname = urlparse(url).hostname or ""
        print(f"  Warning: URL not on approved domain ({hostname}): {url}")
    return url
