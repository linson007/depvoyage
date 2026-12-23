"""Small bounded JSON POST client for explicit operator endpoints only."""

import http.client
import json
from urllib.parse import urlsplit

from depvoyage.json_util import unique


def post(endpoint, suffix, payload, *, authorization=None, timeout=30):
    url = urlsplit(endpoint)
    local = url.scheme == "http" and url.hostname in ("127.0.0.1", "::1")
    if (
        not url.hostname
        or url.username is not None
        or url.query
        or url.fragment
        or (url.scheme != "https" and not local)
    ):
        raise ValueError("Use HTTPS or a loopback HTTP endpoint without embedded credentials")
    headers = {"Content-Type": "application/json", "Accept": "application/json"}
    if authorization:
        headers["Authorization"] = authorization
    connection = http.client.HTTPConnection if local else http.client.HTTPSConnection
    client = connection(url.hostname, url.port, timeout=timeout)
    try:
        client.request(
            "POST", url.path.rstrip("/") + suffix, json.dumps(payload, allow_nan=False).encode(), headers
        )
        response = client.getresponse()
        if response.status != 200:
            raise ValueError(f"Endpoint returned HTTP {response.status}")
        body = response.read(2**20 + 1)
        if len(body) > 2**20:
            raise ValueError("Response exceeds 1 MiB")
        obj = json.loads(body, object_pairs_hook=unique)
        if not isinstance(obj, dict) or "error" in obj or "error_code" in obj:
            raise ValueError("Invalid service response")
        return obj
    finally:
        client.close()
