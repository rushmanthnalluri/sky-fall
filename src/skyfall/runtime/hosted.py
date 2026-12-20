"""One HTTPS Chat Completions destination per grant, with no ambient credentials."""

import hashlib
import http.client
import ipaddress
import re
import socket
import ssl
from dataclasses import dataclass
from urllib.parse import urlsplit

import pywintypes

from skyfall.desktop.store import vault

HOSTED = "Hosted compatible"
_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")
_PATH = re.compile(r"(?:/[A-Za-z0-9_-][A-Za-z0-9._~-]*)*/chat/completions")


def canonical_url(text):
    """Only accept complete, unambiguous ASCII HTTPS URLs, without URL credentials."""
    message = "Enter a public HTTPS URL ending in /chat/completions"
    if not text.isascii() or not text.isprintable() or len(text) > 320 or any(c in text for c in " \\?#@%"):
        raise ValueError(message)
    url = urlsplit(text)
    host = url.hostname or ""
    labels = host.split(".")
    if (
        url.scheme != "https"
        or not _PATH.fullmatch(url.path)
        or len(host) > 253
        or len(labels) < 2
        or any(not _LABEL.fullmatch(label) for label in labels)
        or not labels[-1].isalpha()
        or labels[-1] in {"localhost", "internal", "local", "lan", "home", "onion"}
        or url.netloc.endswith(":")
    ):
        raise ValueError(message)
    port = url.port
    if port not in (None, 443) and port < 1024:
        raise ValueError("Use HTTPS port 443 or a port above 1023")
    authority = host if port in (None, 443) else f"{host}:{port}"
    return f"https://{authority}{url.path}"


def public_connection(host, port):
    """Pin the connection to a checked DNS answer. Verify TLS using the original name."""
    answers = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM, proto=socket.IPPROTO_TCP)
    if not answers:
        raise RuntimeError("No address for the hosted endpoint")
    for family, _, _, _, address in answers:
        ip = ipaddress.ip_address(address[0])
        if (
            family not in (socket.AF_INET, socket.AF_INET6)
            or not ip.is_global
            or ip.is_multicast
            or ip.is_reserved
            or ip.is_loopback
            or ip.is_link_local
            or ip.is_unspecified
            or (ip.version == 6 and (ip.ipv4_mapped or ip.sixtofour or ip.teredo or ip.is_site_local))
        ):
            raise RuntimeError("Hosted endpoints require public addresses only")
    context = ssl.create_default_context()
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    for family, kind, proto, _, address in answers:
        stream = socket.socket(family, kind, proto)
        stream.settimeout(40)
        try:
            stream.connect(address)
        except OSError:
            stream.close()
            continue
        try:
            tls = context.wrap_socket(stream, server_hostname=host)
        except OSError:
            stream.close()
            raise
        connection = http.client.HTTPSConnection(host, port, timeout=40, context=context)
        connection.sock = tls
        return connection
    raise RuntimeError("Hosted endpoint unavailable")


@dataclass(frozen=True)
class HostedEndpoint:
    url: str

    def __post_init__(self):
        object.__setattr__(self, "url", canonical_url(self.url))

    @property
    def credential_name(self):
        # Credential Manager target names are case insensitive. Paths need not be.
        return "model/hosted/" + hashlib.sha256(self.url.encode("ascii")).hexdigest()

    def post(self, data):
        try:
            key = vault(self.credential_name)
        except (pywintypes.error, OSError, UnicodeError):
            raise RuntimeError("Store a dedicated API key for this exact endpoint in Settings") from None
        if not key or not key.isascii() or not key.isprintable() or " " in key:
            raise RuntimeError("Check the API key for this endpoint")
        target = urlsplit(self.url)
        connection = public_connection(target.hostname, target.port or 443)
        try:
            # http.client does not follow redirects or apply environment proxy settings.
            connection.request(
                "POST",
                target.path,
                body=data,
                headers={
                    "Content-Type": "application/json",
                    "Authorization": "Bearer " + key,
                },
            )
            response = connection.getresponse()
            if 300 <= response.status < 400:
                raise RuntimeError(
                    "Hosted endpoint redirected. Enter the final trusted URL and authorize it separately."
                )
            if response.status != 200:
                raise RuntimeError(f"Hosted endpoint returned HTTP {response.status}")
            return response.read(1048577)
        except http.client.HTTPException:
            raise RuntimeError("Invalid HTTPS response from hosted endpoint") from None
        finally:
            connection.close()
