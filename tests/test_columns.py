import pytest

from src.core.columns import Cell, is_right_aligned


@pytest.mark.parametrize(
    ("cell", "others", "expected"),
    [
        # A single amount below a right-aligned heading.
        (Cell(80, 100, "95,00 €"), [Cell(60, 100, "Einzelpreis")], True),
        # Equally long amounts line up on both sides.
        (Cell(80, 100, "95,00"), [Cell(80, 100, "17,00")], True),
        # Equally long dates are left-aligned like any other text.
        (Cell(80, 100, "21.12.2026"), [Cell(80, 100, "22.12.2026")], False),
        (Cell(90, 100, "4"), [Cell(85, 100, "12")], True),
        # Left-aligned numbers.
        (Cell(80, 100, "95,00"), [Cell(80, 110, "195,00"), Cell(80, 90, "5,00")], False),
        # Indented first line of a justified paragraph.
        (Cell(20, 500, "Ein Satz"), [Cell(10, 500, "Zeile"), Cell(10, 500, "Zeile")], False),
        # Right-aligned address block.
        (Cell(420, 500, "Musterweg 1"), [Cell(400, 500, "Firma"), Cell(450, 500, "Ort")], True),
        (Cell(80, 100, "95,00"), [], False),
    ],
)
def test_right_alignment(cell: Cell, others: list[Cell], expected: bool) -> None:
    assert is_right_aligned(cell, others) is expected
