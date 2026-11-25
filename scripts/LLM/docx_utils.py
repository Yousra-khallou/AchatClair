"""Text that mammoth ignores in .docx files: page headers, footers and text boxes.
Pure standard library (zipfile + xml), no extra dependency."""
import re
import zipfile
import xml.etree.ElementTree as ET

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def _paragraphs(root):
    out = []
    for p in root.iter(W + "p"):
        txt = "".join(t.text or "" for t in p.iter(W + "t")).strip()
        if txt:
            out.append(txt)
    return out


def extra_blocks(path):
    """Return {'header': [...], 'footer': [...], 'textbox': [...]} (lists of paragraph texts)."""
    res = {"header": [], "footer": [], "textbox": []}
    with zipfile.ZipFile(path) as z:
        for name in sorted(z.namelist()):
            m = re.fullmatch(r"word/(header|footer)\d*\.xml", name)
            if m:
                res[m.group(1)] += _paragraphs(ET.fromstring(z.read(name)))
        if "word/document.xml" in z.namelist():
            root = ET.fromstring(z.read("word/document.xml"))
            for tb in root.iter(W + "txbxContent"):
                res["textbox"] += _paragraphs(tb)
    for k in res:                       # remove exact duplicates, keep order
        res[k] = list(dict.fromkeys(res[k]))
    return res


def _flat(s):
    return re.sub(r"[\s*|#_>\-]+", " ", s).strip().lower()


def merge_into_markdown(md, blocks):
    """Put header text before the body, footer after it; text boxes only if not already in the body."""
    body = _flat(md)
    head = [t for t in blocks["header"] if _flat(t) not in body]
    box = [t for t in blocks["textbox"] if _flat(t) not in body]
    foot = [t for t in blocks["footer"] if _flat(t) not in body]
    top = "\n\n".join(head + box)
    out = (top + "\n\n" if top else "") + md
    if foot:
        out += "\n\n" + "\n\n".join(foot)
    return out


def all_extra_text(path):
    b = extra_blocks(path)
    return "\n".join(b["header"] + b["textbox"] + b["footer"])


def body_text(path):
    """Independent 'ground source' text of a .docx (document, headers, footers, notes).
    Line breaks (w:br), carriage returns and tabs become spaces, so words never get glued
    together (mammoth.extract_raw_text drops <w:br/> and glues 'BC-2026-004' + 'Date')."""
    lines = []
    with zipfile.ZipFile(path) as z:
        names = [n for n in z.namelist()
                 if re.fullmatch(r"word/(document|header\d*|footer\d*|footnotes|endnotes)\.xml", n)]
        for n in sorted(names, key=lambda x: (x != "word/document.xml", x)):
            root = ET.fromstring(z.read(n))
            for p in root.iter(W + "p"):
                buf = []
                for el in p.iter():
                    if el.tag == W + "t":
                        buf.append(el.text or "")
                    elif el.tag in (W + "br", W + "cr", W + "tab"):
                        buf.append(" ")
                line = "".join(buf).strip()
                if line:
                    lines.append(line)
    return "\n".join(lines)