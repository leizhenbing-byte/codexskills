#!/usr/bin/env python3
"""Prepare a local folder for NotebookLM upload.

The script avoids network calls and never modifies source files. It creates an
upload-ready directory with converted/split files, manifests, and batch lists.
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import hashlib
import html
from html.parser import HTMLParser
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import textwrap
import zipfile
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from typing import Iterable


DIRECT_UPLOAD_EXTS = {".pdf", ".docx", ".txt", ".md", ".csv", ".pptx", ".epub"}
MARKDOWN_ALIASES = {".markdown"}
IMAGE_EXTS = {
    ".avif",
    ".bmp",
    ".gif",
    ".heic",
    ".heif",
    ".ico",
    ".jp2",
    ".jpe",
    ".jpeg",
    ".jpg",
    ".png",
    ".tif",
    ".tiff",
    ".webp",
}
AUDIO_EXTS = {
    ".3g2",
    ".3gp",
    ".aac",
    ".aif",
    ".aifc",
    ".aiff",
    ".amr",
    ".au",
    ".avi",
    ".cda",
    ".m4a",
    ".mid",
    ".mp3",
    ".mp4",
    ".mpeg",
    ".ogg",
    ".opus",
    ".ra",
    ".ram",
    ".snd",
    ".wav",
    ".wma",
}
VIDEO_EXTS = {".mov", ".mkv", ".webm", ".m4v"}
TEXT_EXTS = {
    ".txt",
    ".md",
    ".markdown",
    ".csv",
    ".tsv",
    ".json",
    ".jsonl",
    ".yaml",
    ".yml",
    ".xml",
    ".html",
    ".htm",
    ".rtf",
    ".log",
}
OOXML_TEXT_EXTS = {".docx", ".pptx", ".xlsx"}
TEXTUTIL_EXTS = {".doc", ".rtf", ".html", ".htm", ".odt", ".pages"}
SKIP_DIR_NAMES = {"_notebooklm_ready", ".git", "__pycache__", "node_modules"}


@dataclass
class PreparedFile:
    original_path: str
    output_path: str = ""
    status: str = "ready"
    action: str = ""
    original_size: int = 0
    output_size: int = 0
    word_count: int = 0
    notes: list[str] = field(default_factory=list)


class SimpleHTMLTextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag.lower() in {"p", "br", "div", "li", "tr", "h1", "h2", "h3", "h4"}:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if data.strip():
            self.parts.append(data)

    def text(self) -> str:
        raw = " ".join(self.parts)
        raw = html.unescape(raw)
        return re.sub(r"\n\s+", "\n", raw).strip()


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Prepare local files for upload into NotebookLM.",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    parser.add_argument("source_folder", help="Folder containing source materials.")
    parser.add_argument("--notebook-title", help="NotebookLM notebook title.")
    parser.add_argument("--output-dir", help="Output directory. Defaults inside the source folder.")
    parser.add_argument("--max-sources", type=int, default=50, help="Notebook source count limit.")
    parser.add_argument("--max-mb", type=float, default=190.0, help="Per-source size safety limit.")
    parser.add_argument("--max-words", type=int, default=450_000, help="Per-source word safety limit.")
    parser.add_argument("--include-hidden", action="store_true", help="Include hidden files and folders.")
    parser.add_argument("--dry-run", action="store_true", help="Analyze without copying or converting.")
    parser.add_argument("--lowercase-ext", action="store_true", help="Normalize output extensions to lowercase.")
    return parser.parse_args()


def now_stamp() -> str:
    return dt.datetime.now().strftime("%Y%m%d-%H%M%S")


def slugify(value: str, fallback: str = "source") -> str:
    value = value.strip()
    value = re.sub(r"[^A-Za-z0-9._-]+", "-", value)
    value = re.sub(r"-{2,}", "-", value).strip("-._")
    return value[:90] or fallback


def short_hash(path: Path) -> str:
    return hashlib.sha1(str(path).encode("utf-8")).hexdigest()[:8]


def safe_output_name(index: int, path: Path, ext: str | None = None, suffix: str = "") -> str:
    chosen_ext = ext if ext is not None else path.suffix
    stem = slugify(path.stem, "source")
    digest = short_hash(path)
    return f"{index:03d}-{stem}{suffix}-{digest}{chosen_ext}"


def is_hidden_path(path: Path, root: Path) -> bool:
    try:
        rel = path.relative_to(root)
    except ValueError:
        rel = path
    return any(part.startswith(".") for part in rel.parts)


def iter_source_files(root: Path, include_hidden: bool) -> Iterable[Path]:
    for dirpath, dirnames, filenames in os.walk(root):
        current = Path(dirpath)
        dirnames[:] = [
            d
            for d in dirnames
            if d not in SKIP_DIR_NAMES and (include_hidden or not d.startswith("."))
        ]
        for filename in filenames:
            path = current / filename
            if not include_hidden and is_hidden_path(path, root):
                continue
            if path.name.startswith("~$"):
                continue
            yield path


def wordish_count(text: str) -> int:
    # Count Latin word runs plus individual CJK characters as a practical limit proxy.
    return len(re.findall(r"[A-Za-z0-9]+(?:[-'][A-Za-z0-9]+)?|[\u3400-\u9fff]", text))


def bytes_len(text: str) -> int:
    return len(text.encode("utf-8"))


def read_text_file(path: Path) -> str | None:
    data = path.read_bytes()
    if b"\x00" in data[:4096]:
        return None
    for encoding in ("utf-8", "utf-8-sig", "utf-16", "gb18030", "big5", "cp1252", "latin-1"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


def run_command(args: list[str], timeout: int = 120) -> subprocess.CompletedProcess[str] | None:
    try:
        return subprocess.run(
            args,
            check=False,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None


def local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def xml_paragraph_text(data: bytes) -> str:
    try:
        root = ET.fromstring(data)
    except ET.ParseError:
        return ""
    paragraphs: list[str] = []
    for paragraph in root.iter():
        if local_name(paragraph.tag) != "p":
            continue
        parts: list[str] = []
        for node in paragraph.iter():
            name = local_name(node.tag)
            if name == "t" and node.text:
                parts.append(node.text)
            elif name in {"tab"}:
                parts.append("\t")
            elif name in {"br", "cr"}:
                parts.append("\n")
        text = "".join(parts).strip()
        if text:
            paragraphs.append(text)
    if paragraphs:
        return "\n".join(paragraphs)
    texts = [node.text for node in root.iter() if local_name(node.tag) == "t" and node.text]
    return "\n".join(texts)


def extract_docx_text(path: Path) -> str | None:
    xml_names = [
        "word/document.xml",
        "word/footnotes.xml",
        "word/endnotes.xml",
        "word/comments.xml",
    ]
    try:
        with zipfile.ZipFile(path) as zf:
            chunks = []
            for name in xml_names:
                if name in zf.namelist():
                    text = xml_paragraph_text(zf.read(name))
                    if text:
                        chunks.append(text)
            return "\n\n".join(chunks) if chunks else None
    except (zipfile.BadZipFile, OSError):
        return None


def slide_sort_key(name: str) -> tuple[int, str]:
    match = re.search(r"slide(\d+)\.xml$", name)
    return (int(match.group(1)) if match else 0, name)


def extract_pptx_text(path: Path) -> str | None:
    try:
        with zipfile.ZipFile(path) as zf:
            slide_names = sorted(
                [n for n in zf.namelist() if re.search(r"ppt/slides/slide\d+\.xml$", n)],
                key=slide_sort_key,
            )
            chunks = []
            for number, name in enumerate(slide_names, start=1):
                text = xml_paragraph_text(zf.read(name))
                if text:
                    chunks.append(f"## Slide {number}\n{text}")
            return "\n\n".join(chunks) if chunks else None
    except (zipfile.BadZipFile, OSError):
        return None


def extract_shared_strings(zf: zipfile.ZipFile) -> list[str]:
    if "xl/sharedStrings.xml" not in zf.namelist():
        return []
    try:
        root = ET.fromstring(zf.read("xl/sharedStrings.xml"))
    except ET.ParseError:
        return []
    values: list[str] = []
    for item in root.iter():
        if local_name(item.tag) != "si":
            continue
        parts = [node.text for node in item.iter() if local_name(node.tag) == "t" and node.text]
        values.append("".join(parts))
    return values


def extract_xlsx_text(path: Path) -> str | None:
    try:
        with zipfile.ZipFile(path) as zf:
            shared = extract_shared_strings(zf)
            sheet_names = sorted(
                [n for n in zf.namelist() if re.search(r"xl/worksheets/sheet\d+\.xml$", n)]
            )
            sections: list[str] = []
            for sheet_index, name in enumerate(sheet_names, start=1):
                try:
                    root = ET.fromstring(zf.read(name))
                except ET.ParseError:
                    continue
                rows: list[str] = []
                for row in root.iter():
                    if local_name(row.tag) != "row":
                        continue
                    cells: list[str] = []
                    for cell in row:
                        if local_name(cell.tag) != "c":
                            continue
                        cell_type = cell.attrib.get("t")
                        value = ""
                        for child in cell:
                            child_name = local_name(child.tag)
                            if child_name == "v" and child.text:
                                raw = child.text
                                if cell_type == "s":
                                    try:
                                        value = shared[int(raw)]
                                    except (ValueError, IndexError):
                                        value = raw
                                else:
                                    value = raw
                            elif child_name == "is":
                                parts = [
                                    node.text
                                    for node in child.iter()
                                    if local_name(node.tag) == "t" and node.text
                                ]
                                value = "".join(parts)
                        cells.append(value)
                    if any(cells):
                        rows.append(" | ".join(cells))
                if rows:
                    sections.append(f"## Sheet {sheet_index}\n" + "\n".join(rows))
            return "\n\n".join(sections) if sections else None
    except (zipfile.BadZipFile, OSError):
        return None


def html_to_text(data: str) -> str:
    parser = SimpleHTMLTextExtractor()
    parser.feed(data)
    return parser.text()


def extract_epub_text(path: Path) -> str | None:
    try:
        with zipfile.ZipFile(path) as zf:
            names = [
                n
                for n in zf.namelist()
                if n.lower().endswith((".xhtml", ".html", ".htm"))
                and not Path(n).name.startswith(".")
            ]
            chunks = []
            for name in sorted(names):
                data = zf.read(name).decode("utf-8", errors="replace")
                text = html_to_text(data)
                if text:
                    chunks.append(text)
            return "\n\n".join(chunks) if chunks else None
    except (zipfile.BadZipFile, OSError):
        return None


def extract_pdf_text(path: Path) -> str | None:
    pdftotext = shutil.which("pdftotext")
    if pdftotext:
        proc = run_command([pdftotext, "-enc", "UTF-8", "-layout", str(path), "-"], timeout=240)
        if proc and proc.returncode == 0 and proc.stdout.strip():
            return proc.stdout
    try:
        from pypdf import PdfReader  # type: ignore

        reader = PdfReader(str(path))
        if reader.is_encrypted:
            return None
        pages = []
        for page in reader.pages:
            pages.append(page.extract_text() or "")
        text = "\n\n".join(pages).strip()
        return text or None
    except Exception:
        return None


def pdf_is_encrypted(path: Path) -> bool:
    pdfinfo = shutil.which("pdfinfo")
    if pdfinfo:
        proc = run_command([pdfinfo, str(path)], timeout=30)
        if proc and "Encrypted:" in proc.stdout:
            return bool(re.search(r"Encrypted:\s+yes", proc.stdout, re.IGNORECASE))
    try:
        from pypdf import PdfReader  # type: ignore

        return bool(PdfReader(str(path)).is_encrypted)
    except Exception:
        return False


def extract_with_textutil(path: Path) -> str | None:
    textutil = shutil.which("textutil")
    if not textutil:
        return None
    proc = run_command([textutil, "-convert", "txt", "-stdout", str(path)], timeout=120)
    if proc and proc.returncode == 0 and proc.stdout.strip():
        return proc.stdout
    return None


def text_for_path(path: Path) -> tuple[str | None, str]:
    ext = path.suffix.lower()
    if ext in {".txt", ".md", ".markdown", ".csv", ".tsv", ".json", ".jsonl", ".yaml", ".yml", ".xml", ".log"}:
        text = read_text_file(path)
        return text, "read as text"
    if ext in {".html", ".htm"}:
        raw = read_text_file(path)
        return (html_to_text(raw), "converted HTML to text") if raw is not None else (None, "")
    if ext == ".docx":
        return extract_docx_text(path), "extracted DOCX text"
    if ext == ".pptx":
        return extract_pptx_text(path), "extracted PPTX text"
    if ext == ".xlsx":
        return extract_xlsx_text(path), "converted XLSX workbook to text"
    if ext == ".epub":
        return extract_epub_text(path), "extracted ePub text"
    if ext == ".pdf":
        return extract_pdf_text(path), "extracted PDF text"
    if ext in TEXTUTIL_EXTS:
        return extract_with_textutil(path), "converted with textutil"
    text = read_text_file(path)
    return (text, "read as plain text") if text and wordish_count(text) > 5 else (None, "")


def within_limits(path: Path, max_bytes: int, words: int | None, max_words: int) -> bool:
    if path.stat().st_size > max_bytes:
        return False
    if words is not None and words > max_words:
        return False
    return True


def copy_ready_file(
    path: Path,
    output_dir: Path,
    index: int,
    max_bytes: int,
    words: int,
    action: str,
    dry_run: bool,
    lowercase_ext: bool,
) -> PreparedFile:
    ext = path.suffix.lower() if lowercase_ext else path.suffix
    if path.suffix.lower() in MARKDOWN_ALIASES:
        ext = ".md"
    out = output_dir / safe_output_name(index, path, ext=ext)
    if not dry_run:
        shutil.copy2(path, out)
    return PreparedFile(
        original_path=str(path),
        output_path=str(out),
        status="ready",
        action=action,
        original_size=path.stat().st_size,
        output_size=path.stat().st_size if dry_run else out.stat().st_size,
        word_count=words,
        notes=[] if path.stat().st_size <= max_bytes else ["near size limit"],
    )


def split_text_units(text: str, max_words: int, max_bytes: int) -> list[str]:
    paragraphs = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
    chunks: list[str] = []
    current: list[str] = []
    current_words = 0
    current_bytes = 0
    target_words = max(1_000, max_words - 1_000)
    target_bytes = max(32_000, max_bytes - 64_000)

    def flush() -> None:
        nonlocal current, current_words, current_bytes
        if current:
            chunks.append("\n\n".join(current).strip())
            current = []
            current_words = 0
            current_bytes = 0

    for paragraph in paragraphs:
        p_words = wordish_count(paragraph)
        p_bytes = bytes_len(paragraph)
        if p_words > target_words or p_bytes > target_bytes:
            flush()
            step = max(10_000, int(target_bytes * 0.75))
            start = 0
            while start < len(paragraph):
                piece = paragraph[start : start + step]
                while bytes_len(piece) > target_bytes and len(piece) > 1:
                    piece = piece[: int(len(piece) * 0.8)]
                chunks.append(piece.strip())
                start += len(piece)
            continue
        if current and (current_words + p_words > target_words or current_bytes + p_bytes > target_bytes):
            flush()
        current.append(paragraph)
        current_words += p_words
        current_bytes += p_bytes
    flush()
    return chunks or [text]


def write_text_sources(
    path: Path,
    text: str,
    output_dir: Path,
    index: int,
    max_words: int,
    max_bytes: int,
    action: str,
    dry_run: bool,
) -> list[PreparedFile]:
    chunks = split_text_units(text, max_words=max_words, max_bytes=max_bytes)
    total = len(chunks)
    prepared: list[PreparedFile] = []
    for part, chunk in enumerate(chunks, start=1):
        suffix = f"-part{part:03d}" if total > 1 else ""
        out = output_dir / safe_output_name(index, path, ext=".md", suffix=suffix)
        header = textwrap.dedent(
            f"""\
            # {path.stem}

            Original file: `{path}`
            Prepared for NotebookLM: {dt.datetime.now().isoformat(timespec="seconds")}
            Part: {part} of {total}

            ---

            """
        )
        content = header + chunk.strip() + "\n"
        if not dry_run:
            out.write_text(content, encoding="utf-8")
        prepared.append(
            PreparedFile(
                original_path=str(path),
                output_path=str(out),
                status="ready",
                action=action if total == 1 else f"{action}; split into {total} parts",
                original_size=path.stat().st_size,
                output_size=bytes_len(content) if dry_run else out.stat().st_size,
                word_count=wordish_count(content),
                notes=[],
            )
        )
    return prepared


def prepare_image(
    path: Path,
    output_dir: Path,
    index: int,
    max_bytes: int,
    dry_run: bool,
    lowercase_ext: bool,
) -> list[PreparedFile]:
    ext = path.suffix.lower()
    size = path.stat().st_size
    if ext in IMAGE_EXTS and size <= max_bytes:
        return [
            copy_ready_file(
                path,
                output_dir,
                index,
                max_bytes,
                0,
                "copied supported image",
                dry_run,
                lowercase_ext,
            )
        ]
    sips = shutil.which("sips")
    if not sips:
        return [
            PreparedFile(
                original_path=str(path),
                status="skipped",
                action="image conversion needed but sips is unavailable",
                original_size=size,
                notes=["install/use an image converter or export manually below the size limit"],
            )
        ]
    out = output_dir / safe_output_name(index, path, ext=".jpg", suffix="-compressed")
    if not dry_run:
        converted = False
        for width, quality in ((2400, 75), (1800, 70), (1400, 65), (1000, 60)):
            proc = run_command(
                [
                    sips,
                    "-s",
                    "format",
                    "jpeg",
                    "-s",
                    "formatOptions",
                    str(quality),
                    "--resampleWidth",
                    str(width),
                    str(path),
                    "--out",
                    str(out),
                ],
                timeout=120,
            )
            if proc and proc.returncode == 0 and out.exists() and out.stat().st_size <= max_bytes:
                converted = True
                break
        if not converted:
            return [
                PreparedFile(
                    original_path=str(path),
                    status="skipped",
                    action="image compression failed",
                    original_size=size,
                    output_path=str(out) if out.exists() else "",
                    output_size=out.stat().st_size if out.exists() else 0,
                    notes=["manual compression may be required"],
                )
            ]
    return [
        PreparedFile(
            original_path=str(path),
            output_path=str(out),
            status="ready",
            action="converted/compressed image to JPEG",
            original_size=size,
            output_size=min(size, max_bytes) if dry_run else out.stat().st_size,
            notes=[],
        )
    ]


def prepare_audio_or_video(
    path: Path,
    output_dir: Path,
    index: int,
    max_bytes: int,
    dry_run: bool,
    lowercase_ext: bool,
) -> list[PreparedFile]:
    ext = path.suffix.lower()
    size = path.stat().st_size
    if ext in AUDIO_EXTS and size <= max_bytes:
        return [
            copy_ready_file(
                path,
                output_dir,
                index,
                max_bytes,
                0,
                "copied supported audio/media file",
                dry_run,
                lowercase_ext,
            )
        ]
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        return [
            PreparedFile(
                original_path=str(path),
                status="skipped",
                action="media compression/extraction needed but ffmpeg is unavailable",
                original_size=size,
                notes=["install ffmpeg or export audio manually as MP3 below the size limit"],
            )
        ]
    out = output_dir / safe_output_name(index, path, ext=".mp3", suffix="-audio")
    if not dry_run:
        converted = False
        for bitrate in ("64k", "48k", "32k"):
            proc = run_command(
                [
                    ffmpeg,
                    "-y",
                    "-i",
                    str(path),
                    "-vn",
                    "-ac",
                    "1",
                    "-ar",
                    "16000",
                    "-b:a",
                    bitrate,
                    str(out),
                ],
                timeout=900,
            )
            if proc and proc.returncode == 0 and out.exists() and out.stat().st_size <= max_bytes:
                converted = True
                break
        if not converted:
            return [
                PreparedFile(
                    original_path=str(path),
                    status="skipped",
                    action="media compression failed",
                    original_size=size,
                    output_path=str(out) if out.exists() else "",
                    output_size=out.stat().st_size if out.exists() else 0,
                    notes=["manual audio extraction/compression may be required"],
                )
            ]
    return [
        PreparedFile(
            original_path=str(path),
            output_path=str(out),
            status="ready",
            action="extracted/compressed audio to MP3",
            original_size=size,
            output_size=min(size, max_bytes) if dry_run else out.stat().st_size,
            notes=[],
        )
    ]


def prepare_regular_file(
    path: Path,
    output_dir: Path,
    index: int,
    max_bytes: int,
    max_words: int,
    dry_run: bool,
    lowercase_ext: bool,
) -> list[PreparedFile]:
    ext = path.suffix.lower()
    size = path.stat().st_size

    if ext in IMAGE_EXTS:
        return prepare_image(path, output_dir, index, max_bytes, dry_run, lowercase_ext)
    if ext in AUDIO_EXTS or ext in VIDEO_EXTS:
        return prepare_audio_or_video(path, output_dir, index, max_bytes, dry_run, lowercase_ext)
    if ext == ".pdf" and pdf_is_encrypted(path):
        return [
            PreparedFile(
                original_path=str(path),
                status="skipped",
                action="copy-protected or encrypted PDF",
                original_size=size,
                notes=["NotebookLM cannot import copy-protected PDFs; export or OCR an unlocked copy"],
            )
        ]

    text, text_action = text_for_path(path)
    words = wordish_count(text) if text else 0

    if ext in DIRECT_UPLOAD_EXTS or ext in MARKDOWN_ALIASES:
        if within_limits(path, max_bytes, words if text else None, max_words):
            action = "copied supported file"
            if ext in MARKDOWN_ALIASES:
                action = "renamed Markdown file to .md"
            return [copy_ready_file(path, output_dir, index, max_bytes, words, action, dry_run, lowercase_ext)]
        if text:
            return write_text_sources(
                path,
                text,
                output_dir,
                index,
                max_words,
                max_bytes,
                f"{text_action}; converted oversized source to Markdown",
                dry_run,
            )
        return [
            PreparedFile(
                original_path=str(path),
                status="skipped",
                action="supported file exceeds limit but text extraction failed",
                original_size=size,
                notes=["manual split/compression required"],
            )
        ]

    if ext == ".xlsx" and text:
        return write_text_sources(
            path,
            text,
            output_dir,
            index,
            max_words,
            max_bytes,
            "converted XLSX workbook to Markdown",
            dry_run,
        )

    if ext in TEXT_EXTS or ext in TEXTUTIL_EXTS or text:
        if text:
            return write_text_sources(
                path,
                text,
                output_dir,
                index,
                max_words,
                max_bytes,
                text_action or "converted unsupported text-like file to Markdown",
                dry_run,
            )

    return [
        PreparedFile(
            original_path=str(path),
            status="skipped",
            action="unsupported file type",
            original_size=size,
            notes=["export manually to PDF, DOCX, TXT, MD, CSV, PPTX, ePub, image, or audio"],
        )
    ]


def bundle_text_uploads(
    ready_files: list[PreparedFile],
    output_root: Path,
    max_sources: int,
    max_words: int,
    max_bytes: int,
    dry_run: bool,
) -> tuple[list[str], list[str]]:
    upload_paths = [item.output_path for item in ready_files if item.status == "ready" and item.output_path]
    if len(upload_paths) <= max_sources:
        return upload_paths, []

    text_items = [
        item
        for item in ready_files
        if item.status == "ready"
        and item.output_path
        and Path(item.output_path).suffix.lower() in {".md", ".txt", ".csv"}
    ]
    binary_items = [
        item
        for item in ready_files
        if item.status == "ready"
        and item.output_path
        and Path(item.output_path).suffix.lower() not in {".md", ".txt", ".csv"}
    ]
    available_slots = max_sources - len(binary_items)
    notes: list[str] = []
    if available_slots <= 0 or len(text_items) <= available_slots:
        notes.append(
            f"Prepared {len(upload_paths)} sources, above max_sources={max_sources}; upload in batches or create multiple notebooks."
        )
        return upload_paths, notes

    bundle_dir = output_root / "sources" / "_bundled"
    if not dry_run:
        bundle_dir.mkdir(parents=True, exist_ok=True)

    bundles: list[str] = []
    current_parts: list[str] = []
    current_words = 0
    current_bytes = 0
    bundle_index = 1

    def flush() -> None:
        nonlocal current_parts, current_words, current_bytes, bundle_index
        if not current_parts:
            return
        title = f"NotebookLM bundled text sources {bundle_index:03d}"
        content = "# " + title + "\n\n" + "\n\n---\n\n".join(current_parts).strip() + "\n"
        out = bundle_dir / f"bundle-{bundle_index:03d}.md"
        if not dry_run:
            out.write_text(content, encoding="utf-8")
        bundles.append(str(out))
        bundle_index += 1
        current_parts = []
        current_words = 0
        current_bytes = 0

    for item in text_items:
        path = Path(item.output_path)
        try:
            text = path.read_text(encoding="utf-8") if not dry_run else ""
        except UnicodeDecodeError:
            text = path.read_text(encoding="utf-8", errors="replace")
        if dry_run:
            text = f"# {Path(item.original_path).name}\n\nDry-run placeholder."
        part = f"## {Path(item.original_path).name}\n\nOriginal file: `{item.original_path}`\n\n{text.strip()}\n"
        p_words = wordish_count(part)
        p_bytes = bytes_len(part)
        if current_parts and (current_words + p_words > max_words or current_bytes + p_bytes > max_bytes):
            flush()
        if p_words > max_words or p_bytes > max_bytes:
            subchunks = split_text_units(part, max_words=max_words, max_bytes=max_bytes)
            for subchunk in subchunks:
                if current_parts:
                    flush()
                current_parts.append(subchunk)
                current_words = wordish_count(subchunk)
                current_bytes = bytes_len(subchunk)
                flush()
            continue
        current_parts.append(part)
        current_words += p_words
        current_bytes += p_bytes
    flush()

    active_uploads = [item.output_path for item in binary_items] + bundles
    if len(active_uploads) <= max_sources:
        notes.append(
            f"Consolidated {len(text_items)} text uploads into {len(bundles)} Markdown bundles to fit max_sources={max_sources}."
        )
        notes.append("Upload bundled files instead of individual text/Markdown/CSV files.")
        return active_uploads, notes

    notes.append(
        f"Even after bundling text sources, {len(active_uploads)} uploads remain above max_sources={max_sources}; create multiple notebooks or reduce scope."
    )
    return active_uploads, notes


def write_manifests(
    output_root: Path,
    results: list[PreparedFile],
    active_uploads: list[str],
    source_root: Path,
    notebook_title: str,
    max_sources: int,
    notes: list[str],
    dry_run: bool,
) -> None:
    manifest_json = output_root / "notebooklm_upload_manifest.json"
    manifest_csv = output_root / "notebooklm_upload_manifest.csv"
    upload_order = output_root / "upload_order.txt"
    summary = output_root / "import_summary.md"
    batches_dir = output_root / "batches"
    if not dry_run:
        batches_dir.mkdir(exist_ok=True)

    payload = {
        "notebook_title": notebook_title,
        "source_folder": str(source_root),
        "prepared_at": dt.datetime.now().isoformat(timespec="seconds"),
        "active_upload_count": len(active_uploads),
        "files": [item.__dict__ for item in results],
        "active_uploads": active_uploads,
        "notes": notes,
    }
    if not dry_run:
        manifest_json.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        with manifest_csv.open("w", encoding="utf-8", newline="") as fh:
            writer = csv.DictWriter(
                fh,
                fieldnames=[
                    "status",
                    "action",
                    "original_path",
                    "output_path",
                    "original_size",
                    "output_size",
                    "word_count",
                    "notes",
                ],
            )
            writer.writeheader()
            for item in results:
                row = item.__dict__.copy()
                row["notes"] = "; ".join(item.notes)
                writer.writerow(row)
        upload_order.write_text("\n".join(active_uploads) + ("\n" if active_uploads else ""), encoding="utf-8")

        for batch_index in range(0, len(active_uploads), max_sources):
            batch_no = batch_index // max_sources + 1
            batch = active_uploads[batch_index : batch_index + max_sources]
            (batches_dir / f"batch-{batch_no:02d}_upload_order.txt").write_text(
                "\n".join(batch) + "\n", encoding="utf-8"
            )

        ready = len([r for r in results if r.status == "ready"])
        skipped = len([r for r in results if r.status != "ready"])
        lines = [
            f"# NotebookLM import summary: {notebook_title}",
            "",
            f"- Source folder: `{source_root}`",
            f"- Prepared output: `{output_root}`",
            f"- Ready prepared files: {ready}",
            f"- Active uploads listed in upload_order.txt: {len(active_uploads)}",
            f"- Skipped/problem files: {skipped}",
            f"- Max sources per notebook configured: {max_sources}",
            "",
        ]
        if notes:
            lines.extend(["## Notes", ""])
            lines.extend([f"- {note}" for note in notes])
            lines.append("")
        if skipped:
            lines.extend(["## Skipped or Problem Files", ""])
            for item in results:
                if item.status != "ready":
                    note = "; ".join(item.notes) if item.notes else item.action
                    lines.append(f"- `{item.original_path}`: {item.action}. {note}")
            lines.append("")
        lines.extend(
            [
                "## Next Step",
                "",
                "Create the NotebookLM notebook, then upload only the files listed in `upload_order.txt`.",
            ]
        )
        summary.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> int:
    args = parse_args()
    source_root = Path(args.source_folder).expanduser().resolve()
    if not source_root.exists() or not source_root.is_dir():
        print(f"Source folder does not exist or is not a directory: {source_root}", file=sys.stderr)
        return 2

    notebook_title = args.notebook_title or source_root.name
    max_bytes = int(args.max_mb * 1024 * 1024)
    if args.output_dir:
        output_root = Path(args.output_dir).expanduser().resolve()
    else:
        output_root = source_root / "_notebooklm_ready" / f"{now_stamp()}-{slugify(notebook_title, 'notebook')}"
    sources_dir = output_root / "sources"
    if not args.dry_run:
        sources_dir.mkdir(parents=True, exist_ok=True)

    files = sorted(iter_source_files(source_root, include_hidden=args.include_hidden))
    results: list[PreparedFile] = []
    for index, path in enumerate(files, start=1):
        try:
            results.extend(
                prepare_regular_file(
                    path=path,
                    output_dir=sources_dir,
                    index=index,
                    max_bytes=max_bytes,
                    max_words=args.max_words,
                    dry_run=args.dry_run,
                    lowercase_ext=args.lowercase_ext,
                )
            )
        except Exception as exc:  # keep batch prep moving and report the failure
            results.append(
                PreparedFile(
                    original_path=str(path),
                    status="skipped",
                    action="unexpected preparation error",
                    original_size=path.stat().st_size if path.exists() else 0,
                    notes=[repr(exc)],
                )
            )

    ready_files = [item for item in results if item.status == "ready" and item.output_path]
    active_uploads, bundle_notes = bundle_text_uploads(
        ready_files=ready_files,
        output_root=output_root,
        max_sources=args.max_sources,
        max_words=args.max_words,
        max_bytes=max_bytes,
        dry_run=args.dry_run,
    )
    notes = bundle_notes[:]
    skipped_count = len([r for r in results if r.status != "ready"])
    if skipped_count:
        notes.append(f"{skipped_count} files were skipped or need manual handling; see manifest.")
    if not active_uploads:
        notes.append("No upload-ready sources were created.")

    write_manifests(
        output_root=output_root,
        results=results,
        active_uploads=active_uploads,
        source_root=source_root,
        notebook_title=notebook_title,
        max_sources=args.max_sources,
        notes=notes,
        dry_run=args.dry_run,
    )

    print(f"Prepared output: {output_root}")
    print(f"Active uploads: {len(active_uploads)}")
    print(f"Manifest: {output_root / 'notebooklm_upload_manifest.csv'}")
    print(f"Upload order: {output_root / 'upload_order.txt'}")
    if notes:
        print("Notes:")
        for note in notes:
            print(f"- {note}")
    return 0 if active_uploads else 1


if __name__ == "__main__":
    raise SystemExit(main())
