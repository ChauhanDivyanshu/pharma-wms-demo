import json
import secrets


def make_epc() -> str:
    return "E3" + secrets.token_hex(11).upper()


def make_payload(epc: str, product: str, batch: str, carton: str) -> str:
    return json.dumps(
        {"epc": epc, "product": product, "batch": batch, "carton": carton},
        separators=(",", ":"),
    )
