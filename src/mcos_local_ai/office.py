# SPDX-License-Identifier: GPL-3.0-or-later
"""Word, Excel, PowerPoint and PDF files, made from the plain text any AI can write and read back as
plain text. The files are put together here (they're zipped XML), because the libraries for them
aren't packaged for all three kinds of system.

* .docx and .pdf are written from Markdown.
* .pptx from Markdown too: every "# Heading" or "---" starts a slide.
* .xlsx from CSV: "## Name" starts a sheet, a cell that starts with = is a formula, and a line like
  "chart: bar | Sales | A1:B6" draws a chart of those cells (first column: names, first row: series)."""

import base64
import csv
import datetime
import io
import os
import re
import struct
import xml.etree.ElementTree as ET
import zipfile
from xml.sax.saxutils import escape, quoteattr

KINDS = (".docx", ".xlsx", ".pptx", ".pdf")
HEAD = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
OFFICE = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PKG = "http://schemas.openxmlformats.org/package/2006"
TYPES = "application/vnd.openxmlformats-officedocument."
ACCENT = "2D7A4B"


# --- Markdown -------------------------------------------------------------------------------------

def blocks(md):
    """[(kind, value)]: ("h", (level, text)), ("p", text), ("li", (depth, number or None, text)),
    ("code", text), ("quote", text), ("table", rows), ("rule", None)."""
    out, para, lines, i = [], [], md.replace("\r\n", "\n").split("\n"), 0

    def flush():
        if para:
            out.append(("p", " ".join(para)))
            para.clear()
    while i < len(lines):
        line = lines[i]
        s = line.strip()
        i += 1
        if m := re.match(r"(`{3,}|~{3,})", s):
            flush()
            code = []
            while i < len(lines) and not lines[i].strip().startswith(m.group(1)):
                code.append(lines[i])
                i += 1
            i += 1
            out.append(("code", "\n".join(code)))
        elif m := re.match(r"(#{1,6})\s+(.*?)\s*#*$", s):
            flush()
            out.append(("h", (len(m.group(1)), m.group(2))))
        elif re.fullmatch(r"(-\s*){3,}|(\*\s*){3,}|(_\s*){3,}", s):
            flush()
            out.append(("rule", None))
        elif m := re.match(r"(\s*)(?:[-*+•]|(\d+)[.)])\s+(.*)", line):
            flush()
            out.append(("li", (min(4, len(m.group(1).expandtabs(4)) // 2), m.group(2) and int(m.group(2)),
                               m.group(3))))
        elif s.startswith("|") and i < len(lines) and re.fullmatch(r"\|?[\s:|-]*-[\s:|-]*", lines[i].strip()):
            flush()
            rows = [_cells(s)]
            i += 1
            while i < len(lines) and lines[i].strip().startswith("|"):
                rows.append(_cells(lines[i].strip()))
                i += 1
            out.append(("table", rows))
        elif s.startswith(">"):
            flush()
            out.append(("quote", s.lstrip("> ")))
        elif not s:
            flush()
        elif out and out[-1][0] == "li" and not para and line[:1] in " \t":
            depth, n, text = out[-1][1]
            out[-1] = ("li", (depth, n, f"{text} {s}"))
        else:
            para.append(s)
    flush()
    return out


def _cells(line):
    return [c.strip().replace("\\|", "|") for c in re.split(r"(?<!\\)\|", line.strip().strip("|"))]


def runs(text):
    """[(text, bold, italic, code, link)] of one line of Markdown."""
    out = []
    pat = re.compile(r"`([^`]+)`|\*\*\*(.+?)\*\*\*|\*\*(.+?)\*\*|__(.+?)__|(?<![\w*])\*([^*\s][^*]*?)\*(?!\w)|"
                     r"(?<!\w)_([^_\s][^_]*?)_(?!\w)|!?\[([^\]]*)\]\(([^)\s]+)[^)]*\)")

    def go(t, b, i):
        at = 0
        for m in pat.finditer(t):
            if m.start() > at:
                out.append((t[at:m.start()], b, i, False, ""))
            code, both, b1, b2, i1, i2, name, url = m.groups()
            if code:
                out.append((code, b, i, True, ""))
            elif url:
                out.append((name or url, b, i, False, url if re.match(r"https?://|mailto:", url) else ""))
            else:
                go(both or b1 or b2 or i1 or i2, b or bool(both or b1 or b2), i or bool(both or i1 or i2))
            at = m.end()
        if at < len(t):
            out.append((t[at:], b, i, False, ""))
    go(text, False, False)
    return out


def plain(text):
    return "".join(r[0] for r in runs(text))


# --- the zip around it -------------------------------------------------------------------------------

def _x(text):
    """Text for XML, without the characters it can't hold."""
    return escape(re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]", "", str(text)))


def _rels(rows):
    """rows: (id, last part of the type, target, outside?)"""
    return (HEAD + f'<Relationships xmlns="{PKG}/relationships">' + "".join(
        f'<Relationship Id="{i}" Type="{OFFICE}/{t}" Target={quoteattr(to)}'
        + (' TargetMode="External"' if out else "") + "/>" for i, t, to, out in rows) + "</Relationships>")


def _zip(path, main, parts, types):
    """parts: {name: xml}; types: {name: content type after "application/vnd.openxml…"}"""
    parts = {"[Content_Types].xml": HEAD + f'<Types xmlns="{PKG}/content-types"><Default Extension="rels" '
             'ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" '
             'ContentType="application/xml"/><Default Extension="png" ContentType="image/png"/>'
             '<Default Extension="jpeg" ContentType="image/jpeg"/>' + "".join(
                 f'<Override PartName="/{n}" ContentType="{TYPES}{t}+xml"/>' for n, t in types.items())
             + "</Types>",
             "_rels/.rels": _rels([("rId1", "officeDocument", main, False)]), **parts}
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        for name, text in parts.items():
            z.writestr(name, text)


# --- pictures: a paragraph that's only ![name](data:...) ---------------------------------------------------

PICTURE = re.compile(r"!\[([^\]]*)\]\(data:image/(png|jpeg);base64,([A-Za-z0-9+/=]+)\)")


def _pixels(data):
    """(width, height) of a PNG or JPEG, or None."""
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return struct.unpack(">II", data[16:24])
    at = 2
    while data[:2] == b"\xff\xd8" and at + 9 < len(data) and data[at] == 0xff:
        if 0xc0 <= data[at + 1] <= 0xcf and data[at + 1] not in (0xc4, 0xc8, 0xcc):
            h, w = struct.unpack(">HH", data[at + 5:at + 9])
            return w, h
        at += 2 + struct.unpack(">H", data[at + 2:at + 4])[0]
    return None


# --- Word ----------------------------------------------------------------------------------------------

W = f'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" xmlns:r="{OFFICE}"'


def docx(path, md):
    links, body, lists, pics = [], [], [0], []

    def picture(name, kind, data):
        data = base64.b64decode(data)
        size = _pixels(data)
        if not size or not all(size):
            return para(name)
        # (at 96 pixels an inch, and not wider or higher than the page)
        by = min(9525, 5731510 / size[0], 7000000 / size[1])
        ext = " ".join(f'{k}="{max(1, int(n * by))}"' for k, n in zip(("cx", "cy"), size))
        pics.append((f"media/picture{len(pics) + 1}.{kind}", data))
        n, a, pic = len(pics), "http://schemas.openxmlformats.org/drawingml/2006/main", \
            "http://schemas.openxmlformats.org/drawingml/2006/picture"
        called = f'id="{n}" name="Picture {n}" descr={quoteattr(name)}'
        return ('<w:p><w:r><w:drawing><wp:inline xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing">'
                f'<wp:extent {ext}/><wp:docPr {called}/><a:graphic xmlns:a="{a}"><a:graphicData uri="{pic}"><pic:pic xmlns:pic="{pic}">'
                f'<pic:nvPicPr><pic:cNvPr {called}/><pic:cNvPicPr/></pic:nvPicPr><pic:blipFill><a:blip r:embed="rIdP{n}"/><a:stretch>'
                f'<a:fillRect/></a:stretch></pic:blipFill><pic:spPr><a:xfrm><a:off x="0" y="0"/><a:ext {ext}/></a:xfrm>'
                '<a:prstGeom prst="rect"><a:avLst/></a:prstGeom></pic:spPr></pic:pic></a:graphicData></a:graphic></wp:inline>'
                "</w:drawing></w:r></w:p>")

    def text(t, bold=False):
        out = ""
        for part, b, i, code, url in runs(t):
            pr = ("<w:b/>" if b or bold else "") + ("<w:i/>" if i else "")
            if code:
                pr = '<w:rFonts w:ascii="Consolas" w:hAnsi="Consolas" w:cs="Consolas"/>' + pr
            if url:
                pr += f'<w:color w:val="{ACCENT}"/><w:u w:val="single"/>'
            r = f'<w:r><w:rPr>{pr}</w:rPr><w:t xml:space="preserve">{_x(part)}</w:t></w:r>'
            if url:
                links.append(url)
                r = f'<w:hyperlink r:id="rIdL{len(links)}">{r}</w:hyperlink>'
            out += r
        return out

    def para(t, pr="", bold=False):
        return f"<w:p><w:pPr>{pr}</w:pPr>{text(t, bold)}</w:p>"
    before = None
    for kind, v in blocks(md):
        if kind == "h":
            body.append(para(v[1], f'<w:pStyle w:val="Heading{min(v[0], 4)}"/>'))
        elif kind == "p" and (m := PICTURE.fullmatch(v)):
            body.append(picture(*m.groups()))
        elif kind == "p":
            body.append(para(v))
        elif kind == "quote":
            body.append(para(v, '<w:pStyle w:val="Quote"/>'))
        elif kind == "li":
            depth, n, t = v
            if n is not None and (before != "li" or n == 1 and not depth):
                lists[0] += 1             # numbers start at 1 again in every list
            num = 1 if n is None else 1 + max(1, lists[0])
            body.append(para(t, f'<w:pStyle w:val="ListParagraph"/><w:numPr><w:ilvl w:val="{depth}"/>'
                                f'<w:numId w:val="{num}"/></w:numPr>'))
        elif kind == "code":
            for line in v.split("\n"):
                body.append('<w:p><w:pPr><w:pStyle w:val="Code"/></w:pPr><w:r><w:t xml:space="preserve">'
                            f"{_x(line)}</w:t></w:r></w:p>")
        elif kind == "table":
            wide = max(len(r) for r in v)
            col = 9026 // wide
            edge = "".join(f'<w:{s} w:val="single" w:sz="4" w:space="0" w:color="BFC8BF"/>' for s in (
                "top", "left", "bottom", "right", "insideH", "insideV"))
            rows = ""
            for i, r in enumerate(v):
                rows += "<w:tr>" + ("<w:trPr><w:tblHeader/></w:trPr>" if not i else "") + "".join(
                    f'<w:tc><w:tcPr><w:tcW w:w="{col}" w:type="dxa"/>'
                    + ('<w:shd w:val="clear" w:color="auto" w:fill="E3ECDE"/>' if not i else "")
                    + "</w:tcPr>" + para(c, '<w:spacing w:before="40" w:after="40"/>', not i) + "</w:tc>"
                    for c in r + [""] * (wide - len(r))) + "</w:tr>"
            body.append(f'<w:tbl><w:tblPr><w:tblW w:w="{col * wide}" w:type="dxa"/><w:tblBorders>{edge}'
                        "</w:tblBorders></w:tblPr><w:tblGrid>" + f'<w:gridCol w:w="{col}"/>' * wide
                        + f"</w:tblGrid>{rows}</w:tbl><w:p/>")
        elif kind == "rule":
            body.append('<w:p><w:pPr><w:pBdr><w:bottom w:val="single" w:sz="6" w:space="1" '
                        'w:color="BFC8BF"/></w:pBdr></w:pPr></w:p>')
        before = kind

    def style(sid, name, ppr, rpr, base="Normal"):
        return (f'<w:style w:type="paragraph" w:styleId="{sid}"><w:name w:val="{name}"/>'
                f'<w:basedOn w:val="{base}"/><w:next w:val="Normal"/><w:qFormat/><w:pPr>{ppr}</w:pPr>'
                f"<w:rPr>{rpr}</w:rPr></w:style>")
    styles = (HEAD + f'<w:styles {W}><w:docDefaults><w:rPrDefault><w:rPr><w:rFonts w:ascii="Calibri" '
              'w:hAnsi="Calibri" w:cs="Calibri" w:eastAsia="Calibri"/><w:sz w:val="22"/></w:rPr></w:rPrDefault>'
              '<w:pPrDefault><w:pPr><w:spacing w:after="140" w:line="271" w:lineRule="auto"/></w:pPr>'
              '</w:pPrDefault></w:docDefaults><w:style w:type="paragraph" w:default="1" w:styleId="Normal">'
              '<w:name w:val="Normal"/><w:qFormat/></w:style>' + "".join(
                  style(f"Heading{n}", f"heading {n}", f'<w:keepNext/><w:spacing w:before="{sp}" w:after="100"/>'
                        f'<w:outlineLvl w:val="{n - 1}"/>', f'<w:b/><w:color w:val="{ACCENT}"/>'
                        f'<w:sz w:val="{size}"/>')
                  for n, sp, size in ((1, 320, 36), (2, 280, 28), (3, 220, 24), (4, 180, 22)))
              + style("Quote", "Quote", '<w:ind w:left="480"/>', '<w:i/><w:color w:val="5F6D62"/>')
              + style("ListParagraph", "List Paragraph", '<w:spacing w:after="60"/>', "")
              + style("Code", "Code", '<w:shd w:val="clear" w:color="auto" w:fill="EEF3EA"/><w:spacing '
                      'w:after="0" w:line="240" w:lineRule="auto"/>', '<w:rFonts w:ascii="Consolas" '
                      'w:hAnsi="Consolas" w:cs="Consolas"/><w:sz w:val="19"/>') + "</w:styles>")

    def levels(fmt, sign):
        return "".join(f'<w:lvl w:ilvl="{i}"><w:start w:val="1"/><w:numFmt w:val="{fmt}"/><w:lvlText '
                       f'w:val="{sign or f"%{i + 1}."}"/><w:lvlJc w:val="left"/><w:pPr><w:ind w:left="{500 + 400 * i}" '
                       'w:hanging="320"/></w:pPr></w:lvl>' for i in range(5))
    numbers = (HEAD + f'<w:numbering {W}><w:abstractNum w:abstractNumId="0">{levels("bullet", "•")}'
               f'</w:abstractNum><w:abstractNum w:abstractNumId="1">{levels("decimal", "")}</w:abstractNum>'
               '<w:num w:numId="1"><w:abstractNumId w:val="0"/></w:num>' + "".join(
                   f'<w:num w:numId="{n + 1}"><w:abstractNumId w:val="1"/><w:lvlOverride w:ilvl="0">'
                   '<w:startOverride w:val="1"/></w:lvlOverride></w:num>'
                   for n in range(1, max(1, lists[0]) + 1)) + "</w:numbering>")
    doc = (HEAD + f'<w:document {W}><w:body>{"".join(body) or "<w:p/>"}<w:sectPr><w:pgSz w:w="11906" '
           'w:h="16838"/><w:pgMar w:top="1300" w:right="1440" w:bottom="1300" w:left="1440" w:header="700" '
           'w:footer="700" w:gutter="0"/></w:sectPr></w:body></w:document>')
    _zip(path, "word/document.xml", {
        "word/document.xml": doc, "word/styles.xml": styles, "word/numbering.xml": numbers,
        "word/_rels/document.xml.rels": _rels(
            [("rId1", "styles", "styles.xml", False), ("rId2", "numbering", "numbering.xml", False)]
            + [(f"rIdL{i}", "hyperlink", u, True) for i, u in enumerate(links, 1)]
            + [(f"rIdP{i}", "image", to, False) for i, (to, _) in enumerate(pics, 1)]),
        **{f"word/{to}": data for to, data in pics}},
        {"word/document.xml": "wordprocessingml.document.main", "word/styles.xml": "wordprocessingml.styles",
         "word/numbering.xml": "wordprocessingml.numbering"})


# --- Excel ---------------------------------------------------------------------------------------------

S = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
CHARTS = ("bar", "line", "pie")
COLORS = (ACCENT, "C98B2B", "3B6EA8", "A4342B", "7A5BA6", "4FB077", "5F6D62")
FUNCTIONS = re.compile(r"\b(XLOOKUP|FILTER|UNIQUE|SORT|SORTBY|SEQUENCE|LET|LAMBDA|TEXTJOIN|CONCAT|IFS|SWITCH|"
                       r"MAXIFS|MINIFS|TEXTSPLIT|VSTACK|HSTACK)\(", re.I)


def column(i):
    name = ""
    i += 1
    while i:
        i, r = divmod(i - 1, 26)
        name = chr(65 + r) + name
    return name


def sheets(text):
    """[(name, rows, charts)] of the text the AI wrote."""
    out, name, lines, charts = [], "Sheet1", [], []

    def flush():
        body = "\n".join(lines).strip("\n")
        if body.strip() or charts:
            sep = "\t" if "\t" in body and "," not in body else \
                ";" if body.count(";") > 2 * body.count(",") else ","
            out.append((name, list(csv.reader(io.StringIO(body), delimiter=sep, skipinitialspace=True)), charts[:]))
        lines.clear()
        charts.clear()
    for line in text.replace("\r\n", "\n").split("\n"):
        m = re.match(r"\s*chart:\s*(\w+)\s*\|\s*([^|]*?)\s*\|\s*\$?([A-Z]+)\$?(\d+):\$?([A-Z]+)\$?(\d+)\s*$", line, re.I)
        if h := re.match(r"##?\s+(.+)", line):
            flush()
            name = h.group(1).strip()
        elif m:
            charts.append((m.group(1).lower(), m.group(2), m.group(3).upper(), int(m.group(4)),
                           m.group(5).upper(), int(m.group(6))))
        elif not re.match(r"\s*```", line):
            lines.append(line)
    flush()
    seen, named = set(), []
    for n, rows, ch in out:
        base = n = re.sub(r"[\\/*?:\[\]]", " ", n).strip("' ")[:31] or "Sheet"
        i = 2
        while n.lower() in seen:
            n, i = f"{base[:28]} {i}", i + 1
        seen.add(n.lower())
        named.append((n, rows, ch))
    return named


def _cell(ref, v, head):
    """One cell. Styles: 1 heading, 2 percent, 3 date, 4 with thousands."""
    v = v.strip()
    if not v:
        return ""
    if v.startswith("=") and len(v) > 1:
        f = FUNCTIONS.sub(lambda m: "_xlfn." + m.group().upper(), v[1:])
        return f'<c r="{ref}"><f>{_x(f)}</f></c>'
    if not head:
        if re.fullmatch(r"-?(0|[1-9]\d{0,14})(\.\d+)?", v):
            return f'<c r="{ref}"><v>{v}</v></c>'
        if re.fullmatch(r"-?\d{1,3}(,\d{3})+(\.\d+)?", v):
            return f'<c r="{ref}" s="4"><v>{v.replace(",", "")}</v></c>'
        if re.fullmatch(r"-?\d+(\.\d+)?\s?%", v):
            return f'<c r="{ref}" s="2"><v>{float(v[:-1]) / 100:.10g}</v></c>'
        if re.fullmatch(r"\d{4}-\d\d-\d\d", v):
            try:
                days = (datetime.date.fromisoformat(v) - datetime.date(1899, 12, 30)).days
                return f'<c r="{ref}" s="3"><v>{days}</v></c>'
            except ValueError:
                pass
    return (f'<c r="{ref}" t="inlineStr"{" s=\"1\"" if head else ""}><is><t xml:space="preserve">{_x(v)}</t>'
            "</is></c>")


def _chart(sheet, rows, spec):
    kind, title, c1, r1, c2, r2 = spec
    names = [column(i) for i in range(200)]
    a, b = names.index(c1), names.index(c2)
    q = "'" + sheet.replace("'", "''") + "'"

    def ref(c, r, to):
        return _x(f"{q}!${names[c]}${r}:${names[c]}${to}")
    series = ""
    for n, c in enumerate(range(a + 1, b + 1)):
        fill = f'<a:solidFill><a:srgbClr val="{COLORS[n % len(COLORS)]}"/></a:solidFill>'
        look = f"<c:spPr>{fill}</c:spPr>" if kind == "bar" else \
            f'<c:spPr><a:ln w="28000">{fill}</a:ln></c:spPr><c:marker><c:symbol val="none"/></c:marker>' \
            if kind == "line" else "".join(
                f'<c:dPt><c:idx val="{i}"/><c:spPr><a:solidFill><a:srgbClr val="{COLORS[i % len(COLORS)]}"/>'
                "</a:solidFill></c:spPr></c:dPt>" for i in range(r2 - r1))
        series += (f'<c:ser><c:idx val="{n}"/><c:order val="{n}"/><c:tx><c:strRef><c:f>'
                   f'{_x(f"{q}!${names[c]}${r1}")}</c:f></c:strRef></c:tx>{look}<c:cat><c:strRef><c:f>'
                   f'{ref(a, r1 + 1, r2)}</c:f></c:strRef></c:cat><c:val><c:numRef><c:f>{ref(c, r1 + 1, r2)}'
                   "</c:f></c:numRef></c:val></c:ser>")
    if kind == "pie":
        plot = f'<c:pieChart><c:varyColors val="1"/>{series}</c:pieChart>'
    else:
        ax = '<c:axId val="1"/><c:axId val="2"/>'
        plot = (f'<c:barChart><c:barDir val="col"/><c:grouping val="clustered"/>{series}{ax}</c:barChart>'
                if kind == "bar" else f'<c:lineChart><c:grouping val="standard"/>{series}{ax}</c:lineChart>')
        plot += "".join(f'<c:{t}><c:axId val="{i}"/><c:scaling><c:orientation val="minMax"/></c:scaling>'
                        f'<c:delete val="0"/><c:axPos val="{p}"/><c:crossAx val="{o}"/></c:{t}>'
                        for t, i, p, o in (("catAx", 1, "b", 2), ("valAx", 2, "l", 1)))
    return (HEAD + '<c:chartSpace xmlns:c="http://schemas.openxmlformats.org/drawingml/2006/chart" '
            'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"><c:chart><c:title><c:tx><c:rich>'
            f'<a:bodyPr/><a:p><a:r><a:rPr sz="1300" b="1"/><a:t>{_x(title)}</a:t></a:r></a:p></c:rich></c:tx>'
            '<c:overlay val="0"/></c:title><c:autoTitleDeleted val="0"/><c:plotArea><c:layout/>'
            f'{plot}</c:plotArea><c:legend><c:legendPos val="b"/></c:legend><c:plotVisOnly val="1"/></c:chart>'
            "</c:chartSpace>")


def xlsx(path, text):
    book = sheets(text)
    if not book:
        raise ValueError("there's nothing in this table")
    parts, types, charts = {}, {}, 0
    for n, (name, rows, wanted) in enumerate(book, 1):
        wide = max((len(r) for r in rows), default=1) or 1
        cols = "".join(f'<col min="{i + 1}" max="{i + 1}" customWidth="1" width="'
                       f'{min(60, max([9] + [len(r[i]) + 3 for r in rows if i < len(r) and r[i][:1] != "="]))}"/>'
                       for i in range(wide))
        data = "".join(f'<row r="{y}">' + "".join(_cell(f"{column(x)}{y}", v, y == 1)
                                                  for x, v in enumerate(r)) + "</row>"
                       for y, r in enumerate(rows, 1))
        good = [c for c in wanted if c[0] in CHARTS and len(c[2]) < 3 and len(c[4]) < 3 and
                (len(c[2]), c[2]) < (len(c[4]), c[4]) and c[3] < c[5]]
        if len(good) < len(wanted):
            raise ValueError("a chart line has to look like \"chart: bar | Title | A1:B6\", with bar, line or "
                             "pie, the names in the first column and headings in the first row")
        draw = ""
        for i, spec in enumerate(good):
            charts += 1
            parts[f"xl/charts/chart{charts}.xml"] = _chart(name, rows, spec)
            types[f"xl/charts/chart{charts}.xml"] = "drawingml.chart"
            top = 1 + 17 * i
            draw += (f'<xdr:twoCellAnchor><xdr:from><xdr:col>{wide + 1}</xdr:col><xdr:colOff>0</xdr:colOff>'
                     f'<xdr:row>{top}</xdr:row><xdr:rowOff>0</xdr:rowOff></xdr:from><xdr:to><xdr:col>{wide + 9}'
                     f'</xdr:col><xdr:colOff>0</xdr:colOff><xdr:row>{top + 16}</xdr:row><xdr:rowOff>0</xdr:rowOff>'
                     f'</xdr:to><xdr:graphicFrame macro=""><xdr:nvGraphicFramePr><xdr:cNvPr id="{i + 2}" '
                     f'name="Chart {i + 1}"/><xdr:cNvGraphicFramePr/></xdr:nvGraphicFramePr><xdr:xfrm><a:off x="0" '
                     'y="0"/><a:ext cx="0" cy="0"/></xdr:xfrm><a:graphic><a:graphicData uri="http://schemas.'
                     'openxmlformats.org/drawingml/2006/chart"><c:chart xmlns:c="http://schemas.openxmlformats.org/'
                     f'drawingml/2006/chart" r:id="rId{i + 1}"/></a:graphicData></a:graphic></xdr:graphicFrame>'
                     "<xdr:clientData/></xdr:twoCellAnchor>")
        if good:
            parts[f"xl/drawings/drawing{n}.xml"] = (
                HEAD + '<xdr:wsDr xmlns:xdr="http://schemas.openxmlformats.org/drawingml/2006/spreadsheetDrawing" '
                f'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" xmlns:r="{OFFICE}">{draw}</xdr:wsDr>')
            types[f"xl/drawings/drawing{n}.xml"] = "drawing"
            parts[f"xl/drawings/_rels/drawing{n}.xml.rels"] = _rels(
                [(f"rId{i + 1}", "chart", f"../charts/chart{charts - len(good) + i + 1}.xml", False)
                 for i in range(len(good))])
            parts[f"xl/worksheets/_rels/sheet{n}.xml.rels"] = _rels(
                [("rId1", "drawing", f"../drawings/drawing{n}.xml", False)])
        parts[f"xl/worksheets/sheet{n}.xml"] = (
            HEAD + f'<worksheet xmlns="{S}" xmlns:r="{OFFICE}"><sheetPr><pageSetUpPr fitToPage="1"/></sheetPr><sheetViews><sheetView workbookViewId="0"'
            f'{" tabSelected=\"1\"" if n == 1 else ""}>'
            '<pane ySplit="1" topLeftCell="A2" activePane="bottomLeft" state="frozen"/></sheetView></sheetViews>'
            f'<cols>{cols}</cols><sheetData>{data}</sheetData>'
            + ('<drawing r:id="rId1"/>' if good else "") + "</worksheet>")
        types[f"xl/worksheets/sheet{n}.xml"] = "spreadsheetml.worksheet"
    parts["xl/workbook.xml"] = (
        HEAD + f'<workbook xmlns="{S}" xmlns:r="{OFFICE}"><sheets>' + "".join(
            f'<sheet name={quoteattr(n)} sheetId="{i}" r:id="rId{i}"/>' for i, (n, _, _) in enumerate(book, 1))
        + '</sheets><calcPr calcId="191029" fullCalcOnLoad="1"/></workbook>')
    types["xl/workbook.xml"] = "spreadsheetml.sheet.main"
    parts["xl/_rels/workbook.xml.rels"] = _rels(
        [(f"rId{i}", "worksheet", f"worksheets/sheet{i}.xml", False) for i in range(1, len(book) + 1)]
        + [("rIdS", "styles", "styles.xml", False)])
    parts["xl/styles.xml"] = (
        HEAD + f'<styleSheet xmlns="{S}"><fonts count="2"><font><sz val="11"/><name val="Calibri"/></font><font>'
        '<b/><sz val="11"/><name val="Calibri"/></font></fonts><fills count="3"><fill><patternFill patternType='
        '"none"/></fill><fill><patternFill patternType="gray125"/></fill><fill><patternFill patternType="solid">'
        '<fgColor rgb="FFE3ECDE"/></patternFill></fill></fills><borders count="1"><border/></borders>'
        '<cellStyleXfs count="1"><xf/></cellStyleXfs><cellXfs count="5"><xf/><xf fontId="1" fillId="2" '
        'applyFont="1" applyFill="1"/>' + "".join(f'<xf numFmtId="{n}" applyNumberFormat="1"/>' for n in (
            10, 14, 4)) + "</cellXfs></styleSheet>")
    types["xl/styles.xml"] = "spreadsheetml.styles"
    _zip(path, "xl/workbook.xml", parts, types)


# --- PowerPoint --------------------------------------------------------------------------------------------

P = (f'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" xmlns:r="{OFFICE}" '
     'xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"')
WIDE, HIGH = 12192000, 6858000
ROOM = 11                     # lines that fit on a slide


def slides(md):
    """[(title, [blocks])]; what doesn't fit goes on in a second slide."""
    out, cur = [], None
    for kind, v in blocks(md):
        if kind == "rule":
            cur = None
        elif kind == "h" and (v[0] <= 2 or cur is None):
            if cur is None or cur[0] or cur[1]:
                cur = [v[1], []]
                out.append(cur)
            else:
                cur[0] = v[1]
        else:
            if cur is None:
                cur = ["", []]
                out.append(cur)
            cur[1].append((kind, v))
    fits = []
    for title, body in out:
        part, used = [], 0
        for kind, v in body:
            need = len(v) if kind == "table" else v.count("\n") + 1 if kind == "code" else \
                1 + len(plain(v if isinstance(v, str) else v[-1])) // 75
            if part and used + need > ROOM:
                fits.append((title, part))
                part, used = [], 0
            part.append((kind, v))
            used += need
        fits.append((title, part))
    return fits


def _box(n, name, x, y, w, h, paras, anchor="t"):
    return (f'<p:sp><p:nvSpPr><p:cNvPr id="{n}" name="{name}"/><p:cNvSpPr txBox="1"/><p:nvPr/></p:nvSpPr><p:spPr>'
            f'<a:xfrm><a:off x="{x}" y="{y}"/><a:ext cx="{w}" cy="{h}"/></a:xfrm><a:prstGeom prst="rect"><a:avLst/>'
            f'</a:prstGeom></p:spPr><p:txBody><a:bodyPr wrap="square" anchor="{anchor}"><a:normAutofit/></a:bodyPr>'
            f"{paras or '<a:p/>'}</p:txBody></p:sp>")


def _says(text, size, color, bold=False, ppr=""):
    out = ""
    for part, b, i, code, _ in runs(text):
        out += (f'<a:r><a:rPr lang="en-US" sz="{size}"{" b=\"1\"" if b or bold else ""}{" i=\"1\"" if i else ""}>'
                f'<a:solidFill><a:srgbClr val="{color}"/></a:solidFill>'
                + ('<a:latin typeface="Consolas"/>' if code else "") + f"</a:rPr><a:t>{_x(part)}</a:t></a:r>")
    return f"<a:p>{ppr}{out}</a:p>"


def _slide(title, body, first):
    left, wide = 760000, WIDE - 1520000
    shapes = ('<p:sp><p:nvSpPr><p:cNvPr id="2" name="Line"/><p:cNvSpPr/><p:nvPr/></p:nvSpPr><p:spPr><a:xfrm>'
              f'<a:off x="0" y="0"/><a:ext cx="{WIDE if not first else 260000}" cy="{110000 if not first else HIGH}"/>'
              '</a:xfrm><a:prstGeom prst="rect"><a:avLst/></a:prstGeom><a:solidFill><a:srgbClr val='
              f'"{ACCENT}"/></a:solidFill><a:ln><a:noFill/></a:ln></p:spPr></p:sp>')
    if first:
        shapes += _box(3, "Title", left, 1900000, wide, 1500000, _says(title, 4800, "1D2A21", True), "b")
    elif title:
        shapes += _box(3, "Title", left, 420000, wide, 900000, _says(title, 3200, "1D2A21", True), "ctr")
    paras, tables = "", ""
    size = 2400 if first else 2000 if sum(k != "table" for k, _ in body) <= 6 else 1700
    texts = [b for b in body if b[0] != "table"]
    for kind, v in texts:
        if kind == "li":
            depth, n, t = v
            sign = f'<a:buAutoNum type="arabicPeriod" startAt="{max(1, n)}"/>' if n is not None else \
                f'<a:buFont typeface="Arial"/><a:buChar char="•"/>'
            paras += _says(t, size, "1D2A21", ppr=f'<a:pPr marL="{342900 * (depth + 1)}" indent="-342900"><a:spcAft>'
                           f'<a:spcPts val="700"/></a:spcAft>{sign}</a:pPr>')
        elif kind == "code":
            for line in v.split("\n"):
                paras += _says(f"`{line}`" if line.strip() else "", 1400, "1D2A21")
        else:
            t = v[1] if kind == "h" else v
            paras += _says(t, size + (200 if kind == "h" else 0), "5F6D62" if first or kind == "quote" else "1D2A21",
                           kind == "h", '<a:pPr><a:spcAft><a:spcPts val="900"/></a:spcAft></a:pPr>')
    top = 3500000 if first else 1450000
    rows = [b[1] for b in body if b[0] == "table"]
    high = (HIGH - top - 500000) if not rows else min(420000 * len(texts) + 100000, 2200000)
    if paras:
        shapes += _box(4, "Text", left, top, wide, high, paras)
        top += high + 100000
    for i, t in enumerate(rows):
        n = max(len(r) for r in t)
        line = "".join(f'<a:ln{s} w="9525"><a:solidFill><a:srgbClr val="BFC8BF"/></a:solidFill></a:ln{s}>' for s in "LRTB")
        cells = "".join(f'<a:tr h="400000">' + "".join(
            f'<a:tc><a:txBody><a:bodyPr/>{_says(c, 1500, "1D2A21", not y)}</a:txBody><a:tcPr>{line}<a:solidFill>'
            f'<a:srgbClr val="{"FFFFFF" if y else "E3ECDE"}"/></a:solidFill></a:tcPr></a:tc>' for c in r + [""] * (
                n - len(r))) + "</a:tr>" for y, r in enumerate(t))
        tables += (f'<p:graphicFrame><p:nvGraphicFramePr><p:cNvPr id="{10 + i}" name="Table {i + 1}"/>'
                   f'<p:cNvGraphicFramePr/><p:nvPr/></p:nvGraphicFramePr><p:xfrm><a:off x="{left}" y="{top}"/><a:ext '
                   f'cx="{wide}" cy="{400000 * len(t)}"/></p:xfrm><a:graphic><a:graphicData uri="http://schemas.'
                   'openxmlformats.org/drawingml/2006/table"><a:tbl><a:tblPr firstRow="1"/><a:tblGrid>'
                   + f'<a:gridCol w="{wide // n}"/>' * n + f"</a:tblGrid>{cells}</a:tbl></a:graphicData></a:graphic>"
                   "</p:graphicFrame>")
        top += 400000 * len(t) + 200000
    return HEAD + f"<p:sld {P}><p:cSld>{_tree(shapes + tables)}</p:cSld></p:sld>"


def _tree(shapes=""):
    return ('<p:spTree><p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr><p:grpSpPr/>'
            f"{shapes}</p:spTree>")


def pptx(path, md):
    deck = slides(md)
    if not deck:
        raise ValueError("there are no slides in this")
    parts, types = {}, {}
    for i, (title, body) in enumerate(deck, 1):
        # a title slide: the first one, when there's little on it
        first = i == 1 and len(deck) > 1 and bool(title) and all(k == "p" for k, _ in body) and len(body) <= 2
        parts[f"ppt/slides/slide{i}.xml"] = _slide(title, body, first)
        types[f"ppt/slides/slide{i}.xml"] = "presentationml.slide"
        parts[f"ppt/slides/_rels/slide{i}.xml.rels"] = _rels(
            [("rId1", "slideLayout", "../slideLayouts/slideLayout1.xml", False)])
    parts["ppt/presentation.xml"] = (
        HEAD + f'<p:presentation {P}><p:sldMasterIdLst><p:sldMasterId id="2147483648" r:id="rIdM"/></p:sldMasterIdLst>'
        "<p:sldIdLst>" + "".join(f'<p:sldId id="{255 + i}" r:id="rId{i}"/>' for i in range(1, len(deck) + 1))
        + f'</p:sldIdLst><p:sldSz cx="{WIDE}" cy="{HIGH}"/><p:notesSz cx="{HIGH}" cy="9144000"/></p:presentation>')
    parts["ppt/_rels/presentation.xml.rels"] = _rels(
        [(f"rId{i}", "slide", f"slides/slide{i}.xml", False) for i in range(1, len(deck) + 1)]
        + [("rIdM", "slideMaster", "slideMasters/slideMaster1.xml", False), ("rIdT", "theme", "theme/theme1.xml", False)])
    names = "bg1 tx1 bg2 tx2 accent1 accent2 accent3 accent4 accent5 accent6 hlink folHlink".split()
    themes = "lt1 dk1 lt2 dk2 accent1 accent2 accent3 accent4 accent5 accent6 hlink folHlink".split()
    parts["ppt/slideMasters/slideMaster1.xml"] = (
        HEAD + f'<p:sldMaster {P}><p:cSld><p:bg><p:bgPr><a:solidFill><a:srgbClr val="FFFFFF"/></a:solidFill>'
        f'<a:effectLst/></p:bgPr></p:bg>{_tree()}</p:cSld><p:clrMap ' + " ".join(
            f'{a}="{b}"' for a, b in zip(names, themes)) + '/><p:sldLayoutIdLst><p:sldLayoutId id="2147483649" '
        'r:id="rId1"/></p:sldLayoutIdLst></p:sldMaster>')
    parts["ppt/slideMasters/_rels/slideMaster1.xml.rels"] = _rels(
        [("rId1", "slideLayout", "../slideLayouts/slideLayout1.xml", False), ("rId2", "theme", "../theme/theme1.xml", False)])
    parts["ppt/slideLayouts/slideLayout1.xml"] = (
        HEAD + f'<p:sldLayout {P} type="blank"><p:cSld name="Blank">{_tree()}</p:cSld><p:clrMapOvr><a:masterClrMapping/>'
        "</p:clrMapOvr></p:sldLayout>")
    parts["ppt/slideLayouts/_rels/slideLayout1.xml.rels"] = _rels(
        [("rId1", "slideMaster", "../slideMasters/slideMaster1.xml", False)])
    colors = dict(zip(themes, ("FFFFFF", "1D2A21", "F8FAF5", "5F6D62", ACCENT, "4FB077", "C98B2B", "3B6EA8", "A4342B",
                               "7A5BA6", ACCENT, "5F6D62")))
    order = "dk1 lt1 dk2 lt2 accent1 accent2 accent3 accent4 accent5 accent6 hlink folHlink".split()
    fill = '<a:solidFill><a:schemeClr val="phClr"/></a:solidFill>'
    font = '<a:latin typeface="Calibri"/><a:ea typeface=""/><a:cs typeface=""/>'
    parts["ppt/theme/theme1.xml"] = (
        HEAD + '<a:theme xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" name="MCOS AI"><a:themeElements>'
        '<a:clrScheme name="MCOS AI">' + "".join(f'<a:{k}><a:srgbClr val="{colors[k]}"/></a:{k}>' for k in order)
        + f'</a:clrScheme><a:fontScheme name="MCOS AI"><a:majorFont>{font}</a:majorFont><a:minorFont>{font}</a:minorFont>'
        f'</a:fontScheme><a:fmtScheme name="MCOS AI"><a:fillStyleLst>{fill * 3}</a:fillStyleLst><a:lnStyleLst>'
        + f'<a:ln w="9525">{fill}</a:ln>' * 3 + "</a:lnStyleLst><a:effectStyleLst>"
        + "<a:effectStyle><a:effectLst/></a:effectStyle>" * 3
        + f"</a:effectStyleLst><a:bgFillStyleLst>{fill * 3}</a:bgFillStyleLst></a:fmtScheme></a:themeElements></a:theme>")
    types.update({"ppt/presentation.xml": "presentationml.presentation.main",
                  "ppt/slideMasters/slideMaster1.xml": "presentationml.slideMaster",
                  "ppt/slideLayouts/slideLayout1.xml": "presentationml.slideLayout", "ppt/theme/theme1.xml": "theme"})
    _zip(path, "ppt/presentation.xml", parts, types)


# --- PDF -----------------------------------------------------------------------------------------------------

def _next(it):
    it += 1
    return it


def pdf(path, md):
    from PyQt6.QtCore import QMarginsF, QSizeF, Qt, QUrl
    from PyQt6.QtGui import QFont, QGuiApplication, QImage, QPageSize, QPdfWriter, QPixmap, QTextCursor, QTextDocument
    if QGuiApplication.instance() is None:
        raise ValueError("a PDF can only be made while the window is open; make a .docx instead")
    out = QPdfWriter(path)
    out.setPageSize(QPageSize(QPageSize.PageSizeId.A4))
    out.setPageMargins(QMarginsF(18, 18, 18, 18))
    out.setResolution(96)
    doc = QTextDocument()
    doc.setDefaultFont(QFont("Noto Sans", 10))
    doc.setMarkdown(md, QTextDocument.MarkdownFeature(
        QTextDocument.MarkdownFeature.MarkdownDialectGitHub.value | QTextDocument.MarkdownFeature.MarkdownNoHTML.value))
    size = out.pageLayout().paintRectPixels(96).size()
    most, b, big = QSizeF(size) * 0.9, doc.begin(), []
    while b.isValid():                # pictures that are bigger than the page
        it = b.begin()
        while not it.atEnd():
            part, it = it.fragment(), _next(it)
            f = part.charFormat()
            if f.isImageFormat():
                f = f.toImageFormat()
                img = doc.resource(QTextDocument.ResourceType.ImageResource.value, QUrl(f.name()))
                if isinstance(img, (QImage, QPixmap)) and (img.width() > most.width() or img.height() > most.height()):
                    want = QSizeF(img.size()).scaled(most, Qt.AspectRatioMode.KeepAspectRatio)
                    f.setWidth(want.width())
                    f.setHeight(want.height())
                    big.append((part.position(), part.length(), f))
        b = b.next()
    for at, n, f in big:
        cur = QTextCursor(doc)
        cur.setPosition(at)
        cur.setPosition(at + n, QTextCursor.MoveMode.KeepAnchor)
        cur.setCharFormat(f)
    doc.setPageSize(QSizeF(size))
    doc.print(out)


def make(path, content):
    """Writes the file its name asks for, in one go."""
    kind = os.path.splitext(path)[1].lower()
    if kind not in KINDS:
        raise ValueError(f"the file's name has to end with {', '.join(KINDS)}")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = f"{path}.mcos-tmp"
    try:
        {".docx": docx, ".xlsx": xlsx, ".pptx": pptx, ".pdf": pdf}[kind](tmp, content)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


# --- reading them ----------------------------------------------------------------------------------------------

READS = (".docx", ".docm", ".xlsx", ".xlsm", ".pptx", ".pptm", ".odt", ".ods", ".odp")
MOST = 60_000_000             # a zip can say it's small and unpack to anything


def read(path):
    """An office file as text; ValueError with a plain reason."""
    try:
        with zipfile.ZipFile(path) as z:
            if sum(i.file_size for i in z.infolist() if i.filename.endswith((".xml", ".rels"))) > MOST:
                raise ValueError("this file is too big")
            names = set(z.namelist())
            get = lambda n: ET.fromstring(z.read(n))  # noqa: E731
            if "word/document.xml" in names:
                return _read_docx(get("word/document.xml"))
            if "xl/workbook.xml" in names:
                return _read_xlsx(get, names)
            if "ppt/presentation.xml" in names:
                return _read_pptx(get, names)
            if "content.xml" in names:
                return _read_odf(get("content.xml"))
    except (zipfile.BadZipFile, ET.ParseError, KeyError, RuntimeError) as e:
        raise ValueError("this file is damaged or locked with a password") from e
    raise ValueError("this isn't a Word, Excel or PowerPoint file")


def _tag(e):
    return e.tag.rpartition("}")[2]


def _attr(e, name):
    return next((v for k, v in e.attrib.items() if k.rpartition("}")[2] == name), None)


def _words(e):
    return "".join(x.text or "" if _tag(x) == "t" else "\t" if _tag(x) == "tab" else "\n" if _tag(x) == "br" else ""
                   for x in e.iter())


def _read_docx(root):
    out = []

    def walk(e):
        for x in e:
            t = _tag(x)
            if t == "p":
                style = next((_attr(s, "val") or "" for s in x.iter() if _tag(s) == "pStyle"), "")
                text = _words(x)
                if m := re.match(r"Heading(\d)", style):
                    text = "#" * int(m.group(1)) + " " + text
                elif any(_tag(s) == "numPr" for s in x.iter()):
                    text = "- " + text
                out.append(text)
            elif t == "tbl":
                out.append("\n".join(" | ".join(" ".join(_words(p) for p in c.iter() if _tag(p) == "p") for c in r
                                                if _tag(c) == "tc") for r in x if _tag(r) == "tr"))
            else:
                walk(x)
    walk(root)
    return re.sub(r"\n{3,}", "\n\n", "\n".join(out)).strip()


def _read_xlsx(get, names):
    shared = [_words(s) for s in get("xl/sharedStrings.xml")] if "xl/sharedStrings.xml" in names else []
    rels = {_attr(r, "Id"): _attr(r, "Target") for r in get("xl/_rels/workbook.xml.rels")}
    out = []
    for s in (x for x in get("xl/workbook.xml").iter() if _tag(x) == "sheet"):
        target = rels.get(s.attrib.get(f"{{{OFFICE}}}id"), "").lstrip("/")
        target = target if target.startswith("xl/") else "xl/" + target
        if target not in names:
            continue
        out.append(f"## {_attr(s, 'name')}")
        for row in (x for x in get(target).iter() if _tag(x) == "row"):
            cells = {}
            for c in row:
                m = re.match(r"([A-Z]+)", _attr(c, "r") or "")
                at = 0
                for ch in m.group(1) if m else "":
                    at = at * 26 + ord(ch) - 64
                v = next((x.text or "" for x in c if _tag(x) == "v"), None)
                f = next((x.text or "" for x in c if _tag(x) == "f"), None)
                if _attr(c, "t") == "s" and v is not None:
                    v = shared[int(v)]
                elif _attr(c, "t") == "inlineStr":
                    v = _words(c)
                cells[at or len(cells) + 1] = (f"{v} (={f})" if v else "=" + f) if f else v or ""
            line = io.StringIO()
            csv.writer(line, lineterminator="").writerow([cells.get(i, "") for i in range(1, max(cells, default=0) + 1)])
            out.append(line.getvalue())
        out.append("")
    return "\n".join(out).strip()


def _read_pptx(get, names):
    out = []
    order = sorted((int(m.group(1)), n) for n in names if (m := re.fullmatch(r"ppt/slides/slide(\d+)\.xml", n)))
    for i, (_, n) in enumerate(order, 1):
        out.append(f"--- Slide {i} ---")
        out += [t for p in get(n).iter() if _tag(p) == "p" and (t := _words(p)).strip()]
    return "\n".join(out)


def _read_odf(root):
    out = []

    def text(e):
        return (e.text or "") + "".join((" " if _tag(x) in ("s", "tab") else "") + text(x) + (x.tail or "") for x in e)

    def walk(e):
        for x in e:
            t = _tag(x)
            if t == "h":
                out.append("#" * int(_attr(x, "outline-level") or 1) + " " + text(x))
            elif t == "p":
                out.append(text(x))
            elif t == "table-row":
                row = []
                for c in x:
                    row += [" ".join(text(p) for p in c.iter() if _tag(p) == "p")] * min(
                        50, int(_attr(c, "number-columns-repeated") or 1))
                while row and not row[-1]:
                    row.pop()
                if row:
                    out.append(" | ".join(row))
            else:
                if t == "table":
                    out.append(f"## {_attr(x, 'name')}")
                walk(x)
    walk(root)
    return "\n".join(out).strip()
