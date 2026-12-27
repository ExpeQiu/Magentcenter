"""简报栏目、来源与引用校验。正式 Markdown 只由 render 拼装。"""

BODY_LIMIT = 800
# 点号不转义：样例来源是 notes.txt，预期简报保持原样。
_MARKDOWN_SPECIAL = set("\\`*_{}[]()#+-!|>")


def escape_markdown(text: str) -> str:
    return "".join(f"\\{char}" if char in _MARKDOWN_SPECIAL else char for char in text)


def _has_break(value: str) -> bool:
    return "\n" in value or "\r" in value


def verify(task: dict, proposal: dict, evidence: dict) -> list[dict]:
    """返回逐栏错误。空列表表示引用确实来自本次读取的原文快照。"""
    source = task["source"]
    if source not in evidence:
        return [
            {
                "section": None,
                "code": "unread",
                "message": "完成前没有成功读取",
            }
        ]
    snapshot = evidence[source]["text"]
    sections = proposal["sections"]
    errors: list[dict] = []
    headings = [item["heading"] for item in sections]
    if headings != list(task["sections"]):
        errors.append(
            {
                "section": None,
                "code": "section_mismatch",
                "message": "栏目名称或顺序与任务不一致",
            }
        )
    total = 0
    for item in sections:
        heading = item["heading"]
        body = item["body"]
        quote = item["quote"]
        quoted_source = item["source"]
        if not isinstance(body, str) or body.strip() == "":
            errors.append(
                {"section": heading, "code": "empty_body", "message": "正文为空"}
            )
        elif _has_break(body):
            errors.append(
                {"section": heading, "code": "multiline", "message": "正文必须是单行"}
            )
        else:
            total += len(body)
        if not isinstance(quote, str) or quote.strip() == "":
            errors.append(
                {"section": heading, "code": "empty_quote", "message": "引用为空"}
            )
        elif _has_break(quote):
            errors.append(
                {"section": heading, "code": "multiline", "message": "引用必须是单行"}
            )
        elif quote.strip() not in snapshot:
            errors.append(
                {
                    "section": heading,
                    "code": "quote_mismatch",
                    "message": "引用不是对应快照中的连续原文",
                }
            )
        if (
            not isinstance(quoted_source, str)
            or quoted_source.strip() == ""
            or _has_break(quoted_source)
            or quoted_source != source
        ):
            errors.append(
                {
                    "section": heading,
                    "code": "bad_source",
                    "message": "来源不是已读取的资料",
                }
            )
    if total > BODY_LIMIT:
        errors.append(
            {
                "section": None,
                "code": "body_too_long",
                "message": "正文合计超过 800 个字符",
            }
        )
    return errors


def render(task: dict, proposal: dict) -> str:
    lines = [f"# {escape_markdown(task['goal'])}", ""]
    for item in proposal["sections"]:
        lines.append(f"## {escape_markdown(item['heading'])}")
        lines.append(escape_markdown(item["body"]))
        lines.append("")
        lines.append(f"> {escape_markdown(item['quote'])}")
        lines.append(f"来源：{escape_markdown(item['source'])}")
        lines.append("")
    return "\n".join(lines)
