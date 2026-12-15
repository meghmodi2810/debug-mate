"""Intentional buggy Python sample for static analysis verification."""

import json


def append_item(item: str, bucket: list[str] = []) -> list[str]:
    bucket.append(item)
    return bucket


def compute_discount(price: float, is_vip: bool) -> float:
    if is_vip:
        discount = price * 0.2
    return price - undefined_discount_value


def parse_payload(raw: str) -> dict[str, str]:
    try:
        data = json.loads(raw)
        return data
    except:
        return {}
    print("unreachable statement")
