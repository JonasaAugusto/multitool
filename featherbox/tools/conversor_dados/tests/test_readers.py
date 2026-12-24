from ..model import DataError, Notice
from ..model import group as group_notices

# Modelo


def test_error_message_carries_the_position():
    assert str(DataError("Ruim", 2, 5)) == "Ruim (linha 2, coluna 5)"
    assert str(DataError("Ruim", 2)) == "Ruim (linha 2)"
    assert str(DataError("Ruim")) == "Ruim"


def test_group_joins_by_code_and_keeps_five_paths():
    many = [Notice(True, "x", "Perdeu", f"a[{index}]") for index in range(7)]
    other = Notice(False, "y", "Mudou", count=3)
    assert group_notices([*many, other]) == (
        Notice(True, "x", "Perdeu", "a[0], a[1], a[2], a[3], a[4], …", 7),
        other,
    )
