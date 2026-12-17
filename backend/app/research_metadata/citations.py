"""Edition-local citations. Never substitute an associated publication DOI."""

import re


def clean(text):
    return " ".join(text.split())


def tex(s):
    escapes = {
        "\\": r"\textbackslash{}",
        "~": r"\textasciitilde{}",
        "^": r"\textasciicircum{}",
    }
    return "".join(escapes.get(c, "\\" + c if c in "{}$%#&_" else c) for c in clean(s))


def render(item, format):
    v = item.version
    title = clean(item.title)
    names = [clean(a) for a in item.authors if clean(a)]
    year = (
        item.published[:4]
        if item.published and re.match(r"^\d{4}", item.published)
        else ""
    )
    url = v.source_link.url
    doi = v.external_id if item.record.source == "crossref" else ""
    if format == "ris":
        pairs = [
            ("TY", "GEN"),
            ("TI", title),
            *(("AU", n) for n in names),
            ("PY", year),
            ("DO", doi),
            ("UR", url),
        ]
        return (
            "".join(f"{key}  - {value}\r\n" for key, value in pairs if value)
            + "ER  - \r\n"
        )
    if format == "bibtex":
        is_arxiv = item.record.source == "arxiv"
        fields = {
            "title": tex(title),
            "author": " and ".join(tex(n) for n in names),
            "year": year,
            "eprint": tex(v.external_id) if is_arxiv else "",
            "archivePrefix": "arXiv" if is_arxiv else "",
            "primaryClass": tex(item.categories[0]) if is_arxiv and item.categories else "",
            "doi": tex(doi),
            "url": tex(url),
        }
        return (
            "@misc{"
            + v.id
            + ",\n"
            + ",\n".join(
                "  " + k + " = {" + val + "}" for k, val in fields.items() if val
            )
            + "\n}\n"
        )
    authors = ", ".join(names)
    if format == "mla":
        author = names[0] + ", et al." if len(names) > 2 else " and ".join(names)
        container = "arXiv" if item.record.source == "arxiv" else ""
        locator = ", ".join(filter(None, [container, year, url]))
        return " ".join(filter(None, [author.rstrip(".") + "." if author else "",
                                     "“" + title.rstrip(".") + ".”", locator + "."]))
    if format == "ieee":
        return ", ".join(filter(None, [authors, "“" + title + "”", year, url]))
    if format == "apa":
        return " ".join(
            filter(
                None, [authors, ("(" + year + ")." if year else ""), title + ".", url]
            )
        )
    return ". ".join(filter(None, [authors, title, year, url]))
