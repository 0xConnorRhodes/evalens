import urllib.request
import http.cookiejar

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
    "Accept-Encoding": "identity",
}

url = "https://www.2n.com/en-US/download/ip_force_datasheet_letter_uspdf"
jar = http.cookiejar.CookieJar()
opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
req = urllib.request.Request(url, headers=HEADERS)
with opener.open(req, timeout=30) as resp:
    data = resp.read()
print("Downloaded", len(data), "bytes")
print("Is PDF:", data[:4] == b"%PDF")
