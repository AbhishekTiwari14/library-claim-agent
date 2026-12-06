from importlib.metadata import version
from pathlib import Path

# Line numbers and parser locals are specific to the pinned websockets release.
PARSER_CHECKS = {
    248: "status line could not be split into protocol, code and reason",
    250: "status line protocol is not HTTP/1.1",
    256: "status code is not an integer",
    260: "status code is outside 100–599",
    264: "reason phrase contains disallowed bytes",
    352: "header line has no colon",
    354: "header name is not a valid token",
    357: "header value contains disallowed bytes",
    400: "chunk size is not valid hexadecimal",
    409: "body chunk is missing its CRLF terminator",
}
ALLOWED_PROTOCOLS = {
    b"HTTP/1.0": "HTTP/1.0",
    b"HTTP/1.1": "HTTP/1.1",
    b"HTTP/2": "HTTP/2",
    b"HTTP/3": "HTTP/3",
}


def parser_diagnostic(exc: BaseException) -> str:
    """Describe the innermost HTTP parser failure using allowlisted fields."""
    trace = exc.__traceback__
    if trace is None:
        return ""
    while trace.tb_next is not None:
        trace = trace.tb_next
    frame = trace.tb_frame
    source = Path(frame.f_code.co_filename)
    if source.name != "http11.py" or source.parent.name != "websockets":
        return ""

    line = trace.tb_lineno
    fields = [f"parser=websockets/http11.py:{line}"]
    if isinstance(exc, ValueError) and version("websockets") == "15.0.1":
        if line in PARSER_CHECKS:
            fields.append(f"reason={PARSER_CHECKS[line]}")
        if frame.f_code.co_name == "parse" and line in (250, 256, 260, 264):
            token = frame.f_locals.get("protocol")
            protocol = "unknown"
            if isinstance(token, (bytes, bytearray)):
                protocol = ALLOWED_PROTOCOLS.get(bytes(token), "unknown")
            fields.append(f"rejected_protocol={protocol}")
            code = frame.f_locals.get("raw_status_code")
            if (
                isinstance(code, (bytes, bytearray))
                and len(code) == 3
                and code.isdigit()
            ):
                fields.append(f"rejected_status={code.decode('ascii')}")
    return ", ".join(fields)
