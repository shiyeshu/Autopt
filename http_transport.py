"""Fixed HTTP subprocess transport; isolated to allow hard timeout/cancellation.

Input/output are UTF-8 JSON on stdio. Never import application configuration.
"""
from __future__ import annotations

import json
import sys
import urllib.error
import urllib.request


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def main():
    request_data = json.load(sys.stdin)
    options = request_data["options"]
    body = options.get("body")
    request = urllib.request.Request(request_data["url"], data=body.encode("utf-8") if body is not None else None,
                                     method=options["method"], headers=options["headers"])
    try:
        response = urllib.request.build_opener(NoRedirect()).open(request, timeout=options["timeout"])
    except urllib.error.HTTPError as exc:
        response = exc
    with response:
        content = response.read(2_000_001)
        charset = response.headers.get_content_charset() or "utf-8"
        try:
            text = content[:2_000_000].decode(charset, errors="replace")
        except LookupError:
            text = content[:2_000_000].decode("utf-8", errors="replace")
        output = {"http_status": response.code, "response_headers": dict(response.headers.items()),
                  "body": text, "truncated": len(content) > 2_000_000}
    print(json.dumps(output, ensure_ascii=False))


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(json.dumps({"error": str(exc)[:500]}, ensure_ascii=False))
        raise SystemExit(1)
