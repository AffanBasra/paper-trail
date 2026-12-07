import json

from paper_trail.schemas import SCHEMAS, Invoice, to_fields


def read(value, text=None):
    return {"value": value, "confidence": 0.9, "source_text": text or value}


def test_every_schema_produces_a_json_schema():
    for model in SCHEMAS.values():
        assert json.dumps(model.model_json_schema())


def test_to_fields_matches_ground_truth_format():
    nothing = {"value": None, "confidence": 1.0, "source_text": None}
    inv = Invoice.model_validate(
        {
            "supplier_name": read("ALNOOR TRADERS"),
            "seller_ntn": read("1084271-0"),
            "seller_strn": nothing,
            "buyer_name": read("Ravi Distribution (Pvt) Ltd"),
            "buyer_ntn": nothing,
            "buyer_strn": nothing,
            "invoice_number": read("AL-1234"),
            "fbr_invoice_number": nothing,
            "invoice_date": read("2026-08-29", "29-08-2026"),
            "po_number": read("po#0012"),
            "value_excl_tax": read("16317", "16,317.00"),
            "sales_tax": read("2937.06", "2,937.06"),
            "discount": nothing,
            "total": read("19254.06", "Rs 19,254.06"),
            "lines": [
                {
                    "description": read("Wheat Flour 20kg"),
                    "hs_code": read("1101.0000"),
                    "unit": read("Bag"),
                    "qty": read("7"),
                    "unit_price": read("2331", "2,331.00"),
                    "value_excl_tax": read("16317", "16,317.00"),
                    "sales_tax_rate": read("18", "18%"),
                    "sales_tax": read("2937.06", "2,937.06"),
                }
            ],
        }
    )
    fields = to_fields(inv)
    assert fields["total"] == {"value": "19254.06", "text": "Rs 19,254.06", "confidence": 0.9}
    assert fields["invoice_date"]["value"] == "2026-08-29"
    assert fields["lines[1].qty"]["value"] == "7"
    assert fields["lines[1].sales_tax_rate"]["value"] == "18.00"
    assert "seller_strn" not in fields and "discount" not in fields  # not on the page
