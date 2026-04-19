#!/usr/bin/env python3
"""Test SSL download methods against a known-failing URL."""
import ssl
import http.cookiejar
import urllib.request

URL = "https://www.vivotek.com/resource/download-center/product/download/59411"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
    "Accept-Encoding": "identity",
}


def try_download(label, ssl_ctx=None):
    try:
        jar = http.cookiejar.CookieJar()
        handlers = [urllib.request.HTTPCookieProcessor(jar)]
        if ssl_ctx:
            handlers.append(urllib.request.HTTPSHandler(context=ssl_ctx))
        opener = urllib.request.build_opener(*handlers)
        req = urllib.request.Request(URL, headers=HEADERS)
        with opener.open(req, timeout=30) as resp:
            data = resp.read(1024)
        print(f"[OK ] {label} — {len(data)} bytes read")
        return True
    except Exception as e:
        print(f"[FAIL] {label} — {e}")
        return False


# Method 1: current behavior (no explicit SSL context)
try_download("1. No explicit SSL context (current behavior)")

# Method 2: ssl.create_default_context() — may use system certs
try_download("2. ssl.create_default_context()", ssl.create_default_context())

# Method 3: certifi CA bundle
try:
    import certifi
    ctx = ssl.create_default_context(cafile=certifi.where())
    try_download("3. certifi CA bundle", ctx)
except ImportError:
    print("[SKIP] 3. certifi not installed")

# Method 4: SSL verification disabled (last resort)
ctx_noverify = ssl.create_default_context()
ctx_noverify.check_hostname = False
ctx_noverify.verify_mode = ssl.CERT_NONE
try_download("4. SSL verification disabled (insecure fallback)", ctx_noverify)
