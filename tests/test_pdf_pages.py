import io
import os
import re
import unittest
from contextlib import nullcontext
from unittest.mock import Mock, patch

from pypdf import PdfWriter
from pdf_format import (
    DocumentFormatError, document_body, has_unreadable_text, markdown_text,
    plain_formula, positioned_equations, repair_parser_text,
)
from pdf_math import math_replacements, positioned_math

with patch.dict(os.environ, {"PDF_TO_GENIE_LOCAL_OAUTH": "0", "PDF_TO_GENIE_BOOT_SELFTEST": "0"}):
    import app


class PdfPageTests(unittest.TestCase):
    def setUp(self):
        self.client = app.app.test_client()
        self.path = "/Volumes/catalog/schema/volume/a # file.pdf"

    def file_response(self, content):
        response = Mock()
        response.__enter__ = Mock(return_value=response)
        response.__exit__ = Mock(return_value=False)
        response.iter_content.return_value = [content]
        return response

    def test_browse_lists_all_supported_formats_and_preserves_pdf_response(self):
        names = ["report.pdf", "slides.PPTX", "letter.doc", "scan.JPEG", "scan.tiff", "notes.txt"]
        entries = [{"name": name, "path": f"/Volumes/c/s/v/{name}", "is_directory": False} for name in names]
        with patch.object(app, "paginate_any", return_value=entries):
            result = self.client.get("/api/browse", query_string={"path": "/Volumes/c/s/v"})
        self.assertEqual(result.status_code, 200)
        self.assertEqual({f["name"] for f in result.json["files"]}, set(names) - {"notes.txt"})
        self.assertEqual([f["name"] for f in result.json["pdfs"]], ["report.pdf"])

    def test_convert_non_pdf_documents_whole_without_pdf_position_processing(self):
        parsed = Mock()
        parsed.json.return_value = {"document": {
            "pages": [{"id": 0}],
            "elements": [{"type": "text", "content": "Price x = y", "bbox": [{"page_id": 0}]}],
        }}
        for extension in ("doc", "DOCX", "ppt", "PPTX", "jpg", "jpeg", "png", "tif", "tiff"):
            path = f"/Volumes/catalog/schema/volume/my report.{extension}"
            with self.subTest(extension=extension), patch.object(app, "call_api_any", return_value=parsed) as call, \
                    patch.object(app, "open_volume_pdf") as open_pdf:
                result = self.client.post("/api/convert", json={
                    "file_path": path, "domain": "domains/example", "defer_create": True,
                })
            self.assertEqual(result.status_code, 200)
            self.assertEqual(result.json["pages"][0]["display_name"], "my report")
            self.assertEqual(result.json["pages"][0]["body"], "Price x = y")
            self.assertEqual(call.call_args.kwargs["json"], {"content": path, "options": {"version": "2.0"}})
            self.assertTrue(result.json["warnings"])
            open_pdf.assert_not_called()

    def test_non_pdf_ranges_and_unsupported_types_are_rejected(self):
        for path, page_range in (("/Volumes/c/s/v/slides.pptx", "1-2"), ("/Volumes/c/s/v/notes.txt", "")):
            with self.subTest(path=path), patch.object(app, "call_api_any") as call:
                result = self.client.post("/api/convert", json={
                    "file_path": path, "domain": "domains/example", "page_range": page_range,
                })
                self.assertEqual(result.status_code, 400)
                call.assert_not_called()

    def test_oversized_non_pdf_document_does_not_create_page(self):
        parsed = Mock()
        parsed.json.return_value = {"error_status": [{"error_message": "Document has 101 pages"}]}
        with patch.object(app, "call_api_any", return_value=parsed) as call:
            result = self.client.post("/api/convert", json={
                "file_path": "/Volumes/c/s/v/slides.pptx", "domain": "domains/example",
            })
        self.assertEqual(result.status_code, 422)
        self.assertIn("cannot be split", result.json["error"])
        self.assertEqual(call.call_count, 1)

    def test_pdf_info_counts_pages_and_encodes_volume_path(self):
        writer = PdfWriter()
        for _ in range(3):
            writer.add_blank_page(width=100, height=100)
        content = io.BytesIO()
        writer.write(content)
        response = self.file_response(content.getvalue())
        with patch.object(app, "call_api_any", return_value=response) as call:
            result = self.client.get("/api/pdf-info", query_string={"file_path": self.path})
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.json["page_count"], 3)
        self.assertEqual(
            call.call_args.args[1],
            "/api/2.0/fs/files/Volumes/catalog/schema/volume/a%20%23%20file.pdf",
        )
        self.assertTrue(call.call_args.kwargs["stream"])
        response.__exit__.assert_called_once()

    def test_pdf_info_reports_unreadable_pdf_and_rejects_traversal(self):
        with patch.object(app, "call_api_any", return_value=self.file_response(b"not a pdf")):
            result = self.client.get("/api/pdf-info", query_string={"file_path": self.path})
        self.assertEqual(result.status_code, 422)
        with patch.object(app, "call_api_any") as call:
            result = self.client.get(
                "/api/pdf-info", query_string={"file_path": "/Volumes/a/b/c/../other.pdf"}
            )
        self.assertEqual(result.status_code, 400)
        call.assert_not_called()

    def test_pdf_info_rejects_oversized_download_and_closes_response(self):
        response = self.file_response(b"123456")
        with patch.object(app, "MAX_PDF_BYTES", 5), patch.object(app, "call_api_any", return_value=response):
            result = self.client.get("/api/pdf-info", query_string={"file_path": self.path})
        self.assertEqual(result.status_code, 413)
        response.__exit__.assert_called_once()

    def test_pdf_info_reports_password_protected_document(self):
        writer = PdfWriter()
        writer.add_blank_page(width=100, height=100)
        writer.encrypt("password")
        content = io.BytesIO()
        writer.write(content)
        with patch.object(app, "call_api_any", return_value=self.file_response(content.getvalue())):
            result = self.client.get("/api/pdf-info", query_string={"file_path": self.path})
        self.assertEqual(result.status_code, 422)
        self.assertIn("Password-protected", result.json["error"])

    def test_convert_uses_only_requested_pages_and_rejects_parser_mismatch(self):
        parse = Mock()
        parse.json.return_value = {"document": {
            "pages": [{"id": 2}, {"id": 3}],
            "elements": [{"type": "text", "content": "Content"}],
        }}
        payload = {
            "file_path": self.path, "domain": "domains/example",
            "page_range": "3-4", "defer_create": True,
        }
        with patch.object(app, "call_api_any", return_value=parse) as call:
            result = self.client.post("/api/convert", json=payload)
        self.assertEqual(result.status_code, 200)
        self.assertTrue(result.json["deferred"])
        self.assertEqual(result.json["pages"][0]["body"], "Content")
        self.assertEqual(call.call_count, 1)
        self.assertEqual(call.call_args_list[0].kwargs["json"]["options"]["page_range"], "3-4")

        parse.json.return_value = {"document": {"pages": [{"id": 0}, {"id": 1}]}}
        with patch.object(app, "call_api_any", return_value=parse) as call:
            result = self.client.post("/api/convert", json=payload)
        self.assertEqual(result.status_code, 422)
        self.assertIn("exactly the selected", result.json["error"])
        self.assertEqual(call.call_count, 1)

    def test_convert_rejects_invalid_or_oversized_ranges(self):
        payload = {"file_path": self.path, "domain": "domains/example", "defer_create": True}
        for page_range in ("0", "5-3", "1,3", "1-101"):
            with self.subTest(page_range=page_range), patch.object(app, "call_api_any") as call:
                result = self.client.post("/api/convert", json={**payload, "page_range": page_range})
                self.assertEqual(result.status_code, 400)
                call.assert_not_called()

    def test_convert_uses_requested_page_name_and_preserves_legacy_default(self):
        parse = Mock()
        parse.json.return_value = {"document": {"elements": [{"type": "text", "content": "Content"}]}}
        created = Mock()
        created.json.return_value = {"name": "pages/123"}
        payload = {"file_path": self.path, "domain": "domains/example"}
        for supplied, expected in (({"display_name": "  Edited Title  "}, "Edited Title"), ({}, "a # file")):
            with self.subTest(supplied=supplied), patch.object(
                app, "call_api_any", side_effect=[parse, created]
            ) as call:
                result = self.client.post("/api/convert", json={**payload, **supplied})
                self.assertEqual(result.status_code, 200)
                self.assertEqual(call.call_args_list[1].kwargs["json"]["display_name"], expected)
                self.assertEqual(result.json["pages"][0]["display_name"], expected)

    def test_convert_preserves_source_content_and_formats_formula(self):
        parse = Mock()
        parse.json.return_value = {"document": {"elements": [
            {"type": "title", "content": "Original title"},
            {"type": "text", "content": r"The value is $P = (1 + r)^n$."},
            {"type": "text", "content": "Another original paragraph."},
        ]}}
        body = "## Original title\n\nThe value is **P = (1 + r)<sup>n</sup>**.\n\nAnother original paragraph."
        created = Mock()
        created.json.return_value = {"name": "pages/123"}
        with patch.object(app, "call_api_any", side_effect=[parse, created]) as call:
            result = self.client.post("/api/convert", json={"file_path": self.path, "domain": "domains/example"})
        self.assertEqual(result.status_code, 200)
        self.assertEqual(call.call_args_list[1].kwargs["json"]["body"], body)
        self.assertEqual(call.call_args_list[1].kwargs["json"]["description"], "")
        self.assertEqual(call.call_args_list[1].kwargs["json"]["synonyms"], [])
        self.assertEqual(result.json["pages"][0]["body"], body)

    def test_convert_fails_without_writing_if_source_cannot_be_reproduced(self):
        for element in (
            {"type": "figure", "content": None},
            {"type": "text", "content": r"$\unknown{x}$"},
            {"type": "table", "content": '<table><tr><td colspan="2">Text</td></tr></table>'},
        ):
            parse = Mock()
            parse.json.return_value = {"document": {"elements": [element]}}
            with self.subTest(element=element), patch.object(app, "call_api_any", return_value=parse) as call:
                result = self.client.post("/api/convert", json={"file_path": self.path, "domain": "domains/example"})
                self.assertEqual(result.status_code, 422)
                self.assertIn("Cannot reproduce", result.json["error"])
                self.assertEqual(call.call_count, 1)

    def test_formula_formatting_preserves_grouping_and_rejects_unknown_commands(self):
        self.assertEqual(plain_formula(r"\frac{a+b}{c+d}"), "(a+b) / (c+d)")
        self.assertEqual(plain_formula(r"e^{-r(T-t)}"), "e<sup>-r(T-t)</sup>")
        self.assertEqual(plain_formula(r"\sum_{i=0}^d \xi_i"), "∑<sub>i=0</sub><sup>d</sup> ξ<sub>i</sub>")
        self.assertEqual(markdown_text(r"Water potential: $\Psi = \psi_1$"),
                         "Water potential: **Ψ = ψ<sub>1</sub>**")
        with self.assertRaises(DocumentFormatError):
            plain_formula(r"\unknown{x}")
        self.assertEqual(markdown_text("Costs $5 and $10."), "Costs $5 and $10.")
        self.assertEqual(markdown_text("A <u>critical</u> point."), "A **critical** point.")
        self.assertEqual(markdown_text(r"<u>Value $x_1$</u>"), "**Value x<sub>1</sub>**")
        self.assertEqual(markdown_text("<u>first\nsecond</u>"), "**first**  \n**second**")

    def test_formula_formats_labeled_right_arrow(self):
        self.assertEqual(markdown_text(r"$\xrightarrow{\text{Meiosis}}$"),
                         "**→<sup>Meiosis</sup>**")
        self.assertEqual(plain_formula(r"\xrightarrow{}"), "→")
        with self.assertRaises(DocumentFormatError):
            plain_formula(r"\xrightarrow[below]{above}")
        with self.assertRaises(DocumentFormatError):
            plain_formula(r"\xrightarrow")

    def test_pdf_positions_recover_scripts_in_matching_equation(self):
        fragments = [
            ("max{S", 0, 100, 10), ("T", 25, 98.5, 7), (" −K, 0} ∶= (S", 30, 100, 10),
            ("T", 85, 98.5, 7), (" −K)", 90, 100, 10), ("+", 110, 104.3, 7),
            (" (1.1)\n", 120, 100, 10),
        ]
        page = Mock()
        page.extract_text.side_effect = lambda visitor_text: [
            visitor_text(text, [1, 0, 0, 1, 0, 0], [1, 0, 0, 1, x, y], None, size)
            for text, x, y, size in fragments
        ]
        reader = Mock()
        reader.pages = [page]
        equations = positioned_equations(reader, [0])
        parsed = {"document": {"elements": [{
            "type": "text", "content": "max{ST −K, 0} ∶= (ST −K)+ (1.1)",
            "bbox": [{"page_id": 0}],
        }]}}
        self.assertEqual(document_body(parsed, equations),
            r"**max\{S<sub>T</sub> −K, 0\} ∶= (S<sub>T</sub> −K)<sup>+</sup>** (1.1)")
        replacements = {0: [(re.compile("ST"), "**S<sub>T</sub>**", "inline")]}
        self.assertEqual(document_body(parsed, equations, replacements),
            r"**max\{S<sub>T</sub> −K, 0\} ∶= (S<sub>T</sub> −K)<sup>+</sup>** (1.1)")
        parsed["document"]["elements"][0]["content"] = "max{ST −K, 1} ∶= (ST −K)+ (1.1)"
        self.assertNotIn("<sub>", document_body(parsed, equations))

    def test_convert_warns_when_equation_positions_cannot_be_matched(self):
        parsed = Mock()
        parsed.json.return_value = {"document": {
            "pages": [{"id": 0}],
            "elements": [{"type": "text", "content": "x = y (1.1)", "bbox": [{"page_id": 0}]}],
        }}
        reader = Mock()
        reader.pages = [Mock()]
        with patch.object(app, "call_api_any", return_value=parsed), \
             patch.object(app, "open_volume_pdf", return_value=nullcontext(reader)), \
             patch.object(app, "positioned_equations", return_value={0: {}}):
            result = self.client.post("/api/convert", json={
                "file_path": self.path, "domain": "domains/example", "page_range": "1", "defer_create": True,
            })
        self.assertEqual(result.status_code, 200)
        self.assertTrue(any("could not be matched" in warning for warning in result.json["warnings"]))
        self.assertTrue(any("created page" in warning for warning in result.json["warnings"]))

    def test_parser_damage_is_recovered_only_from_unique_pdf_text(self):
        parsed = {"document": {"elements": [{
            "type": "text", "bbox": [{"page_id": 0}],
            "content": "The de\x0cned cash-\row <u>70</u> was paid from space (\n,F, P).",
        }]}}
        source = "The deﬁned cash-ﬂow 70 was paid from space (Ω,F,P)."
        repair_parser_text(parsed, {0: {"source_text": source}})
        self.assertEqual(parsed["document"]["elements"][0]["content"],
                         "The defined cash-flow <u>70</u> was paid from space (Ω,F, P).")
        self.assertFalse(has_unreadable_text(parsed))

        parsed["document"]["elements"][0]["content"] = "prefix \x0b suffix"
        repair_parser_text(parsed, {0: {"source_text": "prefix ff suffix and prefix ff suffix"}})
        self.assertEqual(parsed["document"]["elements"][0]["content"], "prefix \x0b suffix")
        self.assertTrue(has_unreadable_text(parsed))

        parsed["document"]["elements"][0]["content"] = 'a simple\n\\coin \rip" where \n = {w}.'
        repair_parser_text(parsed, {0: {"source_text": 'a simple\n“coin ﬂip” where Ω = {w}.'}})
        self.assertEqual(parsed["document"]["elements"][0]["content"], 'a simple\n"coin flip" where Ω = {w}.')

    def test_native_math_reconstructs_fraction_cases_and_inline_scripts(self):
        fragments = [
            ("asset price", 0, 100, 10), (" π", 55, 100, 10), ("0", 61, 98.5, 7),
            (" at time", 68, 100, 10),
            ("π = 100, K = 100, and S(ω) =", 20, 80, 10),
            ("⎧⎪⎪⎨⎪⎪⎩", 180, 92, 10),
            ("120 if ω =ω", 190, 87, 10), ("+", 250, 85.5, 7),
            ("90 if ω =ω", 190, 72.5, 10), ("−", 250, 71, 7), (" .", 270, 80, 10),
            ("payout C = (S − 100)", 0, 60, 10), ("+", 105, 64, 7), (" were", 112, 60, 10),
            ("10", 152, 64, 7), ("1+r", 150, 56.3, 7), (" today", 165, 60, 10),
            ("π", 20, 40, 10), ("0", 26, 44, 7), (" value", 32, 40, 10),
        ]
        page = Mock()
        def extract(visitor_text, visitor_operand_before):
            cm = [1, 0, 0, 1, 0, 0]
            for text, x, y, size in fragments:
                visitor_text(text, cm, [1, 0, 0, 1, x, y], None, size)
            for op, args in ((b"m", [150, 62.5]), (b"l", [163, 62.5]), (b"S", [])):
                visitor_operand_before(op, args, cm, cm)
        page.extract_text.side_effect = extract
        reader = Mock()
        reader.pages = [page]
        parsed = {"document": {"elements": [{"type": "text", "bbox": [{"page_id": 0}],
            "content": ("asset price π0 at time\n\n⎧⎪⎪⎨⎪⎪⎩\n120 if ω = ω+\n90 if ω = ω−\n"
                        "π = 100, K = 100, and S(ω) =\n.\n\n"
                        "payout C = (S − 100)+ were <u>10</u>\n1+r today\nπ⁰ value")} ]}}
        layout = positioned_math(reader, [0])
        equations = {0: {"120ifω=ω+": [None] * len("120ifω=ω+")}}
        result = document_body(parsed, equations, math_replacements(parsed, layout))
        self.assertEqual(result,
            "asset price **π<sub>0</sub>** at time  \n  \n"
            r"**π = 100, K = 100, and S(ω) = \{120 if ω =ω<sub>+</sub>; 90 if ω =ω<sub>−</sub>\}**."
            "  \n  \n"
            "payout **C = (S − 100)<sup>+</sup>** were **(10) / (1+r)** today  \nπ⁰ value")

    def test_fraction_requires_matching_pdf_bar_and_occurrence_count(self):
        parsed = {"document": {"elements": [{"type": "text", "bbox": [{"page_id": 0}],
                                              "content": "<u>10</u>\n1+r; <u>10</u>\n1+r"}]}}
        native = {0: {"fractions": [("10", "1+r")], "cases": [], "scripts": {},
                      "contexts": [], "text": "10 1+r"}}
        self.assertEqual(math_replacements(parsed, native), {})
        native[0]["fractions"] = []
        self.assertEqual(math_replacements(parsed, native), {})

    def test_math_warnings_do_not_prevent_direct_page_creation(self):
        parsed = Mock()
        parsed.json.return_value = {"document": {"pages": [{"id": 0}],
            "elements": [{"type": "text", "content": "x = y", "bbox": [{"page_id": 0}]}]}}
        reader = Mock()
        reader.pages = [Mock()]
        created = Mock()
        created.json.return_value = {"name": "pages/123"}
        with patch.object(app, "call_api_any", side_effect=[parsed, created]) as call, \
             patch.object(app, "open_volume_pdf", return_value=nullcontext(reader)), \
             patch.object(app, "positioned_equations", return_value={0: {}}):
            result = self.client.post("/api/convert", json={"file_path": self.path, "domain": "domains/example"})
        self.assertEqual(result.status_code, 200)
        self.assertTrue(result.json["warnings"])
        self.assertEqual(call.call_count, 2)

    def test_parser_elements_and_tables_are_kept_in_order(self):
        parsed = {"document": {"elements": [
            {"type": "text", "content": "Before"},
            {"type": "table", "content": "<table><tr><td>Label</td><td>Value</td></tr>"
                "<tr><td>A | B</td><td>2<br>3</td></tr></table>"},
            {"type": "text", "content": "After"},
        ]}}
        self.assertEqual(document_body(parsed),
            "Before\n\n| Label | Value |\n| --- | --- |\n| A \\| B | 2  <br>3 |\n\nAfter")

    def test_convert_rejects_invalid_requested_page_name_before_parsing(self):
        payload = {"file_path": self.path, "domain": "domains/example"}
        for name in (" ", "x" * 201, 123, None):
            with self.subTest(name=name), patch.object(app, "call_api_any") as call:
                result = self.client.post("/api/convert", json={**payload, "display_name": name})
                self.assertEqual(result.status_code, 400)
                call.assert_not_called()

    def test_page_match_checks_all_pages_in_exact_domain(self):
        responses = [
            {"pages": [{"domain": "domains/child", "display_name": "Title"}], "next_page_token": "next"},
            {"pages": [{
                "name": "pages/123", "domain": "domains/example", "display_name": "title",
                "state": "DRAFT", "update_time": "2026-01-01T00:00:00Z",
            }]},
        ]
        requests = []

        def list_pages(method, path, **kwargs):
            requests.append(dict(kwargs["params"]))
            response = Mock()
            response.json.return_value = responses[len(requests) - 1]
            return response

        with patch.object(app, "call_api_any", side_effect=list_pages):
            result = self.client.post("/api/page-match", json={"domain": "domains/example", "display_name": "Title"})
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.json["match"]["name"], "pages/123")
        self.assertEqual(requests[0]["filter"], 'domain = "domains/example"')
        self.assertEqual(requests[1]["page_token"], "next")

    def test_page_match_rejects_ambiguous_or_incomplete_listing(self):
        page = {
            "name": "pages/123", "domain": "domains/example", "display_name": "Title",
            "state": "DRAFT", "update_time": "2026-01-01T00:00:00Z",
        }
        for data, status in (
            ({"pages": [page, {**page, "name": "pages/456"}]}, 409),
            ({"pages": [{"display_name": "Title"}]}, 502),
            ({"pages": [page], "next_page_token": "repeat"}, 502),
        ):
            response = Mock()
            response.json.return_value = data
            with self.subTest(data=data), patch.object(app, "call_api_any", return_value=response):
                result = self.client.post("/api/page-match", json={"domain": "domains/example", "display_name": "Title"})
                self.assertEqual(result.status_code, status)

    def test_confirmed_overwrite_preserves_state_for_both_creation_paths(self):
        match = {
            "name": "pages/123", "display_name": "Title", "state": "PUBLISHED",
            "update_time": "2026-01-01T00:00:00Z",
        }
        parse = Mock()
        parse.json.return_value = {"document": {"elements": [{"type": "text", "content": "Content"}]}}
        updated = Mock()
        updated.json.return_value = {"name": "pages/123", "state": "PUBLISHED"}
        common = {"domain": "domains/example", "display_name": "Title", "publish": False, "overwrite": {"match": match}}
        for state in ("DRAFT", "PUBLISHED"):
            confirmed = {**match, "state": state}
            updated.json.return_value = {"name": "pages/123", "state": state}
            common = {**common, "overwrite": {"match": confirmed}}
            for route, payload, responses in (
                ("/api/convert", {**common, "file_path": self.path}, [parse, updated]),
                ("/api/create-page", {**common, "body": "Content"}, [updated]),
            ):
                with self.subTest(route=route, state=state), patch.object(
                    app, "matching_page", return_value=confirmed
                ), patch.object(app, "call_api_any", side_effect=responses) as call:
                    result = self.client.post(route, json=payload)
                    self.assertEqual(result.status_code, 200)
                    self.assertEqual(result.json["pages"][0]["status"], "updated")
                    self.assertEqual(result.json["pages"][0]["state"], state)
                    method, path = call.call_args.args
                    self.assertEqual((method, path), ("PATCH", "/api/2.0/knowledge/pages/123"))
                    self.assertEqual(call.call_args.kwargs["params"]["update_mask"], "body,description,synonyms")
                    self.assertNotIn("state", call.call_args.kwargs["json"])

    def test_overwrite_refuses_changed_match_and_creates_only_when_still_absent(self):
        match = {
            "name": "pages/123", "display_name": "Title", "state": "DRAFT",
            "update_time": "2026-01-01T00:00:00Z",
        }
        body = {"domain": "domains/example", "display_name": "Title", "body": "Content"}
        with patch.object(app, "matching_page", return_value={**match, "update_time": "later"}), patch.object(
            app, "call_api_any"
        ) as call:
            result = self.client.post("/api/create-page", json={**body, "overwrite": {"match": match}})
            self.assertEqual(result.json["pages"][0]["status"], "error")
            self.assertIn("changed since confirmation", result.json["pages"][0]["error"])
            call.assert_not_called()
        with patch.object(app, "matching_page", return_value=match), patch.object(app, "call_api_any") as call:
            result = self.client.post("/api/create-page", json={**body, "overwrite": {"match": None}})
            self.assertEqual(result.json["pages"][0]["status"], "error")
            call.assert_not_called()
        created = Mock()
        created.json.return_value = {"name": "pages/new", "state": "DRAFT"}
        with patch.object(app, "matching_page", return_value=None), patch.object(app, "call_api_any", return_value=created) as call:
            result = self.client.post("/api/create-page", json={**body, "overwrite": {"match": None}})
            self.assertEqual(result.json["pages"][0]["status"], "created")
            self.assertEqual(call.call_args.args[0], "POST")


if __name__ == "__main__":
    unittest.main()
