"""Turns the owner's plain text into safe HTML."""

import re

from markupsafe import Markup, escape


def simple_markup(text: str) -> Markup:
    """Turns the owner's plain text into HTML: "# heading", "- list item", paragraphs."""
    html: list[str] = []
    for block in re.split(r"\n\s*\n", text.strip()):
        paragraph: list[Markup] = []
        items: list[Markup] = []

        def flush() -> None:
            if paragraph:
                html.append(f"<p>{'<br>'.join(paragraph)}</p>")
                paragraph.clear()
            if items:
                html.append("<ul>" + "".join(f"<li>{item}</li>" for item in items) + "</ul>")
                items.clear()

        for line in block.splitlines():
            if line.startswith("# "):
                flush()
                html.append(f"<h2>{escape(line[2:])}</h2>")
            elif line.startswith("- "):
                if paragraph:
                    flush()
                items.append(escape(line[2:]))
            else:
                if items:
                    flush()
                paragraph.append(escape(line))
        flush()
    return Markup("\n".join(html))
