"""Conservative reconstruction of mathematical layout from PDF text positions."""

import re
from collections import Counter


def has_math_candidates(parsed):
    return any(
        re.search(r"[=≤≥⎧⎩α-ωΑ-Ω⁰-⁹₀-₉]|<u>|\b[A-Za-z]\d+\b|\b[A-Za-z]\s*[+*/]\s*[A-Za-z0-9]\b",
                  element.get("content", ""))
        for element in (parsed.get("document") or {}).get("elements", [])
        if isinstance(element, dict) and element.get("type") == "text"
        and isinstance(element.get("content"), str)
    )


def _flexible(text):
    return r"\s*".join(re.escape(char) for char in text if not char.isspace())


def _scripted(fragments, baseline, size):
    result = []
    current = None
    for text, _, y, height in fragments:
        shift = y - baseline
        script = None
        if height <= size * 0.85 and abs(shift) >= size * 0.1:
            script = "sup" if shift > 0 else "sub"
        if script != current:
            if current:
                result.append(f"</{current}>")
            if script:
                result.append(f"<{script}>")
            current = script
        result.append(text)
    if current:
        result.append(f"</{current}>")
    return "".join(result).strip()


def positioned_math(reader, page_ids):
    """Extract only structures supported by both text positions and PDF drawing commands."""
    pages = {}
    for page_id in page_ids:
        fragments = []
        bars = []
        path_start = None
        pending = []

        def text_visitor(text, cm, tm, font, size):
            if not text.strip() or abs(cm[1]) > 0.001 or abs(cm[2]) > 0.001 or abs(tm[1]) > 0.001 or abs(tm[2]) > 0.001:
                return
            x = float(tm[4] * cm[0] + cm[4])
            y = float(tm[5] * cm[3] + cm[5])
            height = abs(float(size * cm[3]))
            if height and "\n" not in text.rstrip("\n"):
                fragments.append((text.rstrip("\n"), x, y, height))

        def operand_visitor(op, args, cm, tm):
            nonlocal path_start, pending
            if abs(cm[1]) > 0.001 or abs(cm[2]) > 0.001:
                path_start = None
                return
            if op in (b"m", b"l") and len(args) == 2:
                point = (float(args[0] * cm[0] + cm[4]), float(args[1] * cm[3] + cm[5]))
                if op == b"m":
                    path_start = point
                elif path_start:
                    if abs(point[1] - path_start[1]) < 0.15:
                        left, right = sorted((point[0], path_start[0]))
                        if 2 <= right - left <= 80:
                            pending.append((left, right, point[1]))
                    path_start = point
            elif op in (b"S", b"s"):
                bars.extend(pending)
                pending = []
                path_start = None
            elif op in (b"n", b"f", b"F", b"f*", b"B", b"B*", b"b", b"b*"):
                pending = []
                path_start = None

        source_text = reader.pages[page_id].extract_text(
            visitor_text=text_visitor, visitor_operand_before=operand_visitor
        )
        fractions = []
        for left, right, y in bars:
            near = [part for part in fragments
                    if left - 0.5 <= part[1] <= right + 0.5
                    and 0.4 < abs(part[2] - y) < part[3] * 1.5]
            upper = [part for part in near if part[2] > y]
            lower = [part for part in near if part[2] < y]
            if not upper or not lower:
                continue
            if max(p[2] for p in upper) - min(p[2] for p in upper) > 1:
                continue
            if max(p[2] for p in lower) - min(p[2] for p in lower) > 1:
                continue
            numerator = "".join(p[0] for p in sorted(upper, key=lambda p: p[1])).strip()
            denominator = "".join(p[0] for p in sorted(lower, key=lambda p: p[1])).strip()
            if numerator and denominator and len(numerator) <= 40 and len(denominator) <= 40:
                fractions.append((numerator, denominator))

        cases = []
        for index, brace in enumerate(fragments):
            if not (brace[0].startswith("⎧") and brace[0].endswith("⎩")):
                continue
            prefix = []
            for part in reversed(fragments[:index]):
                if prefix and abs(part[2] - prefix[0][2]) > part[3] * 0.6:
                    break
                if part[1] >= brace[1]:
                    break
                prefix.insert(0, part)
            if not prefix:
                continue
            baseline, size = prefix[0][2], prefix[0][3]
            rows = []
            for part in fragments[index + 1:]:
                if abs(part[2] - baseline) <= size * 0.3:
                    break
                if part[1] <= brace[1] or abs(part[2] - baseline) > size * 1.5:
                    break
                if not rows or abs(part[2] - rows[-1][0][2]) > size * 0.6:
                    rows.append([])
                rows[-1].append(part)
            if len(rows) == 2 and rows[0][0][2] > baseline > rows[1][0][2]:
                prefix_text = "".join(p[0] for p in prefix).strip()
                row_texts = ["".join(p[0] for p in row).strip() for row in rows]
                cases.append((brace[0], prefix_text, _scripted(prefix, baseline, size), row_texts,
                              [_scripted(row, row[0][2], row[0][3]) for row in rows]))

        scripts = Counter()
        contexts = []
        all_text = "".join(part[0] for part in fragments)
        for index, (previous, part) in enumerate(zip(fragments, fragments[1:]), 1):
            text, x, y, height = part
            prev_text, prev_x, prev_y, prev_height = previous
            base, value = prev_text.rstrip()[-1:], text.strip()
            if (not base or not value or len(value) > 3 or not (base.isalpha() or base in ")]}")
                    or text[0].isspace() or prev_text[-1].isspace()
                    or height > prev_height * 0.85 or x < prev_x
                    or x - prev_x > prev_height * (len(prev_text) + 1)
                    or not prev_height * 0.1 <= abs(y - prev_y) <= prev_height * 0.6):
                continue
            script = "sup" if y > prev_y else "sub"
            scripts[(base + value, script)] += 1
            if index + 1 < len(fragments):
                following = fragments[index + 1]
                if abs(following[2] - prev_y) < prev_height * 0.3 and following[1] > x:
                    contexts.append((base + value, script, following[0].strip()))
        pages[page_id] = {
            "fractions": fractions, "cases": cases, "scripts": scripts,
            "contexts": contexts, "text": all_text, "source_text": source_text,
        }
    return pages


def math_replacements(parsed, native):
    """Prepare replacements only when PDF and parser occurrences agree exactly."""
    from pdf_format import escape_formula

    elements = (parsed.get("document") or {}).get("elements", [])
    replacements = {}
    for page_id, layout in native.items():
        page_elements = [
            (index, element["content"]) for index, element in enumerate(elements)
            if isinstance(element, dict) and element.get("type") == "text"
            and isinstance(element.get("content"), str)
            and {box.get("page_id") for box in element.get("bbox", []) if isinstance(box, dict)} == {page_id}
        ]
        page_text = "\n".join(content for _, content in page_elements)
        rules = []
        for (numerator, denominator), count in Counter(layout["fractions"]).items():
            pattern = (r"<u>\s*" + _flexible(numerator) + r"\s*</u>\s*"
                       + _flexible(denominator) + r"(?![\w])")
            if len(re.findall(pattern, page_text, re.I)) == count:
                value = f"**({escape_formula(numerator)}) / ({escape_formula(denominator)})**"
                rules.append((re.compile(pattern, re.I), value, "layout"))

        for brace, prefix, formatted_prefix, rows, formatted_rows in layout["cases"]:
            pattern = (re.escape(brace) + r"\s*" + _flexible(rows[0]) + r"\s+"
                       + _flexible(rows[1]) + r"\s+" + _flexible(prefix) + r"(?:\s*(?=\.))?")
            if len(re.findall(pattern, page_text)) == 1:
                value = ("**" + escape_formula(formatted_prefix) + " \\{"
                         + "; ".join(escape_formula(row) for row in formatted_rows) + "\\}**")
                rules.append((re.compile(pattern), value, "layout"))

        resolved = set()
        for (raw, script), count in layout["scripts"].items():
            if layout["text"].count(raw) != count or len(re.findall(re.escape(raw), page_text)) != count:
                continue
            pattern = re.compile(re.escape(raw))
            if raw[0] == ")" and script == "sup":
                expanded = re.compile(r"(?:[A-Za-zα-ωΑ-Ω]\s*=\s*)?\([^()\n]{1,120}" + re.escape(raw))
                if len(expanded.findall(page_text)) == count:
                    pattern = expanded
            def value(match, script=script, raw=raw):
                return ("**" + escape_formula(match.group()[:-len(raw) + 1])
                        + f"<{script}>" + escape_formula(raw[1:]) + f"</{script}>**")
            rules.append((pattern, value, "inline"))
            resolved.add((raw, script))
        contextual = []
        for raw, script, following in layout["contexts"]:
            if (raw, script) in resolved or not following:
                continue
            pattern = re.compile(re.escape(raw) + r"(?=\s*" + _flexible(following[:40]) + r")")
            matches = list(pattern.finditer(page_text))
            if len(matches) == 1:
                contextual.append((matches[0].span(), raw, script, pattern))
        for span, raw, script, pattern in contextual:
            if any(other_span == span and other_script != script
                   for other_span, _, other_script, _ in contextual):
                continue
            value = "**" + escape_formula(raw[0]) + f"<{script}>" + escape_formula(raw[1:]) + f"</{script}>**"
            rules.append((pattern, value, "inline"))
        if rules:
            for index, _ in page_elements:
                replacements.setdefault(index, []).extend(rules)
    return replacements
