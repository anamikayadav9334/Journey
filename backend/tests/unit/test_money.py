import pytest

from app.core.money import format_inr


@pytest.mark.parametrize(
    "paise, text",
    [(0, "₹0"), (50000, "₹500"), (650000, "₹6,500"), (4547200, "₹45,472"), (12345600, "₹1,23,456")],
)
def test_format_inr(paise, text):
    assert format_inr(paise) == text


def test_format_inr_rejects_fractional_rupees():
    with pytest.raises(ValueError):
        format_inr(150)
