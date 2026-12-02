"""A chat model served on this machine through an OpenAI-compatible HTTP endpoint (ADR-0045).

Ollama (`http://127.0.0.1:11434/v1`) and the llama.cpp server both speak it.
Session text goes into the request body, so the client keeps the request on
this machine: the host must be loopback when the config is read and must still
resolve only to loopback addresses when the request is sent, proxy settings
from the environment are ignored, and redirects are refused. The reply is
returned to the caller and never logged; errors name only a status code or an
exception type, never a body.
"""
from __future__ import annotations

import http.client
import ipaddress
import json
import socket
import urllib.error
import urllib.request
from typing import Dict, List
from urllib.parse import urlsplit

from .config import LabelingConfig, is_loopback_host

MAX_REPLY_TOKENS = 256  # room for an empty reasoning block before the label


class ModelUnavailable(RuntimeError):
    """The endpoint can't be reached at all. Later requests in the same run would fail the same way."""


class ModelError(RuntimeError):
    """The endpoint answered, but not with a usable completion."""


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D102 - urllib's hook
        raise urllib.error.HTTPError(req.full_url, code, "redirect refused: the endpoint must answer itself",
                                     headers, fp)


def resolves_to_loopback(host: str) -> bool:
    if not is_loopback_host(host):
        return False
    try:
        infos = socket.getaddrinfo(host, None)
    except OSError:
        return False
    return bool(infos) and all(ipaddress.ip_address(info[4][0].split("%")[0]).is_loopback for info in infos)


class LocalModel:
    def __init__(self, labeling: LabelingConfig) -> None:
        self.url = labeling.endpoint + "/chat/completions"
        self.model = labeling.model
        self.timeout = labeling.timeout_seconds
        self._opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())

    def complete(self, messages: List[Dict[str, str]]) -> str:
        host = urlsplit(self.url).hostname or ""
        if not resolves_to_loopback(host):
            raise ModelUnavailable(f"{host} does not resolve to a loopback address only; nothing was sent")
        body = json.dumps({"model": self.model, "messages": messages, "temperature": 0, "stream": False,
                           "max_tokens": MAX_REPLY_TOKENS}).encode("utf-8")
        request = urllib.request.Request(self.url, data=body, method="POST",
                                         headers={"Content-Type": "application/json"})
        try:
            with self._opener.open(request, timeout=self.timeout) as response:
                payload = json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            exc.close()
            raise ModelError(f"HTTP {exc.code}") from None
        except (urllib.error.URLError, socket.timeout, ConnectionError) as exc:
            raise ModelUnavailable(type(getattr(exc, "reason", exc)).__name__) from None
        except http.client.HTTPException as exc:
            # A malformed status line or a cut-off body. The message may quote what the server sent, so only
            # the type is kept.
            raise ModelError(type(exc).__name__) from None
        except OSError as exc:
            raise ModelUnavailable(type(exc).__name__) from None
        except (ValueError, UnicodeDecodeError):
            raise ModelError("the reply is not JSON") from None
        try:
            content = payload["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError):
            raise ModelError("the reply has no choices[0].message.content") from None
        if not isinstance(content, str):
            raise ModelError("the reply content is not text")
        return content
