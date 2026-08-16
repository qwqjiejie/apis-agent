import sys
from types import SimpleNamespace

from app.modules.documents.parsing import get_file_type, is_supported, parse_file, validate_mime_type


class TestGetFileType:
    def test_lowercase_extension(self):
        assert get_file_type("document.pdf") == "pdf"

    def test_uppercase_extension(self):
        assert get_file_type("IMAGE.PNG") == "png"

    def test_mixed_case_extension(self):
        assert get_file_type("Report.DocX") == "docx"

    def test_no_extension(self):
        assert get_file_type("README") == ""

    def test_multiple_dots(self):
        assert get_file_type("archive.tar.gz") == "gz"

    def test_hidden_file(self):
        assert get_file_type(".gitignore") == ""

    def test_path_with_dirs(self):
        assert get_file_type("/path/to/file.txt") == "txt"


class TestIsSupported:
    def test_pdf(self):
        assert is_supported("doc.pdf") is True

    def test_docx(self):
        assert is_supported("report.docx") is True

    def test_txt(self):
        assert is_supported("notes.txt") is True

    def test_markdown(self):
        assert is_supported("notes.md") is True

    def test_csv(self):
        assert is_supported("table.csv") is True

    def test_xlsx(self):
        assert is_supported("table.xlsx") is True

    def test_pptx(self):
        assert is_supported("slides.pptx") is True

    def test_html(self):
        assert is_supported("page.html") is True

    def test_png(self):
        assert is_supported("screenshot.png") is True

    def test_jpg(self):
        assert is_supported("photo.jpg") is True

    def test_jpeg(self):
        assert is_supported("photo.jpeg") is True

    def test_exe(self):
        assert is_supported("virus.exe") is False

    def test_py(self):
        assert is_supported("script.py") is False

    def test_empty_extension(self):
        assert is_supported("noext") is False


class TestValidateMimeType:
    def test_pdf_correct_mime(self):
        valid, _ = validate_mime_type("doc.pdf", "application/pdf")
        assert valid is True

    def test_pdf_wrong_mime(self):
        valid, msg = validate_mime_type("doc.pdf", "text/plain")
        assert valid is False

    def test_png_correct_mime(self):
        valid, _ = validate_mime_type("img.png", "image/png")
        assert valid is True

    def test_jpg_correct_mime(self):
        valid, _ = validate_mime_type("img.jpg", "image/jpeg")
        assert valid is True

    def test_jpeg_correct_mime(self):
        valid, _ = validate_mime_type("img.jpeg", "image/jpeg")
        assert valid is True

    def test_docx_correct_mime(self):
        valid, _ = validate_mime_type("doc.docx", "application/vnd.openxmlformats-officedocument.wordprocessingml.document")
        assert valid is True

    def test_txt_correct_mime(self):
        valid, _ = validate_mime_type("readme.txt", "text/plain")
        assert valid is True

    def test_none_content_type(self):
        valid, msg = validate_mime_type("doc.pdf", None)
        assert valid is False
        assert "application/pdf" in msg

    def test_unsupported_extension(self):
        valid, msg = validate_mime_type("script.py", "text/x-python")
        assert valid is False
        assert msg == ""

    def test_bmp_correct_mime(self):
        valid, _ = validate_mime_type("img.bmp", "image/bmp")
        assert valid is True

    def test_webp_correct_mime(self):
        valid, _ = validate_mime_type("img.webp", "image/webp")
        assert valid is True

    def test_gif_correct_mime(self):
        valid, _ = validate_mime_type("anim.gif", "image/gif")
        assert valid is True

    def test_markdown_octet_stream_mime(self):
        valid, _ = validate_mime_type("notes.md", "application/octet-stream")
        assert valid is True

    def test_xlsx_correct_mime(self):
        valid, _ = validate_mime_type(
            "sheet.xlsx",
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )
        assert valid is True


class TestParseAdditionalFormats:
    def test_parse_csv(self, tmp_path):
        path = tmp_path / "items.csv"
        path.write_text("name,value\nalpha,42\n", encoding="utf-8")

        assert "alpha | 42" in parse_file(str(path), path.name)

    def test_parse_json(self, tmp_path):
        path = tmp_path / "data.json"
        path.write_text('{"answer": "不知道"}', encoding="utf-8")

        assert '"answer": "不知道"' in parse_file(str(path), path.name)

    def test_parse_html(self, tmp_path):
        path = tmp_path / "page.html"
        path.write_text("<html><body><h1>标题</h1><p>正文</p></body></html>", encoding="utf-8")

        parsed = parse_file(str(path), path.name)
        assert "标题" in parsed
        assert "正文" in parsed

    def test_parse_pdf_returns_markdown(self, monkeypatch, tmp_path):
        class FakePage:
            def __init__(self, text):
                self._text = text

            def extract_text(self):
                return self._text

        class FakePdf:
            pages = [FakePage("PDF 内容")]

            def __enter__(self):
                return self

            def __exit__(self, exc_type, exc, tb):
                return False

        monkeypatch.setitem(sys.modules, "pdfplumber", SimpleNamespace(open=lambda _: FakePdf()))

        path = tmp_path / "guide.pdf"
        path.write_bytes(b"%PDF-1.4")
        parsed = parse_file(str(path), path.name)

        assert parsed.startswith("# guide")
        assert "## Page 1" in parsed
        assert "PDF" in parsed

    def test_parse_pdf_marks_detected_headings(self, monkeypatch, tmp_path):
        class FakePage:
            def extract_text(self):
                return "\n".join([
                    "面向对象与面向过程 < 6",
                    "面向对象",
                    "什么是面向过程？",
                    "概述: 自顶而下的编程模式",
                    "正文内容",
                ])

        class FakePdf:
            pages = [FakePage()]

            def __enter__(self):
                return self

            def __exit__(self, exc_type, exc, tb):
                return False

        monkeypatch.setitem(sys.modules, "pdfplumber", SimpleNamespace(open=lambda _: FakePdf()))

        path = tmp_path / "guide.pdf"
        path.write_bytes(b"%PDF-1.4")
        parsed = parse_file(str(path), path.name)

        assert "## 面向对象与面向过程" in parsed
        assert "### 面向对象" in parsed
        assert "### 什么是面向过程？" in parsed
