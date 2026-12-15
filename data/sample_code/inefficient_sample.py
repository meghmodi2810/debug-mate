"""Intentional inefficient and high-complexity Python sample."""


def find_duplicate_pairs(numbers: list[int]) -> list[tuple[int, int]]:
    duplicates: list[tuple[int, int]] = []
    for i in range(len(numbers)):
        for j in range(i + 1, len(numbers)):
            if numbers[i] == numbers[j]:
                duplicates.append((i, j))
    return duplicates


def classify_transaction(
    amount: float,
    country: str,
    tier: str,
    is_verified: bool,
    chargebacks: int,
    account_age_days: int,
) -> str:
    if amount <= 0:
        return "invalid"
    if not is_verified:
        if amount > 500:
            if chargebacks > 0:
                return "reject"
            if country in ("XX", "YY") and tier == "basic":
                return "manual_review"
            return "hold"
        if account_age_days < 7 and chargebacks > 0:
            return "reject"
        return "verify_first"
    if tier == "enterprise":
        if amount > 50000 and country != "US":
            return "manual_review"
        if chargebacks > 3:
            return "restrict"
        return "approve"
    if tier == "pro":
        if amount > 10000 and chargebacks > 1:
            return "manual_review"
        if account_age_days < 30 and amount > 5000:
            return "hold"
        return "approve"
    if amount > 2000:
        if chargebacks > 0 or account_age_days < 14:
            return "manual_review"
        return "approve_with_alert"
    return "approve"
