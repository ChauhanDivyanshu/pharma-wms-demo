import hashlib
import io
import re
from pathlib import Path
from typing import Any

import fitz
from PIL import Image
import pytesseract


PARSER_VERSION = "delivery-challan-2"
MAX_UPLOAD_BYTES = 20 * 1024 * 1024
MAX_PAGES = 40
UPLOAD_DIRECTORY = Path(__file__).resolve().parents[2] / "data" / "outbound_uploads"

_DATE_PATTERN = re.compile(r"\b(\d{1,2}[/-]\d{1,2}[/-]\d{2,4}|\d{4}-\d{2}-\d{2})\b")
_EXPIRY_PATTERN = re.compile(r"\b(0?[1-9]|1[0-2])[/\-](\d{2,4})\b")
_INTEGER_PATTERN = re.compile(r"^\d{1,9}$")
_HEADER_PATTERN = re.compile(
    r"^(?:s\.?\s*n\.?\s*o?\.?|serial|product(?:\s+name)?|description|batch|expiry|exp\.?|qty|quantity|"
    r"carton|total|grand\s+total|page\s+\d+|terms|signature|authorized)",
    re.IGNORECASE,
)
_TABLE_HEADER_PATTERN = re.compile(r"^(?:s\.?\s*n\.?\s*o?\.?|serial)(?:\s|$)", re.IGNORECASE)
_TABLE_END_PATTERN = re.compile(
    r"^(?:total\b|grand\s+total\b|transport\b|terms\b|signature\b|authorized\b|page\s+\d+\b)",
    re.IGNORECASE,
)
_PACK_PATTERN = re.compile(
    r"^\d+\s*(?:[xX×]\s*\d+|(?:ml|l|gm|mg|mcg|g|tab(?:let)?s?|caps?|vials?)\b)",
    re.IGNORECASE,
)


def _normalize_date(value: str) -> str | None:
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        return value
    parts = re.split(r"[/-]", value)
    if len(parts) != 3:
        return None
    day, month, year = parts
    if len(year) == 2:
        year = f"20{year}"
    try:
        return f"{int(year):04d}-{int(month):02d}-{int(day):02d}"
    except ValueError:
        return None


def _read_pages(data: bytes, filename: str) -> list[tuple[int, str]]:
    extension = Path(filename).suffix.lower()
    if extension == ".pdf":
        try:
            document = fitz.open(stream=data, filetype="pdf")
        except Exception as exc:
            raise ValueError("The PDF could not be opened; check that it is not corrupt or encrypted.") from exc
        if document.is_encrypted:
            raise ValueError("Encrypted PDFs are not supported. Upload an unlocked copy.")
        if not document.page_count or document.page_count > MAX_PAGES:
            raise ValueError(f"PDF must contain between 1 and {MAX_PAGES} pages.")
        pages = []
        for index, page in enumerate(document):
            text = page.get_text("text").strip()
            if not text:
                try:
                    image = Image.open(io.BytesIO(page.get_pixmap(matrix=fitz.Matrix(2, 2)).tobytes("png")))
                    text = pytesseract.image_to_string(image)
                except pytesseract.TesseractNotFoundError as exc:
                    raise RuntimeError("Scanned PDF requires local Tesseract OCR. Install Tesseract or use a searchable PDF.") from exc
            pages.append((index + 1, text))
        return pages
    if extension in {".png", ".jpg", ".jpeg"}:
        try:
            image = Image.open(io.BytesIO(data))
        except Exception as exc:
            raise ValueError("The image could not be opened; check that it is not corrupt.") from exc
        try:
            return [(1, pytesseract.image_to_string(image))]
        except pytesseract.TesseractNotFoundError as exc:
            raise RuntimeError("Image OCR requires local Tesseract. Install Tesseract or upload a searchable PDF.") from exc
    raise ValueError("Upload a PDF, PNG or JPEG delivery challan.")


def _parse_rows(pages: list[tuple[int, str]]) -> tuple[list[dict[str, Any]], list[str]]:
    rows: list[dict[str, Any]] = []
    warnings: list[str] = []
    current: dict[str, Any] | None = None

    def finish() -> None:
        nonlocal current
        if current is None:
            return
        tokens = current.pop("_tokens")
        joined = " ".join(tokens)
        if _HEADER_PATTERN.match(joined.strip()) or not joined.strip():
            current = None
            return
        expiry_matches = list(_EXPIRY_PATTERN.finditer(joined))
        if expiry_matches:
            # MARG challans place manufacturing month/year before expiry month/year.
            date_match = expiry_matches[-1]
            before_expiry = joined[:date_match.start()].strip(" .:-")
            after_expiry = joined[date_match.end():].strip(" .:-")
            before_tokens = before_expiry.split()
            batch_index = next(
                (
                    index for index in range(len(before_tokens) - 1, -1, -1)
                    if re.fullmatch(r"[A-Za-z0-9./_-]+", before_tokens[index])
                    and (
                        (re.search(r"[A-Za-z]", before_tokens[index]) and re.search(r"\d", before_tokens[index]))
                        or re.fullmatch(r"\d{4,12}", before_tokens[index])
                    )
                ),
                None,
            )
            batch = before_tokens[batch_index] if batch_index is not None else ""
            # The invoice layout prints quantity before manufacturer, pack and product;
            # the packing-slip layout prints it just after expiry.
            quantity = None
            first_value = tokens[0].strip(" .:-") if tokens else ""
            if _INTEGER_PATTERN.fullmatch(first_value):
                quantity = int(first_value)
            if quantity is None:
                quantity_match = re.match(r"^(\d{1,9})(?:\s|$)", after_expiry)
                quantity = int(quantity_match.group(1)) if quantity_match else None

            batch_line_index = next(
                (
                    index for index, token in enumerate(tokens)
                    if batch and batch in token.split()
                ),
                None,
            )
            pack_index = next(
                (
                    index for index, token in enumerate(tokens)
                    if _PACK_PATTERN.match(token.strip(" .:-"))
                ),
                None,
            )
            product_name = ""
            if pack_index is not None and batch_line_index is not None and pack_index < batch_line_index:
                product_name = next(
                    (
                        token.strip(" .:-")
                        for token in tokens[pack_index + 1:batch_line_index]
                        if token.strip(" .:-")
                        and not _HEADER_PATTERN.match(token.strip())
                        and not _EXPIRY_PATTERN.fullmatch(token.strip())
                        and not _INTEGER_PATTERN.fullmatch(token.strip(" .:-"))
                    ),
                    "",
                )
            if not product_name:
                product_tokens = before_tokens[:batch_index] if batch_index is not None else before_tokens
                product_name = " ".join(product_tokens).strip(" .:-")
            serial = current["serial"]
            if product_name and (quantity is not None or batch):
                rows.append({
                    "serial": serial,
                    "product_name": product_name,
                    "product_code": "",
                    "pack": "",
                    "batch_constraint": batch or None,
                    "expiry": date_match.group(0),
                    "quantity": quantity,
                    "source_page": current["page"],
                    "source_text": joined[:500],
                    "review_status": "REVIEW_REQUIRED",
                })
                if quantity is None:
                    warnings.append(f"Line {serial}: quantity could not be read reliably.")
            else:
                warnings.append(f"Line {serial}: product, batch or quantity needs manual review.")
        else:
            warnings.append(f"Line {current['serial']}: no expiry value found; review the row manually.")
        current = None

    for page_number, text in pages:
        table_started = False
        for raw_line in text.splitlines():
            line = re.sub(r"\s+", " ", raw_line.replace("\xa0", " ")).strip()
            if not line:
                continue
            if _TABLE_HEADER_PATTERN.match(line):
                table_started = True
                continue
            if current is not None and _TABLE_END_PATTERN.match(line):
                finish()
                table_started = False
                continue
            if re.match(r"^(?:product|description|batch|expiry|exp\.?|qty|quantity|carton)\b", line, re.I):
                continue
            row_marker = re.match(r"^(\d{1,3})[.)]\s*$", line)
            if row_marker and table_started:
                finish()
                current = {
                    "serial": int(row_marker.group(1)),
                    "page": page_number,
                    "_tokens": [],
                }
                continue
            serial_match = re.match(r"^(\d{1,3})[.)]?\s+(.+)$", line)
            if serial_match:
                finish()
                current = {
                    "serial": int(serial_match.group(1)),
                    "page": page_number,
                    "_tokens": [serial_match.group(2)],
                }
            elif current is not None:
                current["_tokens"].append(line)
        finish()

    if not rows:
        warnings.append("No complete product rows were recognized. Enter or correct the lines manually before saving.")
    if rows:
        warnings.insert(0, "Extracted values are heuristic suggestions; verify product, batch and quantity before saving.")
    return rows, warnings


def extract_delivery_challan(data: bytes, filename: str) -> dict[str, Any]:
    if len(data) > MAX_UPLOAD_BYTES:
        raise ValueError(f"File exceeds the {MAX_UPLOAD_BYTES // (1024 * 1024)} MB upload limit.")
    if not data:
        raise ValueError("The uploaded file is empty.")
    extension = Path(filename).suffix.lower()
    if extension == ".pdf" and not data.startswith(b"%PDF-"):
        raise ValueError("The file extension is PDF but the content signature is invalid.")
    if extension == ".png" and not data.startswith(b"\x89PNG\r\n\x1a\n"):
        raise ValueError("The file extension is PNG but the content signature is invalid.")
    if extension in {".jpg", ".jpeg"} and not data.startswith(b"\xff\xd8\xff"):
        raise ValueError("The file extension is JPEG but the content signature is invalid.")

    pages = _read_pages(data, filename)
    page_text = "\n".join(text for _, text in pages).strip()
    if not page_text:
        raise ValueError("No readable text was found in the delivery challan.")
    normalized = re.sub(r"[ \t]+", " ", page_text.replace("\xa0", " "))
    number_match = re.search(
        r"(?:(?:delivery\s+)?challan|invoice)\s*(?:no\.?|number|#)\s*:?\s*"
        r"([A-Z0-9][A-Z0-9/-]{1,39})",
        normalized,
        re.IGNORECASE,
    )
    date_match = re.search(
        r"(?:challan\s+)?date\s*:?\s*" + _DATE_PATTERN.pattern,
        normalized,
        re.IGNORECASE,
    )
    normalized_date = _normalize_date(date_match.group(1)) if date_match else None
    party_match = re.search(
        r"(?:party|customer|buyer)\s*(?:name)?\s*:?\s*([A-Z0-9][A-Z0-9 &.,'()/\-]{1,119})",
        normalized,
        re.IGNORECASE,
    )
    party = party_match.group(1).strip(" .:-") if party_match else ""
    rows, warnings = _parse_rows(pages)
    if not number_match:
        warnings.append("Delivery challan number was not found; enter it during review.")
    if not normalized_date:
        warnings.append("Document date was not found; enter it during review.")
    if not party:
        warnings.append("Party name was not found; select an active customer during review.")
    return {
        "parser_version": PARSER_VERSION,
        "document_number": number_match.group(1) if number_match else "",
        "document_date": normalized_date,
        "party_name": party,
        "lines": rows,
        "warnings": list(dict.fromkeys(warnings)),
        "source_pages": [{"page": page, "text": text[:12000]} for page, text in pages],
        "content_sha256": hashlib.sha256(data).hexdigest(),
    }


def private_upload_path(storage_name: str) -> Path:
    if Path(storage_name).name != storage_name or storage_name in {"", ".", ".."}:
        raise ValueError("Invalid stored document identity.")
    return UPLOAD_DIRECTORY / storage_name
