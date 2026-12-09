"""Independent readback of rendered text against the verified draft IR.

This module does not import the renderer. It rebuilds the expected lines from the IR and the
pinned template set, then compares exact bytes.
"""

NAMES = {"REPORT": "report.txt", "ADDENDUM": "addendum.txt"}


class ReadbackError(Exception):
    pass


def expected_lines(ir, templates):
    out = {}
    for doc in ir["documents"]:
        lines = []
        for sec in doc["sections"]:
            for b in sec["blocks"]:
                if b["type"] == "TEMPLATE" and templates["templates"].get(b["template_id"]) != b["text"]:
                    raise ReadbackError("template")
                lines.append(b["text"])
        out[NAMES[doc["kind"]]] = lines
    return out


def check_text_files(files, ir, templates):
    want = expected_lines(ir, templates)
    if set(files) != set(want):
        raise ReadbackError("file set")
    for name, lines in want.items():
        data = files[name]
        if type(data) is not bytes:
            raise ReadbackError("type")
        try:
            text = data.decode("ascii", errors="strict")
        except UnicodeDecodeError:
            raise ReadbackError("encoding") from None
        if "\r" in text or not text.endswith("\n"):
            raise ReadbackError("line ends")
        got = text[:-1].split("\n")
        if got != lines:
            raise ReadbackError("lines")
        if any(not all(0x20 <= ord(c) <= 0x7E for c in line) for line in got):
            raise ReadbackError("characters")


def check_render_envelope(env, ir, templates, identity, case_id, draft_digest, template_digest):
    if not isinstance(env, dict) or set(env) != {"renderer_version", "identity", "case_id", "draft_digest",
                                                 "template_digest", "files"}:
        raise ReadbackError("envelope")
    if (env["renderer_version"] != "r1" or env["identity"] != identity or env["case_id"] != case_id
            or env["draft_digest"] != draft_digest or env["template_digest"] != template_digest):
        raise ReadbackError("pins")
    check_text_files(env["files"], ir, templates)
