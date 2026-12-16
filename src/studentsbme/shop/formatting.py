"""Non-nested markup for Telegram draft previews."""

import re

TOKEN = re.compile(r'\[(/?)(b|i|quote|code|spoiler|link)(?:=(https://[^\s\[\]<>"]+))?\]')
TYPES = dict(
    b="bold", i="italic", quote="blockquote", code="code", spoiler="spoiler", link="text_link"
)


def rich(source):
    text = ""
    entities = []
    opened = None
    cursor = 0
    for token in TOKEN.finditer(source):
        text += source[cursor : token.start()]
        cursor = token.end()
        closing, name, url = token.groups()
        offset = len(text.encode("utf-16-le")) // 2
        if closing:
            if not opened or opened["type"] != TYPES[name] or url or opened["offset"] == offset:
                raise ValueError("قالب ناقص")
            entities.append(dict(opened, length=offset - opened["offset"]))
            opened = None
        else:
            if opened or (name == "link") != bool(url):
                raise ValueError("قالب نامعتبر")
            opened = dict(type=TYPES[name], offset=offset)
            if url:
                opened["url"] = url
    if opened or len(entities) > 100:
        raise ValueError("قالب ناقص یا بلند")
    return dict(text=text + source[cursor:], entities=entities)
