"""Turn client material into knowledge passages.

  documents   PDF (pypdf / PyPDF2 / pdfplumber), Word .docx (python-docx), .txt .md .csv .json .html
  website     the given page plus a few same-site links (default 6 pages)
  schema      tables and columns of a connector, with masked example values
  KPIs        stored as definitions and as a searchable passage
"""
from __future__ import annotations

import io
import json
import re
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urljoin, urlparse

MAX_UPLOAD_BYTES = 25 * 1024 * 1024
MAX_PAGES = 6


class IngestError(Exception):
    pass


# --------------------------------------------------------------- documents
def text_from_upload(filename: str, data: bytes) -> str:
    if len(data) > MAX_UPLOAD_BYTES:
        raise IngestError("file is larger than 25 MB")
    name = filename.lower()
    if name.endswith(".pdf"):
        return _pdf_text(data)
    if name.endswith(".docx"):
        try:
            import docx  # python-docx
        except ImportError:
            raise IngestError("reading Word files needs python-docx: pip install python-docx")
        doc = docx.Document(io.BytesIO(data))
        parts = [p.text for p in doc.paragraphs if p.text.strip()]
        for table in doc.tables:
            for row in table.rows:
                parts.append(" | ".join(c.text.strip() for c in row.cells))
        return "\n\n".join(parts)
    if name.endswith((".html", ".htm")):
        return html_to_text(data.decode("utf-8", "replace"))[0]
    if name.endswith((".txt", ".md", ".csv", ".json", ".sql", ".yaml", ".yml")):
        return data.decode("utf-8", "replace")
    raise IngestError("supported files: PDF, Word (.docx), text, markdown, CSV, JSON, HTML")


def _pdf_text(data: bytes) -> str:
    for module in ("pypdf", "PyPDF2"):
        try:
            lib = __import__(module)
            reader = lib.PdfReader(io.BytesIO(data))
            return "\n\n".join((page.extract_text() or "") for page in reader.pages)
        except ImportError:
            continue
    try:
        import pdfplumber

        with pdfplumber.open(io.BytesIO(data)) as pdf:
            return "\n\n".join((p.extract_text() or "") for p in pdf.pages)
    except ImportError:
        raise IngestError("reading PDFs needs pypdf: pip install pypdf")


# ----------------------------------------------------------------- website
def html_to_text(html: str) -> Tuple[str, str]:
    """(text, title)"""
    try:
        from bs4 import BeautifulSoup

        soup = BeautifulSoup(html, "html.parser")
        for tag in soup(["script", "style", "noscript", "svg", "nav", "footer", "form"]):
            tag.decompose()
        title = (soup.title.string or "").strip() if soup.title else ""
        text = soup.get_text("\n")
    except ImportError:
        title_m = re.search(r"<title[^>]*>(.*?)</title>", html, re.I | re.S)
        title = title_m.group(1).strip() if title_m else ""
        html = re.sub(r"<(script|style|noscript)[^>]*>.*?</\1>", " ", html, flags=re.I | re.S)
        text = re.sub(r"<[^>]+>", "\n", html)
    lines = [re.sub(r"\s+", " ", l).strip() for l in text.splitlines()]
    text = "\n".join(l for l in lines if len(l) > 2)
    return re.sub(r"\n{3,}", "\n\n", text), title


def fetch_site(url: str, max_pages: int = MAX_PAGES) -> List[Dict[str, str]]:
    """The page at `url` plus up to max_pages-1 same-site pages it links to."""
    import httpx

    if not re.match(r"^https?://", url):
        url = "https://" + url
    host = urlparse(url).netloc
    if not host or host in ("localhost", "127.0.0.1") or host.startswith(("10.", "192.168.", "169.254.")):
        raise IngestError("give a public website address")
    seen, queue, pages = set(), [url], []
    with httpx.Client(timeout=20, follow_redirects=True,
                      headers={"User-Agent": "AIBridge-Knowledge/1.0"}) as client:
        while queue and len(pages) < max_pages:
            current = queue.pop(0).split("#")[0]
            if current in seen:
                continue
            seen.add(current)
            try:
                resp = client.get(current)
            except httpx.HTTPError:
                continue
            if resp.status_code >= 400 or "text/html" not in resp.headers.get("content-type", ""):
                continue
            text, title = html_to_text(resp.text)
            if len(text) > 200:
                pages.append({"url": current, "title": title or current, "text": text})
            for href in re.findall(r'href=["\']([^"\'#]+)', resp.text):
                link = urljoin(current, href)
                if urlparse(link).netloc == host and link not in seen and not re.search(
                        r"\.(pdf|jpg|jpeg|png|gif|svg|zip|css|js)$|/(login|signin|cart|account)", link, re.I):
                    queue.append(link)
    if not pages:
        raise IngestError("couldn't read any page from that site")
    return pages


# ------------------------------------------------------------------ schema
def schema_text(connector_id: str) -> Tuple[str, str]:
    """(title, text) describing a connector's tables, with sensitive example values masked."""
    from privacy import mask_rows
    from privacy.sampler import connector_record, sample_tables

    c = connector_record(connector_id)
    samples = sample_tables(c)
    parts = [f"Data source '{c['name']}' ({c.get('connector_type')}), schema {c.get('source_schema') or 'default'}."]
    for table, cols in samples.items():
        lines = [f"Table {table}:"]
        for col, values in cols.items():
            non_null = [v for v in values if v is not None]
            distinct = list(dict.fromkeys(str(v) for v in non_null))
            masked = [r[0] for r in mask_rows([col], [[v] for v in distinct[:4]], audience="ai")]
            kind = "categories" if 0 < len(distinct) <= 12 else "examples"
            lines.append(f"- {col}: {kind} {', '.join(str(m) for m in masked[:4])}"
                         + (f" (and {len(distinct) - 4} more)" if kind == "categories" and len(distinct) > 4 else ""))
        parts.append("\n".join(lines))
    return f"Schema: {c['name']}", "\n\n".join(parts)
