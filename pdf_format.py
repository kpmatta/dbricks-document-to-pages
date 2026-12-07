"""Format document-parser output without summarizing or inventing content."""

import re
import unicodedata
from html.parser import HTMLParser


class DocumentFormatError(ValueError):
    pass


SYMBOLS = {
    "alpha": "α", "beta": "β", "gamma": "γ", "delta": "δ", "epsilon": "ε",
    "theta": "θ", "lambda": "λ", "mu": "μ", "nu": "ν", "pi": "π",
    "rho": "ρ", "sigma": "σ", "tau": "τ", "phi": "φ", "varphi": "φ", "psi": "ψ",
    "xi": "ξ", "omega": "ω", "Gamma": "Γ", "Delta": "Δ", "Theta": "Θ",
    "Lambda": "Λ", "Pi": "Π", "Sigma": "Σ", "Phi": "Φ", "Psi": "Ψ", "Omega": "Ω",
    "in": "∈", "notin": "∉", "ge": "≥", "geq": "≥", "le": "≤", "leq": "≤",
    "ne": "≠", "neq": "≠", "equiv": "≡", "approx": "≈", "times": "×",
    "cdot": "·", "pm": "±", "mp": "∓", "infty": "∞", "sum": "∑",
    "prod": "∏", "int": "∫", "partial": "∂", "nabla": "∇", "ldots": "…",
    "cdots": "⋯", "to": "→", "rightarrow": "→", "leftarrow": "←",
    "forall": "∀", "exists": "∃", "subset": "⊂", "subseteq": "⊆",
    "cup": "∪", "cap": "∩", "mid": "|",
}
NUMBER_SETS = {"R": "ℝ", "N": "ℕ", "Z": "ℤ", "Q": "ℚ", "C": "ℂ", "P": "ℙ"}
MATH_PATTERN = re.compile(r"(?<!\\)\$\$(.+?)(?<!\\)\$\$|(?<!\\)\$(?!\$)([^$\n]+?)(?<!\\)\$", re.S)
UNDERLINE_PATTERN = re.compile(r"<u>(.*?)</u>", re.I | re.S)
UNREADABLE_PATTERN = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]|\r(?!\n)")


def has_unreadable_text(parsed):
    return any(
        UNREADABLE_PATTERN.search(element.get("content", ""))
        for element in (parsed.get("document") or {}).get("elements", [])
        if isinstance(element, dict) and isinstance(element.get("content"), str)
    )


def repair_parser_text(parsed, native):
    """Recover damaged parser characters only from a unique embedded-text match."""
    def normalized(text):
        return unicodedata.normalize("NFKC", text).translate(str.maketrans("“”‘’", '""\'\''))

    def flexible(text):
        return r"\s*".join(re.escape(char) for char in normalized(text) if not char.isspace())

    candidates = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]|\r(?!\n)|\\(?=[A-Za-z])|\n(?=\s*[,;=])")
    for element in (parsed.get("document") or {}).get("elements", []):
        if not isinstance(element, dict) or element.get("type") == "table" or not isinstance(element.get("content"), str):
            continue
        page_ids = {box.get("page_id") for box in element.get("bbox", []) if isinstance(box, dict)}
        if len(page_ids) != 1:
            continue
        source = native.get(next(iter(page_ids)), {}).get("source_text")
        if not isinstance(source, str) or not source:
            continue
        source = normalized(source)
        text = element["content"]
        matches = list(candidates.finditer(text))
        for match in reversed(matches):
            left = re.split(r"[\x00-\x09\x0b-\x1f\x7f<>]", text[:match.start()])[-1]
            right = re.split(r"[\x00-\x09\x0b-\x1f\x7f<>]", text[match.end():])[0]
            replacement = None
            for left_width, right_width in ((12, 12), (12, 8), (8, 12), (8, 8),
                                            (12, 4), (4, 12), (8, 4), (4, 8), (4, 4)):
                before, after = left[-left_width:], right[:right_width]
                if min(len(before.strip()), len(after.strip())) < 2 or len(before.strip()) + len(after.strip()) < 8:
                    continue
                pattern = flexible(before) + r"\s*([^\s\x00-\x1f<>]{1,4})\s*" + flexible(after)
                found = list(re.finditer(pattern, source))
                if len(found) != 1:
                    continue
                value = found[0].group(1)
                char = match.group()
                if char == "\\" and value not in ('"', "'"):
                    continue
                if char == "\n" and not (
                    len(value) == 1 and ("\u0370" <= value <= "\u03ff" or unicodedata.category(value) == "Sm")
                ):
                    continue
                replacement = value
                break
            if replacement is not None:
                text = text[:match.start()] + replacement + text[match.end():]
        element["content"] = text


def is_equation_line(line):
    line = line.strip()
    if not line or len(line) > 240 or "$" in line or not re.search(r"[=≤≥]", line):
        return False
    words = re.findall(r"[A-Za-z]{3,}", line)
    return all(word.lower() in {"max", "min", "log", "sin", "cos", "tan", "exp", "lim", "sup", "inf", "sqrt"}
               for word in words)


def has_positioned_equations(parsed):
    document = parsed.get("document") or {}
    return any(
        is_equation_line(line)
        for element in document.get("elements", [])
        if isinstance(element, dict) and element.get("type") == "text"
        and isinstance(element.get("content"), str)
        for line in element["content"].splitlines()
    )


def positioned_equations(reader, page_ids):
    """Find standalone PDF equations with reliably positioned scripts."""
    equations = {}
    for page_id in page_ids:
        lines = []
        current = []
        baseline = None
        font_size = None

        def finish():
            nonlocal current, baseline, font_size
            if current:
                lines.append(current)
            current, baseline, font_size = [], None, None

        def visit(text, cm, tm, font, size):
            nonlocal baseline, font_size
            if not text.strip():
                return
            if abs(cm[1]) > 0.001 or abs(cm[2]) > 0.001 or abs(tm[1]) > 0.001 or abs(tm[2]) > 0.001:
                finish()
                return
            x = tm[4] * cm[0] + cm[4]
            y = tm[5] * cm[3] + cm[5]
            height = abs(size * cm[3])
            if not height or "\n" in text.rstrip("\n"):
                finish()
                return
            if baseline is None or abs(y - baseline) > font_size * 0.6:
                finish()
                baseline, font_size = y, height
            current.append((text.rstrip("\n"), x, y, height))
            if text.endswith("\n"):
                finish()

        reader.pages[page_id].extract_text(visitor_text=visit)
        finish()
        page_equations = {}
        for line in lines:
            baseline = line[0][2]
            font_size = line[0][3]
            if any(line[i][1] > line[i + 1][1] + 0.5 for i in range(len(line) - 1)):
                continue
            raw = "".join(part[0] for part in line)
            if not is_equation_line(raw):
                continue
            key = "".join(raw.split())
            positions = []
            for text, _, y, height in line:
                shift = y - baseline
                script = None
                if height <= font_size * 0.85 and abs(shift) >= font_size * 0.1:
                    script = "sup" if shift > 0 else "sub"
                positions.extend(script for char in text if not char.isspace())
            if key and key not in page_equations:
                page_equations[key] = positions
            else:
                page_equations[key] = None
        equations[page_id] = page_equations
    return equations


def plain_formula(formula):
    """Translate supported LaTeX into unambiguous inline mathematical text."""
    text = formula
    position = 0

    def argument():
        nonlocal position
        while position < len(text) and text[position].isspace():
            position += 1
        if position >= len(text):
            raise DocumentFormatError("A formula has a missing argument")
        if text[position] == "{":
            position += 1
            result = expression(True)
            return result
        if text[position] == "\\":
            return command()
        char = text[position]
        position += 1
        return char

    def command():
        nonlocal position
        position += 1
        match = re.match(r"[A-Za-z]+|.", text[position:])
        if not match:
            raise DocumentFormatError("A formula ends with an incomplete LaTeX command")
        name = match.group()
        position += len(name)
        if name in SYMBOLS:
            return SYMBOLS[name]
        if name in ("left", "right"):
            return ""
        if name in (",", ";", ":", "!", " "):
            return " " if name != "!" else ""
        if name in ("{", "}", "%", "$", "_", "#", "&", "|"):
            return name
        if name in ("frac", "dfrac", "tfrac"):
            numerator, denominator = argument(), argument()
            return f"({numerator}) / ({denominator})"
        if name == "xrightarrow":
            while position < len(text) and text[position].isspace():
                position += 1
            if position < len(text) and text[position] == "[":
                raise DocumentFormatError("Unsupported lower label on \\xrightarrow")
            label = argument()
            return f"→<sup>{label}</sup>" if label else "→"
        if name == "sqrt":
            return f"sqrt({argument()})"
        if name in ("bar", "overline", "hat", "vec", "tilde"):
            return f"{name}({argument()})"
        if name == "mathbb":
            value = argument()
            if value not in NUMBER_SETS:
                raise DocumentFormatError(f"Unsupported mathematical alphabet: {value}")
            return NUMBER_SETS[value]
        if name in ("mathcal", "mathbf", "mathrm", "mathit"):
            style = {"mathcal": "cal", "mathbf": "bold", "mathrm": "roman", "mathit": "italic"}[name]
            return f"{style}({argument()})"
        if name in ("text", "operatorname"):
            return argument()
        raise DocumentFormatError(f"Unsupported formula command: \\{name}")

    def expression(nested=False):
        nonlocal position
        result = []
        while position < len(text):
            char = text[position]
            if char == "}":
                if not nested:
                    raise DocumentFormatError("A formula has unmatched braces")
                position += 1
                return "".join(result)
            if char == "{":
                position += 1
                result.append("(" + expression(True) + ")")
            elif char == "\\":
                result.append(command())
            elif char in "_^":
                position += 1
                value = argument()
                tag = "sub" if char == "_" else "sup"
                result.append(f"<{tag}>{value}</{tag}>")
            else:
                position += 1
                result.append(" " if char in "\r\n" else char)
        if nested:
            raise DocumentFormatError("A formula has unmatched braces")
        return "".join(result)

    return expression().strip()


def escape_markdown(value):
    value = re.sub(r"([\\`*_{}\[\]<>|#])", r"\\\1", value)
    value = re.sub(r"(?m)^(\s*)([-+])(?=\s)", r"\1\\\2", value)
    return re.sub(r"(?m)^(\s*\d+)([.)])(?=\s)", r"\1\\\2", value)


def escape_formula(value):
    parts = re.split(r"(</?(?:sub|sup)>)", value)
    return "".join(part if re.fullmatch(r"</?(?:sub|sup)>", part) else escape_markdown(part) for part in parts)


def positioned_formula(line, positions):
    suffix = re.search(r"\s+\(\d+(?:\.\d+)+\)\s*$", line)
    end = suffix.start() if suffix else len(line)
    formatted = []
    current = None
    index = 0
    for char in line[:end]:
        script = positions[index] if not char.isspace() else None
        if not char.isspace():
            index += 1
        if script != current:
            if current:
                formatted.append(f"</{current}>")
            if script:
                formatted.append(f"<{script}>")
            current = script
        formatted.append(escape_markdown(char))
    if current:
        formatted.append(f"</{current}>")
    return "**" + "".join(formatted) + "**" + escape_markdown(line[end:])


def unmatched_equations(parsed, equations):
    count = 0
    for element in (parsed.get("document") or {}).get("elements", []):
        if not isinstance(element, dict) or element.get("type") != "text" or not isinstance(element.get("content"), str):
            continue
        page_ids = {box.get("page_id") for box in element.get("bbox", []) if isinstance(box, dict)}
        known = equations.get(next(iter(page_ids)), {}) if len(page_ids) == 1 else {}
        for line in element["content"].splitlines():
            if is_equation_line(line) and known.get("".join(line.split())) is None:
                count += 1
    return count


def markdown_text(text, equations=None):
    if equations:
        lines = text.split("\n")
        replacements = {}
        for i, line in enumerate(lines):
            positions = equations.get("".join(line.split()))
            if positions is not None:
                marker = f"\0{i}\0"
                while marker in text:
                    marker = "\0" + marker
                replacements[marker] = positioned_formula(line, positions)
                lines[i] = marker
        formatted = markdown_text("\n".join(lines))
        for marker, formula in replacements.items():
            formatted = formatted.replace(marker, formula)
        return formatted

    pieces = []
    end = 0
    matches = sorted(
        [(match, "formula") for match in MATH_PATTERN.finditer(text)]
        + [(match, "underline") for match in UNDERLINE_PATTERN.finditer(text)],
        key=lambda item: item[0].start(),
    )
    for match, kind in matches:
        if match.start() < end:
            continue
        if (kind == "formula" and match.group(2) and match.group(2)[0].isdigit()
                and match.end() < len(text) and text[match.end()].isdigit()):
            continue
        pieces.append(escape_markdown(text[end:match.start()]))
        if kind == "underline":
            pieces.append("\n".join(
                "**" + markdown_text(line).replace("**", "") + "**"
                for line in match.group(1).split("\n")
            ))
        else:
            formula = plain_formula(match.group(1) or match.group(2))
            if not formula:
                raise DocumentFormatError("The parser returned an empty formula")
            pieces.append("**" + escape_formula(formula) + "**")
        end = match.end()
    pieces.append(escape_markdown(text[end:]))
    return "".join(pieces).replace("\n", "  \n")


class TableParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.rows = []
        self.row = None
        self.cell = None

    def handle_starttag(self, tag, attrs):
        if tag in ("td", "th"):
            if self.row is None or self.cell is not None:
                raise DocumentFormatError("The PDF contains an unsupported table layout")
            if any(name in ("rowspan", "colspan") and value != "1" for name, value in attrs):
                raise DocumentFormatError("The PDF contains a table with merged cells")
            self.cell = []
        elif tag == "tr":
            if self.row is not None:
                raise DocumentFormatError("The PDF contains a nested table")
            self.row = []
        elif tag == "br" and self.cell is not None:
            self.cell.append("\n")
        elif tag not in ("table", "thead", "tbody", "tfoot"):
            raise DocumentFormatError(f"The PDF contains unsupported table markup: {tag}")

    def handle_endtag(self, tag):
        if tag in ("td", "th"):
            if self.cell is None or self.row is None:
                raise DocumentFormatError("The PDF contains malformed table markup")
            self.row.append(markdown_text("".join(self.cell).strip()).replace("\n", "<br>"))
            self.cell = None
        elif tag == "tr":
            if self.row is None or self.cell is not None:
                raise DocumentFormatError("The PDF contains malformed table markup")
            self.rows.append(self.row)
            self.row = None

    def handle_data(self, data):
        if self.cell is not None:
            self.cell.append(data)
        elif data.strip():
            raise DocumentFormatError("The PDF contains text outside a table cell")


def markdown_table(content):
    parser = TableParser()
    parser.feed(content)
    parser.close()
    rows = parser.rows
    if parser.row is not None or parser.cell is not None or not rows or not rows[0]:
        raise DocumentFormatError("The PDF contains an incomplete table")
    width = len(rows[0])
    if any(len(row) != width for row in rows):
        raise DocumentFormatError("The PDF contains a table with inconsistent columns")
    line = lambda row: "| " + " | ".join(row) + " |"
    return "\n".join([line(rows[0]), line(["---"] * width), *(line(row) for row in rows[1:])])


def document_body(parsed, equations=None, replacements=None):
    document = parsed.get("document")
    elements = document.get("elements") if isinstance(document, dict) else None
    if not isinstance(elements, list):
        raise DocumentFormatError("The document parser did not return document content")
    blocks = []
    for index, element in enumerate(elements):
        if not isinstance(element, dict) or not isinstance(element.get("type"), str):
            raise DocumentFormatError("The document parser returned an invalid element")
        kind = element["type"]
        if kind in ("figure", "signature"):
            raise DocumentFormatError("The PDF contains figures or signatures that cannot be reproduced as text")
        if kind not in ("text", "table", "title", "section_header", "caption",
                        "page_header", "page_footer", "page_number", "footnote"):
            raise DocumentFormatError(f"The PDF contains an unsupported element type: {kind}")
        content = element.get("content")
        if not isinstance(content, str) or not content.strip():
            raise DocumentFormatError(f"The document parser returned empty {kind} content")
        page_ids = {box.get("page_id") for box in element.get("bbox", []) if isinstance(box, dict)}
        page_equations = equations.get(next(iter(page_ids)), {}) if equations and len(page_ids) == 1 else {}
        if kind == "table":
            block = markdown_table(content)
        else:
            protected = {}
            source = content.strip()
            rules = (replacements or {}).get(index, [])

            def apply_rules(text, phase):
                for pattern, value, rule_phase in rules:
                    if rule_phase != phase:
                        continue
                    def replace(match):
                        marker = f"\0math{len(protected)}\0"
                        while marker in text:
                            marker = "\0" + marker
                        protected[marker] = value(match) if callable(value) else value
                        return marker
                    text = pattern.sub(replace, text)
                return text

            source = apply_rules(source, "layout")
            if page_equations:
                lines = source.split("\n")
                for line_index, line in enumerate(lines):
                    positions = page_equations.get("".join(line.split()))
                    if positions is not None:
                        marker = f"\0math{len(protected)}\0"
                        while marker in source:
                            marker = "\0" + marker
                        protected[marker] = positioned_formula(line, positions)
                        lines[line_index] = marker
                source = "\n".join(lines)
            source = apply_rules(source, "inline")
            block = markdown_text(source)
            for marker, value in protected.items():
                block = block.replace(marker, value)
        if kind in ("title", "section_header"):
            block = "## " + block
        blocks.append(block)
    if not blocks:
        raise DocumentFormatError("The document parser returned no content")
    return "\n\n".join(blocks)
