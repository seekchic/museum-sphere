#!/usr/bin/env python3
"""
Local proxy + static server for the Museum Sphere gallery.

Why this exists: the Art Institute of Chicago image host (www.artic.edu/iiif)
sits behind Cloudflare bot protection. Browser sub-resource / crossOrigin image
requests get served a Cloudflare "Just a moment..." challenge instead of the
JPEG, so the app can't load any art directly.

This server fetches the API + images server-to-server with a browser-like
User-Agent (and a Referer for images), which passes the basic Cloudflare check,
and re-serves everything same-origin. That kills three birds at once:
  - Cloudflare bot challenge  -> bypassed via browser headers
  - CORS                      -> gone, everything is same-origin
  - canvas tainting           -> gone

Run:  python3 server.py 5178   (or double-click start.command)
"""
import http.server
import socketserver
import urllib.request
import urllib.parse
import os
import sys

PORT = int(sys.argv[1]) if len(sys.argv) > 1 else int(os.environ.get("PORT", 5178))
DIRECTORY = os.path.dirname(os.path.abspath(__file__))

BROWSER_UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
              "AppleWebKit/537.36 (KHTML, like Gecko) "
              "Chrome/126.0.0.0 Safari/537.36")

API_BASE = "https://api.artic.edu/api/v1/artworks/search"
IIIF_BASE = "https://www.artic.edu/iiif/2"

# The Metropolitan Museum of Art open-access API (no key required).
# search returns object IDs only, so the app fetches each object separately.
MET_API = "https://collectionapi.metmuseum.org/public/collection/v1"
MET_IMG_HOST = "images.metmuseum.org"


class Handler(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=DIRECTORY, **kwargs)

    def log_message(self, fmt, *args):
        sys.stderr.write("[server] " + (fmt % args) + "\n")

    def _proxy(self, url, referer=None, fallback_ct="application/octet-stream"):
        headers = {
            "User-Agent": BROWSER_UA,
            "Accept": "*/*",
            "Accept-Language": "en-US,en;q=0.9",
        }
        if referer:
            headers["Referer"] = referer
        req = urllib.request.Request(url, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                data = resp.read()
                ct = resp.headers.get("Content-Type", fallback_ct)
            self.send_response(200)
            self.send_header("Content-Type", ct)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "public, max-age=3600")
            self.end_headers()
            self.wfile.write(data)
        except Exception as exc:                       # noqa: BLE001
            self.log_message("proxy failed for %s : %s", url, exc)
            try:
                self.send_error(502, "upstream fetch failed")
            except Exception:                          # client already gone
                pass

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)

        # AIC search API  ->  /api?<same query string as artic search>
        if parsed.path == "/api":
            self._proxy(API_BASE + "?" + parsed.query,
                        fallback_ct="application/json")
            return

        # IIIF image  ->  /img/<image_id>?s=<width>
        if parsed.path.startswith("/img/"):
            image_id = parsed.path[len("/img/"):].strip("/")
            size = urllib.parse.parse_qs(parsed.query).get("s", ["600"])[0]
            if not image_id.replace("-", "").isalnum():
                self.send_error(400, "bad image id")
                return
            if not size.isdigit():
                size = "600"
            url = "%s/%s/full/%s,/0/default.jpg" % (IIIF_BASE, image_id, size)
            self._proxy(url, referer="https://www.artic.edu/",
                        fallback_ct="image/jpeg")
            return

        # Met search  ->  /met-search?<same query as Met search> (returns objectIDs)
        if parsed.path == "/met-search":
            self._proxy(MET_API + "/search?" + parsed.query,
                        fallback_ct="application/json")
            return

        # Met object  ->  /met-object?id=<objectID>
        if parsed.path == "/met-object":
            oid = urllib.parse.parse_qs(parsed.query).get("id", [""])[0]
            if not oid.isdigit():
                self.send_error(400, "bad object id")
                return
            self._proxy(MET_API + "/objects/" + oid,
                        fallback_ct="application/json")
            return

        # Met image  ->  /met-img?u=<encoded images.metmuseum.org url>
        if parsed.path == "/met-img":
            u = urllib.parse.parse_qs(parsed.query).get("u", [""])[0]
            p = urllib.parse.urlparse(u)
            if p.scheme != "https" or p.netloc != MET_IMG_HOST:
                self.send_error(400, "bad image host")
                return
            self._proxy(u, referer="https://www.metmuseum.org/",
                        fallback_ct="image/jpeg")
            return

        # everything else: static files (index.html, vendor/*, etc.)
        return super().do_GET()


class ThreadingServer(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


if __name__ == "__main__":
    with ThreadingServer(("", PORT), Handler) as httpd:
        print("Museum Sphere serving on http://localhost:%d" % PORT)
        httpd.serve_forever()
