import random

import pytest

from ..layout import Block, squarify

EMPTY = Block(0.0, 0.0, 0.0, 0.0)


def check(sizes, width, height):
    blocks = squarify(sizes, width, height)
    assert len(blocks) == len(sizes)
    total = sum(sizes)
    slack = 1e-9 * max(width, height)
    for size, block in zip(sizes, blocks, strict=True):
        assert block.width * block.height == pytest.approx(size / total * width * height, rel=1e-6)
        assert block.x >= 0 and block.x + block.width <= width + slack
        assert block.y >= 0 and block.y + block.height <= height + slack
    for i, a in enumerate(blocks):
        for b in blocks[i + 1 :]:
            assert (
                a.x + a.width <= b.x + slack
                or b.x + b.width <= a.x + slack
                or a.y + a.height <= b.y + slack
                or b.y + b.height <= a.y + slack
            )
    return blocks


def test_example_from_the_paper():
    blocks = check([6, 6, 4, 3, 2, 2, 1], 6, 4)
    first, second, third = blocks[:3]
    assert (first.width, first.height) == pytest.approx((3, 2))
    assert (second.width, second.height) == pytest.approx((3, 2))
    assert (third.x, third.y) == pytest.approx((3, 0))


@pytest.mark.parametrize("shape", [(800, 600), (30, 2000), (2000, 1)])
def test_random_sizes_in_any_order(shape):
    generator = random.Random(4)
    check([generator.randint(1, 10**12) for _ in range(120)], *shape)


def test_tiny_items_next_to_a_huge_one_keep_their_area():
    check([1, 10**15, 3, 7 * 10**14, 1], 1200, 700)


def test_equal_sizes_become_squares():
    for block in check([5] * 16, 400, 400):
        assert (block.width, block.height) == pytest.approx((100, 100))


def test_edge_cases():
    assert squarify([], 10, 10) == []
    assert squarify([0, 0], 10, 10) == [EMPTY, EMPTY]
    assert squarify([7], 10, 5) == [Block(0.0, 0.0, 10.0, 5.0)]
    assert squarify([1, 2], 0, 10) == squarify([1, 2], 10, 0) == [EMPTY, EMPTY]
    assert squarify([0, 4, 0], 10, 5) == [EMPTY, Block(0.0, 0.0, 10.0, 5.0), EMPTY]
