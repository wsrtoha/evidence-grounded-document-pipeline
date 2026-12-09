"""Plain-text renderer: one line per block, verified text only, LF line ends."""

RENDERER_VERSION = "r1"
FILE_FOR_KIND = {"REPORT": "report.txt", "ADDENDUM": "addendum.txt"}


def render(draft, identity, case_id, draft_digest, template_digest):
    files = {}
    for doc in draft["documents"]:
        lines = [b["text"] for s in doc["sections"] for b in s["blocks"]]
        files[FILE_FOR_KIND[doc["kind"]]] = ("\n".join(lines) + "\n").encode("ascii")
    return {"renderer_version": RENDERER_VERSION, "identity": identity, "case_id": case_id,
            "draft_digest": draft_digest, "template_digest": template_digest, "files": files}
