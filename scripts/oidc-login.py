#!/usr/bin/env python3
"""Complete the local Dex/OIDC login and save a proxy cookie jar for tests."""

import http.cookiejar
import os
import ssl
import sys
import urllib.error
import urllib.parse
import urllib.request
from html.parser import HTMLParser


class RedirectCookies(urllib.request.HTTPRedirectHandler):
    def __init__(self):
        super().__init__()
        self.headers = []

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        self.headers.extend(headers.get_all("Set-Cookie") or [])
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class FormAction(HTMLParser):
    def __init__(self):
        super().__init__()
        self.action = None
        self.fields = {}

    def handle_starttag(self, tag, attrs):
        values = dict(attrs)
        if tag == "form" and self.action is None:
            self.action = values.get("action", "")
        if tag == "input" and values.get("type") == "hidden" and values.get("name"):
            self.fields[values["name"]] = values.get("value", "")


def main() -> int:
    if len(sys.argv) != 2:
        print("usage: scripts/oidc-login.py COOKIE_JAR", file=sys.stderr)
        return 2
    base = os.environ["TRACEMELT_OIDC_BASE_URL"].rstrip("/")
    jar = http.cookiejar.MozillaCookieJar(sys.argv[1])
    redirects = RedirectCookies()
    opener = urllib.request.build_opener(
        redirects,
        urllib.request.HTTPCookieProcessor(jar),
        urllib.request.HTTPSHandler(context=ssl.create_default_context(
            cafile=os.environ.get("TRACEMELT_CA_FILE", ".secrets/tls/ca.crt"))),
    )
    response = opener.open(base + "/oauth2/start?rd=/", timeout=20)
    parser = FormAction()
    parser.feed(response.read(1_000_000).decode("utf-8"))
    if parser.action is None:
        raise RuntimeError("OIDC login form was not returned")
    action = urllib.parse.urljoin(response.geturl(), parser.action)
    body = urllib.parse.urlencode({
        "login": os.environ["TRACEMELT_DEX_USER_EMAIL"],
        "password": os.environ["TRACEMELT_DEX_USER_PASSWORD"],
    }).encode()
    response = opener.open(urllib.request.Request(action, data=body, method="POST"), timeout=20)
    if not any(cookie.name == "__Host-tracemelt" for cookie in jar):
        parser = FormAction()
        parser.feed(response.read(1_000_000).decode("utf-8"))
        if parser.action is None:
            raise RuntimeError("OIDC approval form was not returned")
        action = urllib.parse.urljoin(response.geturl(), parser.action)
        try:
            response = opener.open(urllib.request.Request(
                action, data=urllib.parse.urlencode({**parser.fields, "approval": "approve"}).encode(),
                method="POST"), timeout=20)
        except urllib.error.HTTPError as exc:
            detail = exc.read(1000).decode("utf-8", errors="replace")
            raise RuntimeError(f"OIDC approval failed at {exc.geturl()} with HTTP {exc.code}: {detail}") from exc
    if response.status != 200 or not any(cookie.name == "__Host-tracemelt" for cookie in jar):
        raise RuntimeError(f"OIDC login failed at {response.geturl()} with HTTP {response.status}")
    if not any("__Host-tracemelt" in header and "HttpOnly" in header and "Secure" in header
               for header in redirects.headers):
        raise RuntimeError("OIDC session cookie is not HttpOnly and Secure")
    fd = os.open(sys.argv[1], os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    os.close(fd)
    jar.save(sys.argv[1])
    print("OIDC login succeeded")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
