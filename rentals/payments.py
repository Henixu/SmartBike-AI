import re
from dataclasses import dataclass
from uuid import uuid4


SUCCESS_CARD_NUMBER = "4242424242424242"


@dataclass(frozen=True)
class SandboxPaymentResult:
    success: bool
    transaction_reference: str


def normalize_card_number(card_number: str) -> str:
    return re.sub(r"[^\d]", "", card_number or "")


def new_reference() -> str:
    return f"SBX-{uuid4().hex[:12].upper()}"


def process_card_payment(card_number: str) -> SandboxPaymentResult:
    """Local sandbox: only the test card 4242 ... is accepted."""
    accepted = normalize_card_number(card_number) == SUCCESS_CARD_NUMBER
    return SandboxPaymentResult(success=accepted, transaction_reference=new_reference())
