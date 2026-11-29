"""Local operation approval and URL validation."""

import re
from urllib.parse import urlsplit

METHODS = frozenset("get post put patch delete head options trace".split())
SEGMENT = re.compile(r"[A-Za-z0-9_-][A-Za-z0-9_.~-]{0,127}")
TEMPLATE = re.compile(r"\{([A-Za-z_][A-Za-z_0-9]*)\}")


def origin(url):
    parts = urlsplit(url)
    if (
        parts.scheme != "https"
        or not parts.hostname
        or parts.username is not None
        or parts.port not in (None, 443)
        or parts.fragment
        or not re.fullmatch(r"[a-z0-9-]+(?:\.[a-z0-9-]+)+", parts.hostname)
    ):
        raise ValueError("expected a public HTTPS hostname on port 443")
    return f"https://{parts.hostname}"


def safe_path(path, template=False):
    if template:
        path = TEMPLATE.sub("placeholder", path)
    return path.startswith("/") and (
        path == "/" or all(SEGMENT.fullmatch(part) for part in path[1:].split("/"))
    )


def rejection(provider, method, path, operation):
    if method != "get":
        return "Only reviewed GET routes are supported"
    if provider.get("paid") or provider["source_type"] == "third_party":
        return "Paid and third-party scraper execution is disabled"
    reviewed_public = provider.get("anonymous_get", {}).get(path)
    if (
        operation["security"]
        and {} not in operation["security"]
        and not reviewed_public
    ):
        return "The spec declares authentication"
    if not safe_path(path, template=True) or re.search(
        r"/(?:exports?|admin|attachments|bulk)(?:[/{]|$)", path, re.I
    ):
        return "Path or operation scope is excluded"
    if operation["request_body"] is not None:
        return "GET request bodies are unsupported"
    if not any(p == path for p in provider.get("approved_get", [])):
        return "Route lacks explicit opportunity and read-only approval"
    parameters = operation["parameters"]
    placeholders = set(TEMPLATE.findall(path))
    if placeholders != {p["name"] for p in parameters if p["in"] == "path"}:
        return "Path parameters do not match the template"
    names = set()
    for parameter in parameters:
        location = parameter["in"]
        schema = parameter.get("schema", {})
        style = "simple" if location == "path" else "form"
        if (
            location not in {"path", "query"}
            or parameter["name"] in names
            or parameter.get("style", style) != style
            or parameter.get("allowReserved")
            or schema.get("type") not in {"string", "integer", "number", "boolean"}
            or (location == "path" and not parameter.get("required"))
        ):
            return "Parameter serialization cannot be represented faithfully"
        names.add(parameter["name"])
    return None
