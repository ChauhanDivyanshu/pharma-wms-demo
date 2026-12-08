import fitz
import pytest

from app.services.outbound_ocr import extract_delivery_challan


_ROWS = [
    ("H119", "8/28", 10),
    ("26092920", "8/28", 100),
    ("T263115", "7/28", 1000),
    ("26GJ18E", "9/28", 10),
    ("26100303A", "9/28", 200),
    ("GSD-938/26", "9/28", 150),
    ("R096003B", "10/28", 10),
    ("CY-169", "5/28", 10),
    ("SID-26578B", "8/28", 15),
    ("CY-482", "10/28", 10),
]


def _sanitized_pdf(layout):
    document = fitz.open()
    page = document.new_page(width=612, height=1800)
    if layout == "packing-slip":
        lines = [
            "SANITIZED SUPPLIER",
            "CHALLAN No. CA008980",
            "DATE 08-12-2026",
            "S.NO. PRODUCT NAME PACK MFG.BY BATCH EXP QTY",
        ]
        for index, (batch, expiry, quantity) in enumerate(_ROWS, start=1):
            lines.extend([
                f"{index}.",
                "10X10(BL)",
                f"SYNTHETIC MEDICINE {index:02}",
                f"SYNTHETIC MAKER {index:02}",
                batch,
                expiry,
                str(quantity),
            ])
        lines.append("Total No. of Item 10")
    else:
        lines = [
            "SANITIZED SUPPLIER",
            "C H A L L A N CHALLAN",
            "Invoice No",
            "CA008980",
            "Invoice Date",
            "08-12-2026",
            "S.N. HSN Product Name Pack Batch Mfg Exp Qty",
        ]
        for index, (batch, expiry, quantity) in enumerate(_ROWS, start=1):
            lines.extend([
                f"{index}.",
                str(quantity),
                f"SYNTHETIC MAKER {index:02}",
                "9/26",
                "10X10(BL)",
                f"SYNTHETIC MEDICINE {index:02}",
                batch,
                expiry,
                "30049099",
                "50.00",
            ])
        lines.append("Total Qty :- 1515")

    y = 30
    for line in lines:
        page.insert_text((32, y), line, fontsize=9)
        y += 14
    content = document.tobytes()
    document.close()
    return content


def _detailed_challan_with_footer():
    document = fitz.open()
    page = document.new_page(width=842, height=612)
    headers = [
        (22, "S.N."), (49, "HSN"), (103, "Product"), (264, "Pack"),
        (320, "Batch"), (386, "MFG.BY"), (444, "MFG"), (476, "EXP"),
        (502, "QTY.in"), (551, "MRP"), (598, "Rate"),
    ]
    for x, label in headers:
        page.insert_text((x, 100), label, fontsize=8)
    for index, (batch, expiry, quantity) in enumerate(_ROWS, start=1):
        y = 120 + (index - 1) * 10.5
        cells = [
            (22, f"{index}."), (49, "30049099"),
            (103, f"SYNTHETIC MEDICINE {index:02}"),
            (264, "10X10(BL)"), (320, batch), (386, f"SYNTHETIC MAKER {index:02}"),
            (444, "9/26"), (476, expiry), (502, str(quantity)),
            (551, "61.27"), (598, "2.50%"),
        ]
        for x, value in cells:
            page.insert_text((x, y), value, fontsize=7)
    for x, value in [
        (22, "28"), (103, "0.00 0.00"), (264, "0.00"), (320, "0.00"),
        (386, "0.00"), (444, "0.00"), (476, "0.00"), (502, "0.00"),
    ]:
        page.insert_text((x, 400), value, fontsize=8)
    content = document.tobytes()
    document.close()
    return content


@pytest.mark.parametrize("layout", ["packing-slip", "challan"])
def test_sanitized_marg_layouts_extract_reviewable_sales_lines(layout):
    result = extract_delivery_challan(_sanitized_pdf(layout), f"{layout}.pdf")

    assert result["document_number"] == "CA008980"
    assert result["document_date"] == "2026-12-08"
    assert len(result["lines"]) == 10
    assert sum(line["quantity"] for line in result["lines"]) == 1515
    assert [line["batch_constraint"] for line in result["lines"]] == [
        batch for batch, _, _ in _ROWS
    ]
    assert [line["expiry"] for line in result["lines"]] == [
        expiry for _, expiry, _ in _ROWS
    ]
    assert [line["quantity"] for line in result["lines"]] == [
        quantity for _, _, quantity in _ROWS
    ]
    assert [line["product_name"] for line in result["lines"]] == [
        f"SYNTHETIC MEDICINE {index:02}" for index in range(1, 11)
    ]
    assert all(line["review_status"] == "REVIEW_REQUIRED" for line in result["lines"])
    assert any("verify product, batch and quantity" in warning for warning in result["warnings"])


def test_detailed_challan_ignores_numeric_footer_that_looks_like_a_row():
    result = extract_delivery_challan(
        _detailed_challan_with_footer(),
        "detailed-challan.pdf",
    )

    assert len(result["lines"]) == 10
    assert [line["serial"] for line in result["lines"]] == list(range(1, 11))
    assert sum(line["quantity"] for line in result["lines"]) == 1515
    assert result["lines"][-1]["product_name"] == "SYNTHETIC MEDICINE 10"
