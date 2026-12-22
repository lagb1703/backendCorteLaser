"""Los ángulos que el frente envía: rango, resolución y identidad del doblez."""

import pytest
from fastapi import HTTPException

from src.FileModule.dtos import BendSelection, QuoteRequest


class TestBendSelection:
    def test_keeps_the_identity_of_the_glb_node(self):
        selection = BendSelection(part=1, bendLineIndex=2, occurrence=3, angle=90)

        assert selection.key == (1, 2, 3)
        assert selection.label == "1-2-3"

    @pytest.mark.parametrize("angle", [-180, -90, -0.5, 0, 0.5, 45, 90, 180])
    def test_accepts_any_angle_of_the_range(self, angle):
        assert BendSelection(part=0, bendLineIndex=0, occurrence=0, angle=angle).angle == angle

    @pytest.mark.parametrize("angle", [90.3, 90.7, -45.2, 0.2])
    def test_rounds_to_half_a_degree(self, angle):
        selection = BendSelection(part=0, bendLineIndex=0, occurrence=0, angle=angle)

        assert selection.angle == round(angle * 2) / 2

    @pytest.mark.parametrize("angle", [-180.5, 180.5, 360, -270])
    def test_rejects_angles_out_of_the_range(self, angle):
        with pytest.raises(HTTPException) as exc_info:
            BendSelection(part=0, bendLineIndex=0, occurrence=0, angle=angle)
        assert exc_info.value.status_code == 422
        assert "-180" in exc_info.value.detail

    @pytest.mark.parametrize("angle", [float("nan"), float("inf"), float("-inf")])
    def test_rejects_angles_that_are_not_a_number(self, angle):
        with pytest.raises(Exception):
            BendSelection(part=0, bendLineIndex=0, occurrence=0, angle=angle)

    def test_rejects_negative_indexes(self):
        with pytest.raises(Exception):
            BendSelection(part=-1, bendLineIndex=0, occurrence=0, angle=90)


class TestQuoteRequest:
    def test_bends_are_optional(self):
        quote = QuoteRequest(id="1", materialId="1", thicknessId="1", amount=1)

        assert quote.bends == []

    def test_rejects_a_non_positive_amount(self):
        with pytest.raises(Exception):
            QuoteRequest(id="1", materialId="1", thicknessId="1", amount=0)
