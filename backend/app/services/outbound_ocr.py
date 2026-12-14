import hashlib
import io
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import fitz
from PIL import Image
import pytesseract


PARSER_VERSION = "delivery-challan-4"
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


@dataclass(frozen=True)
class PositionedWord:
    x0: float
    y0: float
    x1: float
    y1: float
    text: str


@dataclass(frozen=True)
class ChallanPage:
    number: int
    text: str
    words: tuple[PositionedWord, ...]
    width: float
    height: float


def _ocr_image(image: Image.Image) -> tuple[str, tuple[PositionedWord, ...]]:
    data = pytesseract.image_to_data(
        image,
        output_type=pytesseract.Output.DICT,
        config="--psm 4",
    )
    words = []
    lines: dict[tuple[int, int, int], list[tuple[int, str]]] = {}
    for index, value in enumerate(data["text"]):
        text = value.strip()
        if not text:
            continue
        x0 = float(data["left"][index])
        y0 = float(data["top"][index])
        width = float(data["width"][index])
        height = float(data["height"][index])
        words.append(PositionedWord(x0, y0, x0 + width, y0 + height, text))
        line_key = (
            int(data["block_num"][index]),
            int(data["par_num"][index]),
            int(data["line_num"][index]),
        )
        lines.setdefault(line_key, []).append((int(data["left"][index]), text))

    text = "\n".join(
        " ".join(word for _, word in sorted(line))
        for line in lines.values()
    )
    return text, tuple(words)


def _pdf_positioned_words(page: fitz.Page) -> tuple[PositionedWord, ...]:
    overlays: list[tuple[tuple[float, float, float, float], set[str]]] = []
    for block in page.get_text("dict")["blocks"]:
        for line in block.get("lines", []):
            direction = line.get("dir", (1.0, 0.0))
            for span in line.get("spans", []):
                if abs(direction[1]) > 0.05 or float(span["size"]) > 18:
                    overlay_words = {
                        _normalized_word(token)
                        for token in re.findall(r"[A-Za-z0-9]+", span["text"])
                    }
                    overlays.append((tuple(span["bbox"]), overlay_words))

    result = []
    for item in page.get_text("words"):
        x0, y0, x1, y1, value = item[:5]
        center_x = (float(x0) + float(x1)) / 2
        center_y = (float(y0) + float(y1)) / 2
        normalized = _normalized_word(str(value))
        if any(
            normalized in overlay_words
            and x0 <= center_x <= x1
            and y0 <= center_y <= y1
            and box[0] <= center_x <= box[2]
            and box[1] <= center_y <= box[3]
            for box, overlay_words in overlays
        ):
            continue
        result.append(PositionedWord(float(x0), float(y0), float(x1), float(y1), str(value)))
    return tuple(result)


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


def _read_pages(data: bytes, filename: str) -> list[ChallanPage]:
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
        pages: list[ChallanPage] = []
        for index, page in enumerate(document):
            text = page.get_text("text").strip()
            words = _pdf_positioned_words(page)
            if not text:
                try:
                    image = Image.open(io.BytesIO(page.get_pixmap(matrix=fitz.Matrix(2, 2)).tobytes("png")))
                    text, words = _ocr_image(image)
                except pytesseract.TesseractNotFoundError as exc:
                    raise RuntimeError("Scanned PDF requires local Tesseract OCR. Install Tesseract or use a searchable PDF.") from exc
            pages.append(ChallanPage(index + 1, text, words, page.rect.width, page.rect.height))
        return pages
    if extension in {".png", ".jpg", ".jpeg"}:
        try:
            image = Image.open(io.BytesIO(data))
        except Exception as exc:
            raise ValueError("The image could not be opened; check that it is not corrupt.") from exc
        try:
            text, words = _ocr_image(image)
            return [ChallanPage(1, text, words, float(image.width), float(image.height))]
        except pytesseract.TesseractNotFoundError as exc:
            raise RuntimeError("Image OCR requires local Tesseract. Install Tesseract or upload a searchable PDF.") from exc
    raise ValueError("Upload a PDF, PNG or JPEG delivery challan.")


def _word_lines(words: tuple[PositionedWord, ...]) -> list[list[PositionedWord]]:
    lines: list[list[PositionedWord]] = []
    centers: list[float] = []
    for word in sorted(words, key=lambda item: ((item.y0 + item.y1) / 2, item.x0)):
        center = (word.y0 + word.y1) / 2
        tolerance = max(2.5, min(word.y1 - word.y0, 12) * 0.45)
        if lines and abs(center - centers[-1]) <= tolerance:
            lines[-1].append(word)
            centers[-1] = sum((item.y0 + item.y1) / 2 for item in lines[-1]) / len(lines[-1])
        else:
            lines.append([word])
            centers.append(center)
    return [sorted(line, key=lambda item: item.x0) for line in lines]


def _normalized_word(value: str) -> str:
    return re.sub(r"[^a-z0-9]", "", value.casefold())


def _table_columns(lines: list[list[PositionedWord]]) -> tuple[float, dict[str, float]] | None:
    for line in lines:
        normalized = [_normalized_word(word.text) for word in line]
        if not (
            "product" in normalized
            and "pack" in normalized
            and "batch" in normalized
            and any(value in {"sno", "sn", "serial"} for value in normalized)
        ):
            continue
        columns: dict[str, float] = {}
        for word, value in zip(line, normalized):
            if value in {"sno", "sn", "serial"}:
                columns.setdefault("serial", word.x0)
            elif value == "product":
                columns.setdefault("product", word.x0)
            elif value == "pack":
                columns.setdefault("pack", word.x0)
            elif value == "batch":
                columns.setdefault("batch", word.x0)
            elif value in {"mfgby", "manufacturer"}:
                columns.setdefault("manufacturer", word.x0)
            elif value in {"mfg", "mfd", "mfgdate"}:
                columns.setdefault("manufacturing_date", word.x0)
            elif value in {"exp", "expiry"}:
                columns.setdefault("expiry", word.x0)
            elif value == "quantity" or value.startswith("qty"):
                columns.setdefault("quantity", word.x0)
            elif value == "hsn":
                columns.setdefault("hsn", word.x0)
            elif value == "mrp":
                columns.setdefault("mrp", word.x0)
            elif value == "rate":
                columns.setdefault("rate", word.x0)
            elif value in {"cgst", "sgst", "dis", "discount", "amount", "value", "gst"}:
                columns.setdefault(f"financial_{value}", word.x0)
        required = {"serial", "product", "pack", "batch", "expiry", "quantity"}
        if not required.issubset(columns):
            continue
        ordered = sorted(
            (columns[name], name)
            for name in columns
        )
        if any(left[0] >= right[0] for left, right in zip(ordered, ordered[1:])):
            continue
        return sum((word.y0 + word.y1) / 2 for word in line) / len(line), columns
    return None


def _cell_text(
    words: list[PositionedWord],
    column_name: str,
    columns: dict[str, float],
) -> str:
    ordered = sorted(
        (x, name) for name, x in columns.items()
        if name != "serial"
    )
    starts = [name for _, name in ordered]
    if column_name not in starts:
        return ""
    position = starts.index(column_name)
    left = columns[column_name] - 16
    right = ordered[position + 1][0] - 16 if position + 1 < len(ordered) else float("inf")
    values = [
        word for word in words
        if left <= word.x0 < right
    ]
    return " ".join(word.text.strip(" |") for word in sorted(
        values,
        key=lambda item: ((item.y0 + item.y1) / 2, item.x0),
    ) if word.text.strip(" |")).strip()


def _parse_positioned_rows(pages: list[ChallanPage]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for page in pages:
        lines = _word_lines(page.words)
        page_rows: list[dict[str, Any]] = []
        header = _table_columns(lines)
        if header is None:
            continue
        header_y, columns = header
        row_starts: list[tuple[float, int]] = []
        for line in lines:
            center = sum((word.y0 + word.y1) / 2 for word in line) / len(line)
            if center <= header_y:
                continue
            for word in line:
                if word.x0 >= columns["product"] - 16:
                    continue
                serial = word.text.strip(" |")
                if re.fullmatch(r"\d{1,3}[.)]?", serial):
                    row_starts.append((center, int(serial.rstrip(".)"))))
                    break
        row_starts.sort()
        if not row_starts:
            continue
        spacing = [
            right[0] - left[0]
            for left, right in zip(row_starts, row_starts[1:])
            if right[0] > left[0]
        ]
        typical_spacing = sorted(spacing)[len(spacing) // 2] if spacing else 16
        row_window = max(6, min(typical_spacing * 0.55, 24))
        data_row_starts = []
        for index, (row_y, serial) in enumerate(row_starts):
            row_end = row_y + row_window
            if index + 1 < len(row_starts):
                row_end = min(row_end, row_starts[index + 1][0] - 2)
            candidate_words = [
                word for word in page.words
                if row_y - 2 <= (word.y0 + word.y1) / 2 < row_end
            ]
            candidate_expiry = _cell_text(candidate_words, "expiry", columns)
            candidate_quantity = _cell_text(candidate_words, "quantity", columns)
            has_row_data = (
                bool(_EXPIRY_PATTERN.search(candidate_expiry))
                and re.search(r"(?<!\d)(\d{1,9}(?:,\d{3})*)(?!\d)", candidate_quantity)
            )
            if _cell_text(candidate_words, "product", columns) and has_row_data:
                data_row_starts.append((row_y, serial))
        row_starts = data_row_starts
        if not row_starts:
            continue
        for index, (row_y, serial) in enumerate(row_starts):
            row_end = row_y + row_window
            if index + 1 < len(row_starts):
                row_end = min(row_end, row_starts[index + 1][0] - 2)
            row_words = [
                word for word in page.words
                if row_y - 2 <= (word.y0 + word.y1) / 2 < row_end
            ]
            product_name = _cell_text(row_words, "product", columns)
            quantity_text = _cell_text(row_words, "quantity", columns)
            quantity_match = re.search(r"(?<!\d)(\d{1,9}(?:,\d{3})*)(?!\d)", quantity_text)
            quantity = int(quantity_match.group(1).replace(",", "")) if quantity_match else None
            if not product_name:
                continue
            quantity_unit = " ".join(
                word.text.strip(" |")
                for word in sorted(page.words, key=lambda item: item.x0)
                if columns["quantity"] - 16 <= word.x0
                and header_y < (word.y0 + word.y1) / 2 <= header_y + 20
                and _normalized_word(word.text) in {"str", "pcs", "strip", "strpcs"}
            )
            page_rows.append({
                "serial": serial,
                "product_name": product_name,
                "product_code": "",
                "hsn": _cell_text(row_words, "hsn", columns),
                "pack": _cell_text(row_words, "pack", columns),
                "manufacturer": _cell_text(row_words, "manufacturer", columns),
                "manufacturing_date": _cell_text(row_words, "manufacturing_date", columns),
                "batch_constraint": _cell_text(row_words, "batch", columns) or None,
                "expiry": _cell_text(row_words, "expiry", columns),
                "quantity": quantity,
                "mrp": _cell_text(row_words, "mrp", columns),
                "rate": _cell_text(row_words, "rate", columns),
                "discount": _cell_text(row_words, "financial_dis", columns) or _cell_text(row_words, "financial_discount", columns),
                "cgst": _cell_text(row_words, "financial_cgst", columns),
                "sgst": _cell_text(row_words, "financial_sgst", columns),
                "gst_value": _cell_text(row_words, "financial_gst", columns),
                "value": _cell_text(row_words, "financial_value", columns),
                "amount": _cell_text(row_words, "financial_amount", columns),
                "quantity_unit": quantity_unit,
                "source_page": page.number,
                "source_text": " ".join(word.text for word in sorted(row_words, key=lambda item: item.x0))[:500],
                "review_status": "REVIEW_REQUIRED",
            })
        complete_rows = sum(
            bool(row["product_name"] and row["pack"] and row["batch_constraint"]
                 and row["expiry"] and row["quantity"] is not None)
            for row in page_rows
        )
        if page_rows and complete_rows / len(page_rows) >= 0.6:
            rows.extend(page_rows)
    return rows


def _parse_rows(pages: list[ChallanPage]) -> tuple[list[dict[str, Any]], list[str]]:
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

    for page in pages:
        page_number = page.number
        text = page.text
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


def _valid_party_name(value: str) -> str:
    candidate = " ".join(value.replace("|", " ").strip(" :;,-.\t").split())
    normalized = _normalized_word(candidate)
    if not candidate or normalized in {
        "name", "partyname", "invoiceno", "invoicedate", "deliveryatt", "phone",
        "gstin", "cin", "cases", "transport", "ewaybill", "email", "dlno",
    }:
        return ""
    return candidate[:180]


def _extract_party_name(pages: list[ChallanPage]) -> str:
    invalid_labels = {"party", "name", "phone", "gstin", "cin", "email", "delivery", "att", ":"}
    for page in pages:
        lines = _word_lines(page.words)
        for index, line in enumerate(lines):
            normalized = [_normalized_word(word.text) for word in line]
            try:
                party_index = normalized.index("party")
            except ValueError:
                continue
            name_index = next(
                (position for position in range(party_index + 1, len(normalized)) if normalized[position] == "name"),
                None,
            )
            if name_index is None:
                continue
            label_end = line[name_index].x1
            same_line = [
                word.text for word in line[name_index + 1:]
                if word.x0 >= label_end - 2 and _normalized_word(word.text) not in {"", "name"}
            ]
            same_value = _valid_party_name(" ".join(same_line))
            if same_value:
                return same_value
            label_start = line[party_index].x0
            label_y = sum((word.y0 + word.y1) / 2 for word in line) / len(line)
            for next_line in lines[index + 1:]:
                next_y = sum((word.y0 + word.y1) / 2 for word in next_line) / len(next_line)
                if next_y - label_y > 24:
                    break
                aligned = [
                    word.text for word in next_line
                    if label_start - 24 <= word.x0 <= label_end + 80
                    and _normalized_word(word.text) not in invalid_labels
                ]
                value = _valid_party_name(" ".join(aligned))
                if value:
                    return value

    for page in pages:
        text_lines = page.text.splitlines()
        for index, line in enumerate(text_lines):
            if re.search(r"\bparty\s+name\b", line, re.IGNORECASE):
                same_line = re.split(r"\bparty\s+name\b", line, maxsplit=1, flags=re.IGNORECASE)[-1]
                value = _valid_party_name(same_line)
                if value:
                    return value
                if index + 1 < len(text_lines):
                    value = _valid_party_name(text_lines[index + 1])
                    if value:
                        return value
    return ""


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
    page_text = "\n".join(page.text for page in pages).strip()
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
    party = _extract_party_name(pages)
    rows = _parse_positioned_rows(pages)
    warnings: list[str] = []
    if not rows:
        rows, warnings = _parse_rows(pages)
    elif any(row["quantity"] is None for row in rows):
        warnings.extend(
            f"Line {row['serial']}: quantity could not be read reliably."
            for row in rows
            if row["quantity"] is None
        )
    if rows:
        warnings.insert(0, "Extracted values are machine-read suggestions; verify the document before importing.")
    cases_match = re.search(r"\bcases?\b\s*:?\s*(?:\r?\n\s*)?(\d{1,9})", normalized, re.IGNORECASE)
    company_match = re.search(
        r"\b([A-Z][A-Z0-9 .&'/-]{3,110}\bPRIVATE\s+LIMITED)\b",
        normalized,
        re.IGNORECASE,
    )
    normalized_compact = _normalized_word(normalized)
    document_format = (
        "MARG_PACKING_SLIP"
        if "challancopyforpacking" in normalized_compact
        else "MARG_DETAILED_CHALLAN"
        if "challanchallancredit" in normalized_compact
        else "OTHER"
    )
    if not number_match:
        warnings.append("Delivery challan number was not found; enter it during review.")
    if not normalized_date:
        warnings.append("Document date was not found; enter it during review.")
    if not party:
        warnings.append("Party name was not found; resolve the customer exception before importing.")
    return {
        "parser_version": PARSER_VERSION,
        "document_format": document_format,
        "company_name": " ".join(company_match.group(1).split()) if company_match else "",
        "document_number": number_match.group(1) if number_match else "",
        "document_date": normalized_date,
        "party_name": party,
        "cases": int(cases_match.group(1)) if cases_match else None,
        "lines": rows,
        "warnings": list(dict.fromkeys(warnings)),
        "source_pages": [{"page": page.number, "text": page.text[:12000]} for page in pages],
        "content_sha256": hashlib.sha256(data).hexdigest(),
    }


def private_upload_path(storage_name: str) -> Path:
    if Path(storage_name).name != storage_name or storage_name in {"", ".", ".."}:
        raise ValueError("Invalid stored document identity.")
    return UPLOAD_DIRECTORY / storage_name
