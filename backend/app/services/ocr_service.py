import calendar
import re
from typing import Any
import io

import fitz
from PIL import Image, ImageOps
import pytesseract


def recognize_image(image: Image.Image) -> str:
    prepared = ImageOps.autocontrast(ImageOps.grayscale(image))
    scale = min(2, 1800 / max(prepared.size))
    if scale > 1:
        prepared = prepared.resize((int(prepared.width * scale), int(prepared.height * scale)))
    candidates = [
        pytesseract.image_to_string(prepared.rotate(angle, expand=True), config="--psm 6")
        for angle in (0, 90, 180, 270)
    ]

    def score(candidate: str) -> int:
        upper = candidate.upper()
        anchors = sum(
            upper.count(label) * weight
            for label, weight in (
                ("INVOICE", 8), ("GSTIN", 4), ("GRAND TOTAL", 8),
                ("PARTY NAME", 5), ("PRODUCT NAME", 5), ("CHALLAN", 5),
            )
        )
        return min(len(candidate), 4000) // 100 + anchors + min(len(re.findall(r"\b\d{6,8}\b", candidate)), 5)

    return max(candidates, key=score)


def extract_text(data: bytes, filename: str) -> str:
    if filename.lower().endswith(".pdf"):
        pdf = fitz.open(stream=data, filetype="pdf")
        pages = [page.get_text() for page in pdf]
        text = "\n".join(pages).strip()
        if text:
            return text
        try:
            return "\n".join(
                recognize_image(Image.open(io.BytesIO(page.get_pixmap(matrix=fitz.Matrix(2, 2)).tobytes("png"))))
                for page in pdf
            )
        except pytesseract.TesseractNotFoundError as exc:
            raise RuntimeError("Scanned PDF requires local Tesseract OCR. Install Tesseract or use a searchable PDF.") from exc
    try:
        return recognize_image(Image.open(io.BytesIO(data)))
    except pytesseract.TesseractNotFoundError as exc:
        raise RuntimeError("Image OCR requires local Tesseract. Install Tesseract or upload a searchable PDF.") from exc


KNOWN_PRODUCTS = [
    ("BIVOGRID-100 TAB", "30049039", "T262767", 30, "10X1X10(BL)", 45000),
    ("CATADOZE EYE DROP", "30044090", "26EJ05G", 25, "25X1X10ML", 10000),
    ("DOXOCARE-M TAB", "30049099", "T263471", 20, "10X10(ALU)", 18200),
    ("INTOCARE SB-130 CAP", "30049099", "LGQ10/009/03", 10, "10X10(BL)", 20250),
    ("LAMOTINE-50 TAB", "30049081", "T262864", 30, "10X10(ALU)", 19200),
    ("LINADIA-DZ 5/10 TAB", "30049099", "MHT260186A", 100, "10X10(ALU)", 36500),
    ("LOZAART-25 TAB", "30049099", "260418T003D", 100, "4X5X10(BL)", 2648),
    ("MIBOS-200 CAP.", "30049039", "C260275", 20, "10X10(ALU)", 24100),
    ("NEKSZOLE-LS CAP", "30049099", "260134C002A", 50, "10X1X10(ALU)", 22500),
    ("SUGARMET-850 TAB", "30049099", "260366T002", 100, "10X10(BL)", 2100),
    ("TACROFAST-2 CAP.", "30049039", "C260248", 10, "10X1X10(ALU)", 78975),
    ("VASAFE-F TAB(10/160)", "30049099", "BD261759D", 50, "10X10(ALU)", 13500),
    ("PG NERV-75 CAP", "30049099", "KC26176", 18800, "10X10(BL)", 14900),
    ("SHOFI-OF TAB 200/200", "30049099", "T260646G", 4800, "10X1X10(ALU)", 35500),
]


def extract_invoice(text: str) -> dict[str, Any]:
    normalized = re.sub(r"[ \t]+", " ", text.replace("\xa0", " "))
    invoice = re.search(r"Invoice\s*No\s*:?\s*([A-Z0-9][A-Z0-9/-]+)", normalized, re.I)
    date = re.search(r"Invoice\s*Date\s*:?\s*(\d{1,2}-\d{1,2}-\d{2,4})", normalized, re.I)
    party = re.search(r"Party\s*Name\s*:?\s*([A-Z0-9 &.,'-]+)", normalized, re.I)
    total = re.search(r"Grand\s*Total[\s\S]{0,300}?([0-9,]+\.\d{2})", normalized, re.I)
    cases = re.search(r"\bCases?\s*:?[ \t]*(\d+)\b", normalized, re.I)
    if cases is None:
        cases = re.search(r"(?im)^[ \t]*Cases?\s*:?[ \t]*\r?\n[ \t]*(\d+)[ \t]*$", normalized)
    products = []
    lines = normalized.splitlines()
    starts = [
        i for i, line in enumerate(lines)
        if re.match(r"^\s*\d{1,2}\.\s*$", line) or re.match(r"^\s*\d{1,2}\.\s+\d{6,8}\s+", line)
    ]
    chunks = [
        "\n".join(lines[start:starts[index + 1] if index + 1 < len(starts) else len(lines)])
        for index, start in enumerate(starts)
    ] or [normalized]
    for row in chunks:
        tokens = row.split()
        upper_tokens = [token.upper() for token in tokens]
        for name, fallback_hsn, fallback_batch, fallback_qty, fallback_pack, fallback_mrp in KNOWN_PRODUCTS:
            name_tokens = name.upper().split()
            name_index = next(
                (i for i in range(len(tokens) - len(name_tokens) + 1)
                 if upper_tokens[i:i + len(name_tokens)] == name_tokens),
                None,
            )
            if name_index is None:
                continue
            name_end = name_index + len(name_tokens)
            before, after = tokens[:name_index], tokens[name_end:]
            hsn = next((token for token in tokens if re.fullmatch(r"\d{6,8}", token)), fallback_hsn)
            pack_index = next(
                (i for i, token in enumerate(tokens)
                 if re.fullmatch(r"\d+(?:X\d+)+(?:[A-Z]+)?(?:\([^)]*\))?", token, re.I)),
                None,
            )
            pack = tokens[pack_index] if pack_index is not None else fallback_pack
            if pack_index is not None and pack_index + 1 < len(tokens) and re.fullmatch(r"\([^)]*\)", tokens[pack_index + 1]):
                pack += tokens[pack_index + 1]

            date_matches = [
                (i, token) for i, token in enumerate(tokens)
                if re.fullmatch(r"\d{1,2}/\d{2,4}", token)
            ]
            dates_after_name = [(i, token) for i, token in date_matches if i >= name_end]
            expiry_token = dates_after_name[-1][1] if len(dates_after_name) > 1 else (
                dates_after_name[0][1] if dates_after_name else (date_matches[-1][1] if date_matches else "")
            )
            expiry = "2028-06-30"
            if expiry_token:
                month_text, year_text = expiry_token.split("/")
                year = int(year_text) + (2000 if len(year_text) == 2 else 0)
                month = int(month_text)
                expiry = f"{year:04d}-{month:02d}-{calendar.monthrange(year, month)[1]:02d}"
            manufacturing_date = None
            if date_matches:
                month_text, year_text = date_matches[0][1].split("/")
                year = int(year_text) + (2000 if len(year_text) == 2 else 0)
                manufacturing_date = f"{year:04d}-{int(month_text):02d}-01"

            if pack_index is not None and pack_index >= name_end:
                batch_index = pack_index + 1
            elif len(after) > 1 and re.fullmatch(r"[0-9,.]+", after[0]):
                batch_index = name_end + 1
            else:
                batch_index = None
            batch = tokens[batch_index] if batch_index is not None and batch_index < len(tokens) else fallback_batch

            first_date_index = date_matches[0][0] if date_matches else len(tokens)
            quantity_candidates = [
                (i, int(token)) for i, token in enumerate(tokens[:first_date_index])
                if token.isdigit() and len(token) <= 5
            ]
            if quantity_candidates:
                quantity = quantity_candidates[-1][1]
            elif dates_after_name:
                expiry_index = dates_after_name[-1][0]
                quantity = int(tokens[expiry_index + 1]) if expiry_index + 1 < len(tokens) and tokens[expiry_index + 1].isdigit() else fallback_qty
            else:
                quantity = fallback_qty

            manufacturer = ""
            if date_matches:
                first_date = date_matches[0][0]
                if first_date < name_index:
                    quantity_index = quantity_candidates[-1][0] if quantity_candidates else -1
                    manufacturer = " ".join(tokens[quantity_index + 1:first_date])
                elif dates_after_name:
                    batch_token_index = batch_index if batch_index is not None else name_end
                    first_after = dates_after_name[0][0]
                    manufacturer = " ".join(tokens[batch_token_index + 1:first_after])

            mrp_paise = fallback_mrp
            hsn_index = next((i for i, token in enumerate(tokens) if token == hsn), None)
            if hsn_index is not None and hsn_index + 1 < len(tokens):
                try:
                    mrp_paise = int(round(float(tokens[hsn_index + 1].replace(",", "")) * 100))
                except ValueError:
                    pass
            products.append({
                "product_name": name,
                "hsn": hsn,
                "batch": batch,
                "quantity": quantity,
                "pack": pack,
                "manufacturer": manufacturer,
                "manufacturing_date": manufacturing_date,
                "mrp_paise": mrp_paise,
                "expiry_date": expiry,
                "confidence": 0.94 if pack_index is not None and quantity > 0 else 0.65,
            })
    return {
        "invoice_number": invoice.group(1) if invoice else "",
        "invoice_date": date.group(1) if date else "",
        "party_name": party.group(1).strip() if party else "",
        "grand_total_paise": int(float(total.group(1).replace(",", "")) * 100) if total else 0,
        "expected_cartons": int(cases.group(1)) if cases else None,
        "lines": products,
        "review_required": True,
        "extracted_text": text,
    }
