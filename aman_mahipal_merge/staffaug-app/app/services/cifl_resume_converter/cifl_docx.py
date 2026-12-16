"""Build an editable CIFL-style consultant profile as a Word DOCX package."""

import io
import calendar
import re
import zipfile
from pathlib import Path

INK = "2B2F36"
NAVY = "0B1F3A"
GOLD = "C99700"
GOLD_BRIGHT = "FFCD32"
BLUE_RULE = "2F6B9A"
MUTED = "5F6773"
RULE = "DCD0B6"
CREAM = "FAF6EC"

CONTENT_W = 9904
PAGE_W = 11906
HEADER_DISTANCE = 248
# Continuation lines from icon-led text should align with the words, not the icon.
ICON_TEXT_INDENT = 360
# The banners are Word headers with an 880-twip row. Keep the body below the
# header band so body text cannot paint over the blue bar.
MARGIN_TOP = HEADER_DISTANCE + 880 + 100
MARGIN_LEFT = 1000
MARGIN_RIGHT = 982


def esc(value):
    return ("" if value is None else str(value)).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


MISSING_TEXT = {"", "-", "--", "n/a", "na", "none", "null", "unknown", "not specified", "not provided", "not stated", "not available"}


def text_value(value):
    text = "" if value is None else str(value).strip()
    return "" if text.casefold() in MISSING_TEXT else text


def has_content(value):
    if isinstance(value, dict):
        return any(has_content(item) for item in value.values())
    if isinstance(value, (list, tuple)):
        return any(has_content(item) for item in value)
    return bool(text_value(value))


def content_items(values):
    if not isinstance(values, (list, tuple)):
        return []
    return [text_value(item) for item in values if has_content(item)]


def format_project_period(value):
    """Display available project start/end dates as month and year."""
    raw = text_value(value)
    if not raw:
        return ""

    parts = re.split(r"\s+(?:-|–|—|to)\s+|(?<=\d)[–—](?=[A-Za-z0-9])", raw, maxsplit=1, flags=re.IGNORECASE)
    month_names = {
        "jan": "Jan", "january": "Jan", "feb": "Feb", "february": "Feb",
        "mar": "Mar", "march": "Mar", "apr": "Apr", "april": "Apr",
        "may": "May", "jun": "Jun", "june": "Jun", "jul": "Jul", "july": "Jul",
        "aug": "Aug", "august": "Aug", "sep": "Sep", "sept": "Sep", "september": "Sep",
        "oct": "Oct", "october": "Oct", "nov": "Nov", "november": "Nov",
        "dec": "Dec", "december": "Dec",
    }

    def month_year(endpoint):
        endpoint = endpoint.strip()
        if re.fullmatch(r"(?i)(present|current|ongoing)", endpoint):
            return "Present"
        match = re.fullmatch(r"(\d{4})[-/](\d{1,2})(?:[-/]\d{1,2})?", endpoint)
        if match and 1 <= int(match.group(2)) <= 12:
            return f"{calendar.month_abbr[int(match.group(2))]} {match.group(1)}"
        match = re.fullmatch(r"(\d{1,2})[-/](\d{4})", endpoint)
        if match and 1 <= int(match.group(1)) <= 12:
            return f"{calendar.month_abbr[int(match.group(1))]} {match.group(2)}"
        match = re.fullmatch(r"([A-Za-z]+)[,\s]+(\d{4})", endpoint)
        if match and match.group(1).casefold() in month_names:
            return f"{month_names[match.group(1).casefold()]} {match.group(2)}"
        return endpoint

    formatted = [month_year(part) for part in parts if part.strip()]
    return " - ".join(formatted)


def run_props(bold=False, italic=False, color=INK, size=19, font="Carlito", spacing=0, caps=False):
    return (
        '<w:rPr><w:rFonts w:ascii="%s" w:hAnsi="%s" w:cs="%s"/>' % (font, font, font)
        + ("<w:b/>" if bold else "")
        + ("<w:i/>" if italic else "")
        + ("<w:caps/>" if caps else "")
        + '<w:color w:val="%s"/>' % color
        + ('<w:spacing w:val="%s"/>' % spacing if spacing else "")
        + '<w:sz w:val="%s"/><w:szCs w:val="%s"/></w:rPr>' % (size, size)
    )


def tab_run(**options):
    return "<w:r>%s<w:tab/></w:r>" % run_props(**options)


def run(text, **options):
    if text is None or text == "":
        return ""
    return '<w:r>%s<w:t xml:space="preserve">%s</w:t></w:r>' % (run_props(**options), esc(text))


def field_run(instruction, placeholder, **options):
    props = run_props(**options)
    return (
        '<w:r>%s<w:fldChar w:fldCharType="begin"/></w:r>' % props
        + '<w:r>%s<w:instrText xml:space="preserve"> %s </w:instrText></w:r>' % (props, instruction)
        + '<w:r>%s<w:fldChar w:fldCharType="separate"/></w:r>' % props
        + "<w:r>%s<w:t>%s</w:t></w:r>" % (props, esc(placeholder))
        + '<w:r>%s<w:fldChar w:fldCharType="end"/></w:r>' % props
    )


def para(content, align="left", before=0, after=0, line=252, line_rule="auto", left=0, right=0,
         hanging=0, first_line=0, keep_next=False, border=None, fill=None, tabs="", no_wrap=False,
         top_border=None, border_space=6):
    paragraph_borders = (
        "<w:pBdr>"
        + ('<w:top w:val="single" w:sz="8" w:space="6" w:color="%s"/>' % top_border if top_border else "")
        + ('<w:bottom w:val="single" w:sz="6" w:space="%s" w:color="%s"/>' % (border_space, border) if border else "")
        + "</w:pBdr>"
        if top_border or border
        else ""
    )
    p_pr = (
        "<w:pPr>"
        + ("<w:keepNext/>" if keep_next else "")
        + paragraph_borders
        + ('<w:shd w:val="clear" w:color="auto" w:fill="%s"/>' % fill if fill else "")
        + tabs
        + '<w:spacing w:before="%s" w:after="%s" w:line="%s" w:lineRule="%s"/>' % (before, after, line, line_rule)
        + (
            '<w:ind w:left="%s" w:right="%s"%s%s/>' % (
                left,
                right,
                ' w:hanging="%s"' % hanging if hanging else "",
                ' w:firstLine="%s"' % first_line if first_line else "",
            )
            if left or right or hanging or first_line
            else ""
        )
        + ('<w:wordWrap w:val="0"/>' if no_wrap else "")
        + '<w:jc w:val="%s"/></w:pPr>' % align
    )
    return "<w:p>%s%s</w:p>" % (p_pr, content)


def bullet(text, **options):
    # options override the template-matched 9pt default, matching { size: 18, ...opts }
    return para(run("\u2022  " + text, **{**{"size": 18}, **options}), left=170, hanging=170, line=244, after=22)


def spacer(height=120):
    return para("", line=height, line_rule="exact", before=0, after=0)


def border_xml(spec):
    if not spec:
        return ""
    sides = []
    for side, value in spec.items():
        if value:
            sides.append(
                '<w:%s w:val="single" w:sz="%s" w:space="0" w:color="%s"/>'
                % (side, value.get("size", 6), value.get("color", RULE))
            )
        else:
            sides.append('<w:%s w:val="nil"/>' % side)
    return "<w:tcBorders>%s</w:tcBorders>" % "".join(sides)


def cell(content, w=CONTENT_W, span=1, fill=None, borders=None, mar=None, v_align="top", v_merge=None):
    content = content or "<w:p/>"
    # Word requires every table cell to end with a paragraph. This is easy
    # to miss when a cell contains a nested table (for example, project cards).
    # Add the required paragraph automatically so Word opens the DOCX without
    # its "unreadable content" recovery prompt.
    if content.rstrip().endswith("</w:tbl>"):
        content = content.rstrip() + "<w:p/>"
    margins = ""
    if mar:
        margins = (
            '<w:tcMar><w:top w:w="%s" w:type="dxa"/><w:left w:w="%s" w:type="dxa"/>'
            '<w:bottom w:w="%s" w:type="dxa"/><w:right w:w="%s" w:type="dxa"/></w:tcMar>'
            % (mar.get("top", 0), mar.get("left", 0), mar.get("bottom", 0), mar.get("right", 0))
        )
    return (
        "<w:tc><w:tcPr>"
        + '<w:tcW w:w="%s" w:type="dxa"/>' % w
        + ('<w:gridSpan w:val="%s"/>' % span if span > 1 else "")
        + ('<w:vMerge w:val="%s"/>' % v_merge if v_merge == "restart" else "<w:vMerge/>" if v_merge == "continue" else "")
        + border_xml(borders)
        + ('<w:shd w:val="clear" w:color="auto" w:fill="%s"/>' % fill if fill else "")
        + margins
        + '<w:vAlign w:val="%s"/></w:tcPr>' % v_align
        + content
        + "</w:tc>"
    )


def table(cols, rows, allow_row_split=False, row_height=None):
    width = sum(cols)
    grid = "".join('<w:gridCol w:w="%s"/>' % column for column in cols)
    borders = "".join(
        '<w:%s w:val="nil"/>' % side
        for side in ("top", "left", "bottom", "right", "insideH", "insideV")
    )
    row_xml = "<w:tr><w:trPr>%s</w:trPr>%s</w:tr>"
    tr_extra = '<w:trHeight w:val="%s" w:hRule="exact"/>' % row_height if row_height else ""
    body = "".join(
        row_xml % (tr_extra + ("" if allow_row_split else "<w:cantSplit/>"), "".join(row)) for row in rows
    )
    return (
        '<w:tbl><w:tblPr><w:tblW w:w="%s" w:type="dxa"/><w:tblBorders>%s</w:tblBorders>'
        '<w:tblLayout w:type="fixed"/><w:tblCellMar><w:top w:w="0" w:type="dxa"/>'
        '<w:left w:w="0" w:type="dxa"/><w:bottom w:w="0" w:type="dxa"/>'
        '<w:right w:w="0" w:type="dxa"/></w:tblCellMar></w:tblPr>'
        '<w:tblGrid>%s</w:tblGrid>%s</w:tbl>' % (width, borders, grid, body)
    )


# ---- small building blocks ----
def eyebrow(text, color=GOLD):
    return run(text, bold=True, color=color, size=15, spacing=40)


def icon_run(symbol, size=26, color=GOLD, position=None):
    """Render a compact Segoe MDL2 icon without a box or background."""
    if not symbol:
        return ""
    # Keep icons on Word's natural baseline by default. A caller can apply a
    # small, local shift where a particular line needs optical alignment.
    size = max(18, min(size, 24))
    return (
        '<w:r><w:rPr><w:rFonts w:ascii="Segoe MDL2 Assets" w:hAnsi="Segoe MDL2 Assets" '
        'w:cs="Segoe MDL2 Assets"/><w:color w:val="%s"/>%s' % (
            color,
            '<w:position w:val="%s"/>' % position if position is not None else "",
        )
        + '<w:sz w:val="%s"/><w:szCs w:val="%s"/></w:rPr>' % (size, size)
        + '<w:t>%s</w:t></w:r>' % esc(symbol)
    )


def icon_for_label(label):
    """Choose a no-star icon that matches the software or profile label."""
    label = (label or "").casefold()
    if "key responsibilities" in label:
        return "\uE71D"  # All Apps grid
    if any(word in label for word in ("collaboration", "teamwork", "team work", "communication", "people")):
        return "\uE716"  # People and collaboration
    if any(word in label for word in ("problem-solving", "problem solving", "troubleshoot", "solution-oriented")):
        return "\uE713"  # Settings / resolving technical issues
    if any(word in label for word in ("expertise", "kronos", "wfm", "software", "platform")):
        return "\uE7F7"  # Laptop / software expertise
    if "technical roles" in label or re.search(r"\bexperience\b|\byears?\b|\btenure\b", label):
        return "\uE821"  # Work experience, including technical-role tenure
    if any(word in label for word in ("testing", "quality", "defect", "bug")):
        return "\uF13E"  # Software test/check status
    if any(word in label for word in ("integration", "connector", "api", "automation", "implementation", "configuration")):
        return "\uE756"  # Command Prompt
    if any(word in label for word in ("report", "analytics", "data", "database", "calculated", "field")):
        return "\uE71D"  # Software applications and data fields
    if any(word in label for word in (
        "software", "technical", "technology", "developer", "coding", "programming",
        "salesforce", "system", "crm", "tool",
    )):
        return "\uECAA"  # Software application icon
    if any(word in label for word in (
        "workday", "erp", "sap", "platform", "cloud", "application", " app", "transformation",
    )):
        return "\uE7F7"  # Laptop / software platform
    if any(word in label for word in ("overview", "project", "summary", "document")):
        return "\uE89A"  # Project/document overview
    if any(word in label for word in ("award", "recognition", "honor", "honour")):
        return "\uECA7"  # PartyLeader for award and recognition entries
    if any(word in label for word in ("certif", "license", "credential")):
        return "\uF13E"  # Certification checkmark
    if any(word in label for word in ("education", "degree", "academic", "mba")):
        return "\uE7BE"  # Education
    if any(word in label for word in ("location", "geography", "region")):
        return "\uE707"  # Location pin
    if any(word in label for word in ("people", "role", "consultant", "consulting", "client", "communication", "team", "human resources")):
        return "\uE716"  # People and client-facing work
    if any(word in label for word in ("industry", "key outcomes", "other")):
        return "\uECAA"  # App icon
    # Do not substitute stars, charts, or tools when no icon fits the text.
    return ""


def icon_for_stat_label(label):
    """Use the IT-experience briefcase icon for any experience statistic."""
    if re.search(r"\bexperience\b|\byears?\b|\btenure\b", (label or "").casefold()):
        return "\uE821"
    return icon_for_label(label)


def icon_for_strength(text):
    """Assign distinct icons to strengths by their actual subject."""
    label = (text or "").casefold()
    if any(word in label for word in ("troubleshoot", "problem-solving", "problem solving", "issue resolution")):
        return "\uE713"  # Settings / troubleshooting
    if any(word in label for word in ("requirement", "gathering", "analysis", "planning")):
        return "\uE8A5"  # List / requirements
    if any(word in label for word in ("supervisory", "organization", "organisational", "organizational", "collaboration", "team")):
        return "\uE716"  # People / organizational work
    if any(word in label for word in ("configur", "setup", "set up", "functional setup", "implementation")):
        return "\uE756"  # Command Prompt / technical configuration
    if any(word in label for word in ("workday", "hcm", "software", "platform", "solution")):
        return "\uE7F7"  # Laptop / software expertise
    return icon_for_label(label) or "\uE7F7"


def section_heading(number, title, before=90, keep_next=True):
    return para(
        run(number, bold=True, color=GOLD, size=22, spacing=24)
        + run("     " + title, bold=True, color=NAVY, size=21, spacing=46),
        before=before,
        after=0,
        border=GOLD,
        keep_next=keep_next,
        line=256,
        line_rule="exact",
    )


def contact_line(contact):
    parts = [contact.get(key) for key in ("email", "phone", "location", "linkedin")]
    return "   \u00b7   ".join(part for part in parts if part)


def picture_run(rel_id, cx, cy, drawing_id, name, wrap_square=False):
    if wrap_square:
        container = (
            '<wp:anchor distT="0" distB="0" distL="0" distR="0" simplePos="0" '
            'relativeHeight="251658240" behindDoc="0" locked="0" layoutInCell="1" allowOverlap="1">'
            '<wp:simplePos x="0" y="0"/>'
            '<wp:positionH relativeFrom="column"><wp:align>right</wp:align></wp:positionH>'
            '<wp:positionV relativeFrom="paragraph"><wp:posOffset>0</wp:posOffset></wp:positionV>'
        )
        wrap = '<wp:wrapSquare wrapText="bothSides"/>'
        closing = '</wp:anchor>'
    else:
        container = '<wp:inline distT="0" distB="0" distL="0" distR="0">'
        wrap = ""
        closing = '</wp:inline>'
    return (
        '<w:r><w:rPr/><w:drawing>' + container
        + '<wp:extent cx="%s" cy="%s"/>' % (cx, cy)
        + ('<wp:effectExtent l="0" t="0" r="0" b="0"/>' if wrap_square else "")
        + wrap
        + '<wp:docPr id="%s" name="%s"/>' % (drawing_id, esc(name))
        + '<wp:cNvGraphicFramePr><a:graphicFrameLocks xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" noChangeAspect="1"/></wp:cNvGraphicFramePr>'
        + '<a:graphic xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"><a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/picture">'
        + '<pic:pic xmlns:pic="http://schemas.openxmlformats.org/drawingml/2006/picture">'
        + '<pic:nvPicPr><pic:cNvPr id="%s" name="%s"/><pic:cNvPicPr/></pic:nvPicPr>' % (drawing_id, esc(name))
        + '<pic:blipFill><a:blip r:embed="%s"/><a:stretch><a:fillRect/></a:stretch></pic:blipFill>' % rel_id
        + '<pic:spPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="%s" cy="%s"/></a:xfrm>' % (cx, cy)
        + '<a:prstGeom prst="rect"><a:avLst/></a:prstGeom></pic:spPr></pic:pic>'
        + '</a:graphicData></a:graphic>' + closing + '</w:drawing></w:r>'
    )


def logo_run(rel_id="rId4"):
    """Use the logo image and exact inline dimensions from the supplied CIFL template."""
    return picture_run(rel_id, 552450, 438150, 1, "CIFL logo")


def title_rule_run():
    """Use the template's short gold line and round endpoint under the title."""
    return picture_run("rId6", 609600, 67310, 3, "Gold title rule")

# ---- first-page and continuing-page banners ----
def banner_block(profile, first_page=False):
    banner_width = CONTENT_W
    logo_width = 1700
    text_width = banner_width - logo_width
    if first_page:
        tagline = para(
            run("CONSULTING · PEOPLE · POSSIBILITIES", bold=True, color=GOLD_BRIGHT, size=15, spacing=14),
            align="right",
            before=174,
            after=0,
            line=228,
            line_rule="exact",
            left=0,
            right=144,
            no_wrap=True,
        )
        metadata = para(
            run("CONFIDENTIAL CONSULTANT PROFILE", color="FFFFFF", size=15),
            align="right",
            line=228,
            line_rule="exact",
            before=174,
            after=0,
            left=0,
            right=144,
            no_wrap=True,
        )
        right_content = tagline + metadata
    else:
        right_content = para(
            run("CONFIDENTIAL CONSULTANT PROFILE", color="FFFFFF", size=15),
            align="right",
            line=228,
            line_rule="exact",
            before=174,
            after=0,
            left=0,
            right=144,
            no_wrap=True,
        )
    return table(
        [logo_width, text_width],
        [[
            cell(
                para(logo_run("rId1"), before=84, line=240, left=208),
                w=logo_width,
                fill=NAVY,
                mar={"top": 0, "left": 0, "bottom": 0, "right": 0},
                borders={"bottom": {"color": GOLD_BRIGHT, "size": 6}},
            ),
            cell(
                right_content,
                w=text_width,
                fill=NAVY,
                mar={"top": 0, "left": 0, "bottom": 0, "right": 0},
                borders={"bottom": {"color": GOLD_BRIGHT, "size": 6}},
            ),
        ]],
        row_height=880,
    ).replace('<w:tblW w:w="%s" w:type="dxa"/>' % CONTENT_W,
              '<w:tblW w:w="%s" w:type="dxa"/>' % banner_width)


def page_header_xml(profile, first_page=False):
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:hdr xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
        'xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing" '
        'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
        'xmlns:pic="http://schemas.openxmlformats.org/drawingml/2006/picture">'
        + banner_block(profile, first_page=first_page) + '<w:p/></w:hdr>'
    )


def header_block(profile):
    title = text_value(profile.get("role_title"))
    full_name = text_value(profile.get("full_name"))
    qualifier = text_value(profile.get("role_qualifier"))
    name_xml = (
        para(
            run(full_name, bold=True, color="000000", size=25, font="Carlito"),
            line=270,
            after=30,
        )
        if full_name
        else ""
    )
    title_xml = (
        para(run(title, bold=True, color=NAVY, size=42, font="Caladea"), before=80, line=300, after=25)
        if title
        else ""
    )
    qualifier_xml = (
        para(run(qualifier, color=MUTED, size=19, font="Carlito"), line=240, after=25)
        if qualifier
        else ""
    )
    tags = content_items(profile.get("discipline_tags", []))
    rule_xml = para(title_rule_run(), line=110, after=45) if title or qualifier or tags else ""
    tag_rows = [tags[index:index + 4] for index in range(0, len(tags), 4)]
    subtitle_xml = "".join(
        para(
            run("  |  ".join(row), color=INK, size=23),
            line=285,
            line_rule="auto",
            after=35,
        )
        for row in tag_rows
    )

    # Match the reference hierarchy: candidate name above the role title.
    left_content = name_xml + title_xml + qualifier_xml + rule_xml + subtitle_xml
    sidebar = "".join(
        para(
            run(label, bold=True, color=NAVY, size=15, spacing=34),
            line=230,
            before=70 if index else 0,
            after=35,
            keep_next=index < 3,
        )
        for index, label in enumerate(("PEOPLE", "TECHNOLOGY", "BUSINESS", "OUTCOMES"))
    ) + para("", line=90, border=GOLD)
    hero = table(
        [7100, 2804],
        [[
            cell(left_content, w=7100, mar={"top": 0, "right": 160, "bottom": 100}),
            cell(
                sidebar,
                w=2804,
                fill="F1F4F8",
                borders={"left": {"color": GOLD, "size": 8}},
                mar={"top": 220, "left": 240, "bottom": 150, "right": 100},
            ),
        ]],
    )
    # These role-specific facts sit directly below the hero and above
    # certifications, like the supplied reference. Use only extracted facts.
    stats = [
        {"value": text_value(item.get("value")), "label": text_value(item.get("label"))}
        for item in profile.get("headline_stats", []) or []
        if isinstance(item, dict) and has_content(item.get("value")) and has_content(item.get("label"))
    ][:4]
    if not stats:
        return hero

    base, extra = divmod(CONTENT_W, len(stats))
    widths = [base + (1 if index < extra else 0) for index in range(len(stats))]
    stat_cells = [
        cell(
            para(
                icon_run(icon_for_stat_label(stat["label"]), size=28, position=-8)
                + run("  " + stat["value"], bold=True, color=NAVY, size=22),
                before=86,
                line=300,
                line_rule="auto",
                left=ICON_TEXT_INDENT,
                hanging=ICON_TEXT_INDENT,
            )
            + para(
                run(stat["label"], bold=False, color=MUTED, size=15, spacing=10),
                before=24,
                line=208,
                line_rule="exact",
            ),
            w=widths[index],
            mar={"top": 0, "left": 90, "bottom": 0, "right": 90},
            borders={
                "top": {"color": GOLD, "size": 6},
                **({"right": {"color": RULE, "size": 4}} if index < len(stats) - 1 else {}),
            },
        )
        for index, stat in enumerate(stats)
    ]
    # Keep the hero compact; the next paragraph/section supplies the needed gap.
    return hero + spacer(35) + table(widths, [stat_cells])

def strength_line(item, size=17, line=275, before=45, after=55):
    # Every strength gets a relevant icon; use a software icon as a safe
    # fallback for descriptions that do not match a more specific category.
    symbol = icon_for_strength(item)
    return para(
        icon_run(symbol, size=20) + run("  " + item, size=size),
        line=line,
        before=before,
        after=after,
        left=ICON_TEXT_INDENT,
        hanging=ICON_TEXT_INDENT,
    )


def summary_block(profile, section_number):
    summary_items = content_items(profile.get("summary", []))
    key_strengths = content_items(profile.get("key_strengths", []))
    if not summary_items:
        if not key_strengths:
            return ""
        return (
            section_heading(section_number, "KEY STRENGTHS")
            + "".join(strength_line(item, size=18, before=20, after=25) for item in key_strengths[:5])
        )

    summary_text = summary_text_with_limit(profile, summary_items, max_lines=18, max_words=200)
    summary = para(
        run(summary_text, size=19),
        before=154,
        line=230,
        line_rule="exact",
        left=10,
        align="both",
    )
    heading = section_heading(section_number, "PROFESSIONAL SUMMARY")
    strengths = ""
    if key_strengths:
        strengths_heading = para(
            run("KEY STRENGTHS", bold=True, color=NAVY, size=15, spacing=32),
            before=154,
            after=70,
            line=240,
            keep_next=True,
        )
        strength_items = key_strengths[:5]
        strengths = strengths_heading + "".join(strength_line(item) for item in strength_items)

    if not strengths:
        return table(
            [CONTENT_W],
            [
                [cell(heading, w=CONTENT_W, borders={"bottom": {"color": RULE}})],
                [cell(summary, w=CONTENT_W, mar={"top": 0})],
            ],
        )

    # Keep Key Strengths as the right-hand partition of section 01, beside
    # the summary text, matching the supplied CIFL reference.
    return table(
        [6200, 3704],
        [
            [cell(heading, w=CONTENT_W, span=2)],
            [
                cell(summary, w=6200, mar={"top": 0, "right": 300}),
                cell(
                    strengths,
                    w=3704,
                    fill="F1F4F8",
                    mar={"top": 0, "left": 300, "right": 100},
                    borders={"left": {"color": GOLD, "size": 8}},
                ),
            ],
        ],
    )
def competencies_block(profile, section_number):
    groups = []
    for group in profile.get("competencies", []) or []:
        if not isinstance(group, dict):
            continue
        items = content_items(group.get("items", []))
        if items:
            groups.append({"group": text_value(group.get("group")), "items": items})
    if not groups:
        return ""
    # A single long flat list reads better and uses page width in two columns.
    if len(groups) == 1 and len(groups[0]["items"]) >= 6:
        group = groups[0]
        items = group["items"][:6]
        split = (len(items) + 1) // 2
        column_width = CONTENT_W // 2
        rows = [
            [cell(section_heading(section_number, "CORE COMPETENCIES"), w=CONTENT_W, span=2, borders={"bottom": {"color": RULE}})]
        ]
        if group["group"]:
            rows.append([
                cell(
                    para(
                        icon_run(icon_for_label(group["group"]), size=18, position=-1)
                        + run("  " + group["group"].upper(), bold=True, color=NAVY, size=15, spacing=40),
                        line=260,
                        after=35,
                        border=RULE,
                        border_space=2,
                    ),
                    w=CONTENT_W,
                    span=2,
                    mar={"top": 150},
                )
            ])
        rows.append([
            cell("".join(bullet(item, size=18) for item in items[:split]), w=column_width, mar={"right": 160}),
            cell("".join(bullet(item, size=18) for item in items[split:]), w=CONTENT_W - column_width, mar={"left": 160}),
        ])
        return table([column_width, CONTENT_W - column_width], rows, allow_row_split=True)
    col_w = CONTENT_W // len(groups)
    group_cells = [
        cell(
            (
                para(
                    icon_run(icon_for_label(group["group"]), size=18, position=-1)
                    + run("  " + group["group"].upper(), bold=True, color=NAVY, size=13, spacing=12),
                    line=260,
                    after=35,
                    border=RULE,
                    border_space=2,
                )
                if group["group"] else ""
            ) + "".join(bullet(item, size=18) for item in group["items"][:6]),
            w=col_w,
            mar={"top": 150, "left": 0 if index == 0 else 180, "right": 150},
        )
        for index, group in enumerate(groups)
    ]
    return table(
        [col_w] * len(groups),
        [[cell(section_heading(section_number, "CORE COMPETENCIES"), w=CONTENT_W, span=len(groups), borders={"bottom": {"color": RULE}})], group_cells],
        allow_row_split=True,
    )


def expertise_block(profile, section_number):
    expertise = [
        {"label": text_value(item.get("label")), "value": text_value(item.get("value"))}
        for item in (profile.get("expertise") or [])
        if isinstance(item, dict) and has_content(item.get("value"))
    ]
    if not expertise:
        # No distinct expertise means no heading or empty table in the output.
        return ""
    rows = [
        [
            cell(
                para(
                    icon_run(icon_for_label(item["label"]), size=18)
                    + run("  " + item["label"], bold=True, color=NAVY, size=17),
                    line=280,
                    left=ICON_TEXT_INDENT,
                    hanging=ICON_TEXT_INDENT,
                ) if item["label"] else "",
                w=2350,
                mar={"top": 90, "left": 160, "bottom": 35, "right": 220},
                borders={"right": {"color": GOLD, "size": 8}, "bottom": {"color": RULE, "size": 4}},
            ),
            cell(
                para(run(item["value"], size=19), line=280, align="left"),
                w=CONTENT_W - 2350,
                mar={"top": 90, "left": 220, "bottom": 35, "right": 160},
                borders={"bottom": {"color": RULE, "size": 4}},
            ),
        ]
        for index, item in enumerate(expertise)
    ]
    return table(
        [2350, CONTENT_W - 2350],
        [
            [
                cell(
                    section_heading(section_number, "TECHNOLOGY & DOMAIN EXPERTISE", before=90),
                    w=CONTENT_W,
                    span=2,
                    borders={"bottom": {"color": RULE}},
                )
            ]
        ]
        + rows,
        allow_row_split=True,
    )


# ---- page 2 ----
def page_break():
    return '<w:p><w:pPr><w:spacing w:before="0" w:after="0"/></w:pPr><w:r><w:br w:type="page"/></w:r></w:p>'


def page_two_header(profile):
    return para(
        run("CONFIDENTIAL CONSULTANT PROFILE", bold=True, color=NAVY, size=14, spacing=30)
        + run("   |   ", color=RULE, size=14)
        + run(
            profile["full_name"].upper(),
            color=MUTED,
            size=14,
            spacing=20,
        ),
        after=120,
        line=240,
        border=GOLD,
    )


def projects_block(profile, section_number):
    project_fields = ("dates", "start_date", "end_date", "title", "client", "role", "location", "technologies", "description", "highlights", "responsibilities", "key_responsibilities", "duties", "outcomes", "industry")
    projects = [
        item for item in (profile.get("projects") or [])
        if isinstance(item, dict) and any(has_content(item.get(field)) for field in project_fields)
    ]
    if not projects:
        return ""

    def left(project, index, merge_details=False):
        label = " ".join([text_value(project.get("title")), text_value(project.get("role")), " ".join(content_items(project.get("technologies", [])))])
        start_date = text_value(project.get("start_date"))
        end_date = text_value(project.get("end_date"))
        source_dates = (
            f"{start_date} - {end_date}" if start_date and end_date
            else text_value(project.get("dates")) or start_date or end_date
        )
        dates = format_project_period(source_dates)
        # Use the people icon in the project experience rail.
        icon = "\uE716"  # People
        return cell(
            para(
                run("%02d" % (index + 1), bold=True, color="FFFFFF", size=38),
                align="center",
                line=300,
                after=0,
                keep_next=True,
            )
            + (
                para(
                    run(dates, color="DCE5F0", size=15),
                    align="center",
                    line=180,
                    after=20,
                    keep_next=True,
                )
                if dates else ""
            )
            + para(icon_run(icon, size=24, color=GOLD_BRIGHT, position=-2), align="center", line=260),
            w=1100,
            fill=NAVY,
            mar={"top": 90, "left": 90, "bottom": 60, "right": 90},
            v_align="center",
            v_merge="restart" if merge_details else None,
        )

    def marker(index, show_dot=True, merge_state=None):
        content = (
            para(run("\u25CF", color=GOLD_BRIGHT, size=18), align="center", line=190, before=40 if index == 0 else 55)
            if show_dot else ""
        )
        return cell(
            content,
            w=300,
            mar={"left": 0, "bottom": 0, "right": 0},
            borders={"left": {"color": BLUE_RULE, "size": 8}},
            v_merge=merge_state,
        )

    def labeled_heading(label):
        return para(
            icon_run(icon_for_label(label), size=22, position=-1)
            + run("  " + label, bold=True, color=NAVY, size=18),
            line=300,
            before=30,
            after=25,
            keep_next=True,
            left=ICON_TEXT_INDENT,
            hanging=ICON_TEXT_INDENT,
        )

    def meta_line(label, value):
        value = text_value(value)
        if not value:
            return ""
        normalized_label = label.casefold()
        if normalized_label == "role":
            symbol = "\uE716"  # People icon for the consultant role
        elif normalized_label == "technologies":
            symbol = "\uE7F7"  # Laptop icon for the software/tool stack
        else:
            symbol = icon_for_label(label + " " + value)
        return para(
            icon_run(symbol, size=22, position=-1)
            + run("  " + label + ": ", bold=True, color=NAVY, size=17)
            + run(value, color=INK, size=17),
            line=280,
            after=6,
            left=ICON_TEXT_INDENT,
            hanging=ICON_TEXT_INDENT,
        )

    def right(project, index):
        role = text_value(project.get("role"))
        display_title = text_value(project.get("title")) or role
        technologies = "  ·  ".join(content_items(project.get("technologies", [])))
        project_label = " ".join([display_title, role, technologies])
        description = text_value(project.get("description"))
        def project_items(*keys):
            for key in keys:
                value = project.get(key)
                if not has_content(value):
                    continue
                if isinstance(value, str):
                    value = [value]
                items = content_items(value)
                if items:
                    return items
            return []

        highlights = project_items("highlights", "responsibilities", "key_responsibilities", "duties")
        outcomes = project_items("outcomes", "key_outcomes", "achievements")
        detail_columns = []
        if highlights:
            detail_columns.append(("Key Responsibilities", highlights))
        if outcomes:
            detail_columns.append(("Key Outcomes", outcomes))
        # Render all project details as paragraphs inside the outer project
        # row. Nested tables can make Word keep a whole project together and
        # leave a large unused area before the next section.
        detail_content = ""
        for label, items in detail_columns:
            items = content_items(items)[:6] if label == "Key Responsibilities" else content_items(items)
            if items:
                detail_content += labeled_heading(label) + "".join(
                    bullet(item, size=17, color=INK) for item in items
                )
        title_content = (
            para(
                icon_run(icon_for_label(project_label), size=24, position=-1)
                + run("  " + display_title, bold=True, color=NAVY, size=21),
                before=15,
                after=15,
                line=270,
                top_border=GOLD,
                keep_next=True,
                left=ICON_TEXT_INDENT,
                hanging=ICON_TEXT_INDENT,
            )
            if display_title else ""
        )
        industry = text_value(project.get("industry"))
        if industry:
            industry_content = para(
                icon_run(icon_for_label("industry"), size=14)
                + run("  Industry: ", bold=True, color=NAVY, size=12)
                + run(industry, color=NAVY, size=12),
                align="right",
                line=280,
                before=35,
                after=35,
            )
            top = title_content + industry_content
        else:
            top = title_content if display_title else ""
        metadata = ""
        if role and role.casefold() != display_title.casefold():
            metadata += meta_line("Role", role)
        metadata += meta_line("Location", project.get("location", ""))
        if technologies:
            metadata += meta_line("Technologies", technologies)
        if description:
            overview = labeled_heading("Project Overview") + para(
                run(description, size=18, color=INK),
                after=55,
                line=238,
                align="both",
            )
        else:
            overview = ""
        details = overview + detail_content
        intro_cell = cell(
            top + metadata,
            w=8504,
            mar={"top": 35 if index == 0 else 45, "left": 100, "bottom": 15 if details else 35, "right": 100},
            borders={
                "left": {"color": BLUE_RULE, "size": 8},
                **({} if details else {"bottom": {"color": RULE, "size": 4}}),
            },
        )
        details_cell = (
            cell(
                details,
                w=8504,
                mar={"top": 0, "left": 100, "bottom": 35, "right": 100},
                borders={
                    "left": {"color": BLUE_RULE, "size": 8},
                    "bottom": {"color": RULE, "size": 4},
                },
            )
            if details else ""
        )
        return intro_cell, details_cell

    rows = []
    for index, project in enumerate(projects):
        intro, details = right(project, index)
        rows.append([
            left(project, index, merge_details=bool(details)),
            marker(index, merge_state="restart" if details else None),
            intro,
        ])
        if details:
            # Separate the compact title/date row from longer descriptions and
            # responsibility lists so the first project can begin on page 1.
            rows.append([
                cell("", w=1100, fill=NAVY, mar={"left": 90, "right": 90}, v_merge="continue"),
                marker(index, show_dot=False, merge_state="continue"),
                details,
            ])
    # Keep the section heading inside the flowing project table. As a separate
    # paragraph before a table, Word can move both the heading and all project
    # entries to the next page and leave a large blank area behind.
    heading_row = [[
        cell(
            section_heading(section_number, "SELECTED PROJECT EXPERIENCE", before=35, keep_next=True),
            w=CONTENT_W,
            span=3,
        )
    ]]
    return table([1100, 300, 8504], heading_row + rows, allow_row_split=True)


def certifications_block(profile, section_number):
    certifications = content_items(profile.get("certifications", []))
    if not certifications:
        return ""
    count_width = 2400
    heading_width = CONTENT_W - count_width
    heading = table(
        [heading_width, count_width],
        [[
            cell(
                para(
                    run("CERTIFICATIONS", bold=True, color="FFFFFF", size=21, spacing=46),
                    before=35,
                    after=35,
                    line=256,
                    keep_next=True,
                ),
                w=heading_width,
                fill=NAVY,
                mar={"left": 160, "right": 100, "top": 45, "bottom": 45},
                borders={"bottom": {"color": GOLD, "size": 8}},
            ),
            cell(
                para(
                    run("%d CERTIFICATES" % len(certifications), bold=True, color="FFFFFF", size=14, spacing=18),
                    align="right",
                    before=55,
                    after=35,
                    line=236,
                    keep_next=True,
                ),
                w=count_width,
                fill=NAVY,
                mar={"left": 60, "right": 140, "top": 45, "bottom": 45},
                borders={"bottom": {"color": GOLD, "size": 8}},
            ),
        ]],
    )

    column_count = min(3, len(certifications))
    base_width = CONTENT_W // column_count
    col_widths = [base_width] * column_count
    col_widths[-1] += CONTENT_W - sum(col_widths)
    rows = []
    for start in range(0, len(certifications), 3):
        row = []
        for column in range(column_count):
            index = start + column
            if index < len(certifications):
                content = para(
                    icon_run(icon_for_label("certification"), size=25)
                    + run("  " + certifications[index], bold=True, color=NAVY, size=17),
                    before=40,
                    after=30,
                    line=280,
                    left=ICON_TEXT_INDENT,
                    hanging=ICON_TEXT_INDENT,
                )
            else:
                content = ""
            row.append(
                cell(
                    content,
                    w=col_widths[column],
                    mar={"top": 50, "left": 70, "bottom": 50, "right": 110},
                )
            )
        rows.append(row)
    return heading + table(col_widths, rows)


def education_block(profile, section_number):
    education = [
        {
            "qualification": text_value(item.get("qualification")),
            "institution": text_value(item.get("institution")),
            "year": text_value(item.get("year")),
        }
        for item in (profile.get("education") or [])
        if isinstance(item, dict) and any(has_content(item.get(key)) for key in ("qualification", "institution", "year"))
    ]
    if not education:
        return ""
    entries = []
    for item in education:
        if item["qualification"]:
            entries.append(
                para(
                    icon_run(icon_for_label("education"), size=20)
                    + run("  " + item["qualification"], bold=True, color=NAVY, size=19),
                    before=80,
                    line=270,
                    left=ICON_TEXT_INDENT,
                    hanging=ICON_TEXT_INDENT,
                )
            )
        if item.get("institution") or item.get("year"):
            institution_line = item.get("institution", "")
            if item.get("year"):
                institution_line += ("  (" if institution_line else "") + item["year"] + (")" if item.get("institution") else "")
            entries.append(
                para(
                    run(institution_line, color=INK, size=19),
                    left=ICON_TEXT_INDENT,
                    line=250,
                    after=70,
                )
            )
    return section_heading(section_number, "EDUCATION") + "".join(entries)


def awards_recognition_block(profile, section_number):
    """Show the final section only when the source includes awards or recognition."""
    items = content_items(profile.get("awards_recognition", []))
    if not items:
        return ""
    return section_heading(section_number, "AWARDS & RECOGNITION") + "".join(
        para(
            icon_run(icon_for_label("award recognition"), size=24)
            + run("  " + item, size=18),
            line=244,
            after=35,
            left=ICON_TEXT_INDENT,
            hanging=ICON_TEXT_INDENT,
        )
        for item in items
    )


def estimated_wrapped_lines(text, width):
    """Estimate Word's wrapped line count conservatively from space-delimited words."""
    lines = 1
    used = 0
    for word in text.split():
        word_length = len(word)
        if used and used + 1 + word_length > width:
            lines += 1
            used = word_length
        else:
            used = word_length if not used else used + 1 + word_length
    return lines


def summary_text_with_limit(profile, summary_items, max_lines=18, max_words=200):
    """Keep source wording within both the page-line and word limits."""
    source_text = " ".join(str(item).strip() for item in summary_items if str(item).strip())
    width = 58 if content_items(profile.get("key_strengths", [])) else 95
    if (estimated_wrapped_lines(source_text, width) <= max_lines
            and len(source_text.split()) <= max_words):
        return source_text

    candidates = []
    for paragraph in summary_items:
        for part in re.split(r"(?<=[.!?;])\s+|[\r\n]+", str(paragraph).strip()):
            part = part.strip()
            if part:
                candidates.append(part)

    role_material = [profile.get("role_title", ""), profile.get("role_qualifier", "")]
    role_material.extend(profile.get("discipline_tags", []))
    role_material.extend(item.get("label", "") for item in profile.get("expertise", []))
    role_material.extend(item.get("value", "") for item in profile.get("expertise", []))
    role_material.extend(profile.get("key_strengths", []))
    role_material.extend(group.get("group", "") for group in profile.get("competencies", []))
    role_terms = {
        token for token in re.findall(r"[a-z0-9+#.-]+", " ".join(role_material).casefold())
        if len(token) >= 3 and token not in {"and", "the", "for", "with", "from", "years", "experience"}
    }
    impact_terms = {
        "led", "delivered", "saved", "reduced", "improved", "launched", "built",
        "designed", "implemented", "automated", "achieved", "managed", "increased",
    }

    def rank(candidate):
        tokens = set(re.findall(r"[a-z0-9+#.-]+", candidate.casefold()))
        score = 2 * len(tokens & role_terms) + 3 * len(tokens & impact_terms)
        if re.search(r"[$%]|\b\d", candidate):
            score += 2
        return score

    selected_indices = set()
    remaining = max_lines
    remaining_words = max_words
    for index in sorted(range(len(candidates)), key=lambda item: (-rank(candidates[item]), item)):
        needed = estimated_wrapped_lines(candidates[index], width)
        word_count = len(candidates[index].split())
        if needed <= remaining and word_count <= remaining_words:
            selected_indices.add(index)
            remaining -= needed
            remaining_words -= word_count
    if not selected_indices and candidates:
        # Keep a source-exact leading phrase rather than leaving this section empty.
        words = candidates[0].split()[:max_words]
        kept = []
        while words:
            candidate = " ".join(kept + [words[0]])
            if estimated_wrapped_lines(candidate, width) > max_lines:
                break
            kept.append(words.pop(0))
        return " ".join(kept)
    return " ".join(candidates[index] for index in sorted(selected_indices))


def document_xml(profile, source_text=""):
    # Match the reference PDF: certifications precede the numbered profile
    # sections. Omitted optional sections do not leave gaps in numbering.
    sections = []
    ordered = (
        summary_block,
        competencies_block,
        expertise_block,
        projects_block,
        education_block,
        awards_recognition_block,
    )
    certification_section = certifications_block(profile, None)
    if certification_section:
        sections.append(certification_section)
    next_section_number = 1
    for builder in ordered:
        section = builder(profile, "%02d" % next_section_number)
        if section:
            sections.append(section)
            next_section_number += 1

    # Give each populated section a small consistent gap. Omitted sections do
    # not leave placeholders or reserved blank space.
    body_parts = [header_block(profile), spacer(85)]
    for index, section in enumerate(sections):
        if index:
            body_parts.append(spacer(80))
        body_parts.append(section)
    body = "".join(body_parts)
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
        'xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing" '
        'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
        'xmlns:pic="http://schemas.openxmlformats.org/drawingml/2006/picture"><w:body>'
        + body
        + '<w:sectPr><w:headerReference w:type="first" r:id="rId8"/><w:headerReference w:type="default" r:id="rId7"/><w:footerReference w:type="default" r:id="rId3"/><w:titlePg/>'
        '<w:pgSz w:w="%s" w:h="16838"/><w:pgMar w:top="%s" w:right="%s" w:bottom="206" '
        'w:left="%s" w:header="%s" w:footer="720" w:gutter="0"/><w:cols w:space="720"/>'
        '<w:docGrid w:linePitch="360"/></w:sectPr></w:body></w:document>'
        % (PAGE_W, MARGIN_TOP, MARGIN_RIGHT, MARGIN_LEFT, HEADER_DISTANCE)
    )


def footer_xml():
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:ftr xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        '<w:p><w:pPr><w:pBdr><w:top w:val="single" w:sz="6" w:space="8" w:color="%s"/></w:pBdr>'
        '<w:tabs><w:tab w:val="right" w:pos="%s"/></w:tabs>'
        '<w:spacing w:before="160" w:line="240" w:lineRule="auto"/></w:pPr>' % (GOLD, CONTENT_W)
        + run("CIFL   |   BUILDING THE FUTURE OF CONSULTING", bold=True, color=NAVY, size=14, spacing=30)
        + tab_run()
        + run("Page ", color=MUTED, size=14)
        + field_run("PAGE", "1", color=MUTED, size=14)
        + run(" of ", color=MUTED, size=14)
        + field_run("NUMPAGES", "2", color=MUTED, size=14)
        + "</w:p></w:ftr>"
    )


STYLES_XML = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<w:styles xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
    '<w:docDefaults><w:rPrDefault><w:rPr><w:rFonts w:ascii="Carlito" w:hAnsi="Carlito" '
    'w:eastAsia="Carlito" w:cs="Carlito"/><w:sz w:val="19"/><w:szCs w:val="19"/>'
    '<w:lang w:val="en-US"/></w:rPr></w:rPrDefault><w:pPrDefault><w:pPr>'
    '<w:spacing w:after="0" w:line="252" w:lineRule="auto"/></w:pPr></w:pPrDefault></w:docDefaults>'
    '<w:style w:type="paragraph" w:default="1" w:styleId="Normal"><w:name w:val="Normal"/>'
    '<w:qFormat/></w:style><w:style w:type="table" w:default="1" w:styleId="TableNormal">'
    '<w:name w:val="Normal Table"/><w:tblPr><w:tblInd w:w="0" w:type="dxa"/><w:tblCellMar>'
    '<w:top w:w="0" w:type="dxa"/><w:left w:w="108" w:type="dxa"/><w:bottom w:w="0" w:type="dxa"/>'
    '<w:right w:w="108" w:type="dxa"/></w:tblCellMar></w:tblPr></w:style></w:styles>'
)

SETTINGS_XML = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<w:settings xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
    '<w:zoom w:percent="100"/><w:defaultTabStop w:val="708"/><w:compat>'
    '<w:compatSetting w:name="compatibilityMode" w:uri="http://schemas.microsoft.com/office/word" '
    'w:val="15"/></w:compat></w:settings>'
)

CONTENT_TYPES_XML = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
    '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
    '<Default Extension="xml" ContentType="application/xml"/>'
    '<Default Extension="png" ContentType="image/png"/>'
    '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
    '<Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/>'
    '<Override PartName="/word/settings.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.settings+xml"/>'
    '<Override PartName="/word/footer1.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.footer+xml"/>'
    '<Override PartName="/word/header1.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.header+xml"/>'
    '<Override PartName="/word/headerFirst.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.header+xml"/>'
    '<Override PartName="/docProps/core.xml" ContentType="application/vnd.openxmlformats-package.core-properties+xml"/>'
    '<Override PartName="/docProps/app.xml" ContentType="application/vnd.openxmlformats-officedocument.extended-properties+xml"/>'
    "</Types>"
)

PACKAGE_RELS_XML = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
    '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>'
    '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties" Target="docProps/core.xml"/>'
    '<Relationship Id="rId3" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/extended-properties" Target="docProps/app.xml"/>'
    "</Relationships>"
)

DOCUMENT_RELS_XML = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
    '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>'
    '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/settings" Target="settings.xml"/>'
    '<Relationship Id="rId3" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/footer" Target="footer1.xml"/>'
    '<Relationship Id="rId4" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/image" Target="media/cifl-logo.png"/><Relationship Id="rId6" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/image" Target="media/cifl-title-rule.png"/>'
    '<Relationship Id="rId7" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/header" Target="header1.xml"/>'
    '<Relationship Id="rId8" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/header" Target="headerFirst.xml"/>'
    "</Relationships>"
)

HEADER_RELS_XML = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
    '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/image" Target="media/cifl-logo.png"/>'
    "</Relationships>"
)

HEADER_FIRST_RELS_XML = HEADER_RELS_XML

APP_XML = (
    '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    '<Properties xmlns="http://schemas.openxmlformats.org/officeDocument/2006/extended-properties">'
    "<Application>CIFL Profile Builder</Application></Properties>"
)


def core_xml(profile):
    return (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" '
        'xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:dcterms="http://purl.org/dc/terms/" '
        'xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">'
        "<dc:title>%s \u2014 Consultant Profile</dc:title><dc:creator>CIFL</dc:creator>"
        "<cp:lastModifiedBy>CIFL</cp:lastModifiedBy></cp:coreProperties>"
        % esc(profile["full_name"])
    )


def build_docx(profile, source_text=""):
    """Returns the .docx file content as bytes."""
    buffer = io.BytesIO()
    parts = [
        ("[Content_Types].xml", CONTENT_TYPES_XML),
        ("_rels/.rels", PACKAGE_RELS_XML),
        ("word/document.xml", document_xml(profile, source_text)),
        ("word/_rels/document.xml.rels", DOCUMENT_RELS_XML),
        ("word/header1.xml", page_header_xml(profile)),
        ("word/headerFirst.xml", page_header_xml(profile, first_page=True)),
        ("word/_rels/header1.xml.rels", HEADER_RELS_XML),
        ("word/_rels/headerFirst.xml.rels", HEADER_FIRST_RELS_XML),
        ("word/styles.xml", STYLES_XML),
        ("word/settings.xml", SETTINGS_XML),
        ("word/footer1.xml", footer_xml()),
        ("word/media/cifl-logo.png", (Path(__file__).parent / "assets" / "cifl-logo-template.png").read_bytes()),
        ("word/media/cifl-title-rule.png", (Path(__file__).parent / "assets" / "cifl-title-rule.png").read_bytes()),
        ("docProps/core.xml", core_xml(profile)),
        ("docProps/app.xml", APP_XML),
    ]
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, content in parts:
            archive.writestr(name, content if isinstance(content, bytes) else content.encode("utf-8"))
    return buffer.getvalue()

