"""content 归一化：把 message.content 摊平成纯文本。

`content` 不一定是 str ——多模态消息里它是 **parts 列表**
（`[{"type":"text","text":...}, {"type":"image_url","image_url":{...}}]`）。
凡是拿 content 当字符串用（切片 / strip / startswith / len 计数）的地方，
都应先过这里，否则遇到 parts 会 AttributeError 或量到错的长度。
"""

from typing import Any, cast

IMAGE_PLACEHOLDER = "[图]"


def plain_text(content: Any) -> str:
    """把 content 归一化成文本；image part 折算成占位符 `[图]`。"""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        out: list[str] = []
        for raw in cast("list[Any]", content):
            if isinstance(raw, dict):
                part = cast("dict[str, Any]", raw)
                t = part.get("type")
                if t == "text":
                    out.append(str(part.get("text") or ""))
                elif t in ("image_url", "image"):
                    out.append(IMAGE_PLACEHOLDER)
        return "\n".join(out)
    return ""
