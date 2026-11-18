import unittest

from rag.pipeline import RAGPipeline
from schemas.chat import AnswerPoint, StructuredAnswer
from api.main import validate_answer_sources


class StructuredAnswerTests(unittest.TestCase):
    def test_render_normal(self):
        answer = StructuredAnswer(found=True, summary="A direct answer.", points=[
            AnswerPoint(heading="First point", detail="Supported detail.", source_ids=[1, 2])
        ])
        self.assertEqual(RAGPipeline.render(answer, [object(), object()]),
                         "A direct answer.\n1. First point: Supported detail.\n   Sources: [Source 1], [Source 2]")

    def test_render_not_found(self):
        self.assertEqual(RAGPipeline.render(StructuredAnswer(found=False, summary="", points=[]), []),
                         "I couldn't find the answer in the uploaded document.")

    def test_render_out_of_range(self):
        answer = StructuredAnswer(found=True, summary="Answer.", points=[
            AnswerPoint(heading="Point", detail="Detail.", source_ids=[0, 2, 99])
        ])
        self.assertEqual(RAGPipeline.render(answer, [object()]), "Answer.\n1. Point: Detail.")

    def test_source_validation(self):
        answer = validate_answer_sources({
            "found": True,
            "summary": " Answer ",
            "points": [{"heading": "Point", "detail": "Detail", "source_ids": [1, 1, 3, -1]}],
        }, 2)
        self.assertTrue(answer.found)
        self.assertEqual(answer.summary, "Answer")
        self.assertEqual(answer.points[0].source_ids, [1])

    def test_not_found_discards_model_points_and_summary(self):
        answer = validate_answer_sources({
            "found": False,
            "summary": "A fabricated answer",
            "points": [{"heading": "Claim", "detail": "Unsupported", "source_ids": [1]}],
        }, 1)
        self.assertEqual(answer, StructuredAnswer(found=False, summary="", points=[]))

    def test_invalid_only_sources_drop_points_and_become_not_found(self):
        answer = validate_answer_sources({
            "found": True,
            "summary": "Claim",
            "points": [
                {"heading": "Unsupported", "detail": "No real source", "source_ids": [0, -1, 2]},
                {"heading": "Also unsupported", "detail": "No source", "source_ids": []},
            ],
        }, 1)
        self.assertFalse(answer.found)
        self.assertEqual(answer.points, [])

    def test_malformed_or_extra_model_output_falls_back_safely(self):
        malformed = [None, [], {"found": "yes", "summary": "x", "points": []}]
        malformed.append({
            "found": True,
            "summary": "Claim",
            "points": [{"heading": "Claim", "detail": "Text", "source_ids": [1], "extra": "ignored?"}],
        })
        for raw in malformed:
            with self.subTest(raw_type=type(raw).__name__):
                self.assertEqual(
                    validate_answer_sources(raw, 1),
                    StructuredAnswer(found=False, summary="", points=[]),
                )

    def test_empty_results_or_empty_answer_becomes_not_found(self):
        supported = {
            "found": True,
            "summary": "Claim",
            "points": [{"heading": "Claim", "detail": "Text", "source_ids": [1]}],
        }
        self.assertFalse(validate_answer_sources(supported, 0).found)
        self.assertFalse(validate_answer_sources({"found": True, "summary": "", "points": []}, 1).found)

    def test_hostile_text_remains_plain_text_in_canonical_answer(self):
        hostile = '<img src=x onerror="alert(1)">'
        validated = validate_answer_sources({
            "found": True,
            "summary": hostile,
            "points": [{"heading": "Literal", "detail": hostile, "source_ids": [1]}],
        }, 1)
        rendered = RAGPipeline.render(validated, [object()])
        self.assertEqual(validated.summary, hostile)
        self.assertIn(hostile, rendered)
        self.assertEqual(validated.points[0].detail, hostile)


if __name__ == "__main__":
    unittest.main()
