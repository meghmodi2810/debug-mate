"""Clean Python sample module with proper typing, docstrings, and low complexity."""

from dataclasses import dataclass


@dataclass(frozen=True)
class OrderItem:
    """Represents a single line item in an order."""

    sku: str
    unit_price: float
    quantity: int


def calculate_order_total(items: list[OrderItem], tax_rate: float = 0.08) -> float:
    """Calculate the tax-inclusive total for a list of order items."""
    if tax_rate < 0:
        raise ValueError("tax_rate must be non-negative")

    subtotal = sum(
        item.unit_price * item.quantity for item in items if item.quantity > 0
    )
    return round(subtotal * (1.0 + tax_rate), 2)
