from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from google.genai import errors

from backend.app import gemini_analysis


VALID_RESEARCH = {
    "swot": {
        "strengths": [{"point": "Trend is rising.", "evidence": "Trend: Rising"}],
        "weaknesses": [],
        "opportunities": [],
        "threats": [],
    },
    "trade_plan": [
        {"check": "Confirm the weekly trend.", "status": "met", "evidence": "Trend: Rising"}
    ],
}
VALID_RESEARCH_TEXT = json.dumps(VALID_RESEARCH)


def test_generate_stock_analysis_sends_complete_context_without_storing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    request_arguments: dict[str, object] = {}
    attempted_models: list[str] = []
    client_closed = False

    class FakeInteractions:
        def create(self, **kwargs: object) -> SimpleNamespace:
            request_arguments.update(kwargs)
            attempted_models.append(str(kwargs["model"]))
            return SimpleNamespace(output_text=VALID_RESEARCH_TEXT)

    class FakeClient:
        interactions = FakeInteractions()

        def __init__(self, *, api_key: str) -> None:
            assert api_key == "test-key"

        def close(self) -> None:
            nonlocal client_closed
            client_closed = True

    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    monkeypatch.delenv("GEMINI_MODEL", raising=False)
    monkeypatch.delenv("GEMINI_FALLBACK_MODELS", raising=False)
    monkeypatch.delenv("GEMINI_TEMPERATURE", raising=False)
    monkeypatch.setattr(gemini_analysis, "load_course_text", lambda: "Complete course")
    monkeypatch.setattr(gemini_analysis.genai, "Client", FakeClient)

    result = gemini_analysis.generate_stock_analysis(
        {"symbol": "TEST", "analysis_sections": [{"title": "Trend"}]},
    )

    request_data = json.loads(str(request_arguments["input"]))
    assert request_data["complete_course_textbook"] == "Complete course"
    assert request_data["stock_report"]["symbol"] == "TEST"
    assert set(request_data) == {"stock_report", "complete_course_textbook"}
    assert request_arguments["store"] is False
    assert request_arguments["generation_config"] == {"temperature": 0.15}
    assert attempted_models == ["gemini-4-hydrogen"]
    assert result == {
        **VALID_RESEARCH,
        "model_used": "gemini-4-hydrogen",
    }
    assert client_closed


def test_generate_stock_analysis_requires_api_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)

    with pytest.raises(gemini_analysis.GeminiNotConfigured):
        gemini_analysis.generate_stock_analysis({"symbol": "TEST"})


def test_model_chain_prioritizes_valid_override_and_excludes_unapproved_models(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("GEMINI_MODEL", "gemini-3.8-flash")
    monkeypatch.setenv(
        "GEMINI_FALLBACK_MODELS",
        "gemini-3.5-flash-lite,gemini-4-argon,gemini-3.8-flash",
    )

    assert gemini_analysis._model_chain() == (
        "gemini-3.8-flash",
        "gemini-3.5-flash-lite",
        "gemini-4-hydrogen",
    )


def test_model_chain_ignores_unapproved_primary(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("GEMINI_MODEL", "gemini-4-argon")
    monkeypatch.delenv("GEMINI_FALLBACK_MODELS", raising=False)

    assert gemini_analysis._model_chain() == gemini_analysis.FREE_TIER_MODEL_ORDER


def test_generate_stock_analysis_falls_back_on_quota_and_unavailable_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    attempted_models: list[str] = []
    client_closed = False

    class FakeInteractions:
        def create(self, **kwargs: object) -> SimpleNamespace:
            model = str(kwargs["model"])
            attempted_models.append(model)
            if model == "gemini-4-hydrogen":
                raise errors.APIError(
                    429, {"error": {"status": "RESOURCE_EXHAUSTED"}}
                )
            if model == "gemini-3.8-flash":
                raise errors.APIError(503, {"error": {"status": "UNAVAILABLE"}})
            return SimpleNamespace(output_text=VALID_RESEARCH_TEXT)

    class FakeClient:
        interactions = FakeInteractions()

        def __init__(self, *, api_key: str) -> None:
            assert api_key == "test-key"

        def close(self) -> None:
            nonlocal client_closed
            client_closed = True

    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    monkeypatch.delenv("GEMINI_MODEL", raising=False)
    monkeypatch.delenv("GEMINI_FALLBACK_MODELS", raising=False)
    monkeypatch.setattr(gemini_analysis, "load_course_text", lambda: "Complete course")
    monkeypatch.setattr(gemini_analysis.genai, "Client", FakeClient)

    result = gemini_analysis.generate_stock_analysis({"symbol": "TEST"})

    assert attempted_models == list(gemini_analysis.FREE_TIER_MODEL_ORDER)
    assert result == {
        **VALID_RESEARCH,
        "model_used": "gemini-3.5-flash-lite",
    }
    assert client_closed


@pytest.mark.parametrize("status_code", [400, 401, 403])
def test_non_retriable_api_error_stops_fallback_and_explains_credentials(
    monkeypatch: pytest.MonkeyPatch,
    status_code: int,
) -> None:
    attempted_models: list[str] = []

    class FakeInteractions:
        def create(self, **kwargs: object) -> SimpleNamespace:
            attempted_models.append(str(kwargs["model"]))
            raise errors.APIError(
                status_code, {"error": {"status": "PERMISSION_DENIED"}}
            )

    class FakeClient:
        interactions = FakeInteractions()

        def __init__(self, *, api_key: str) -> None:
            assert api_key == "test-key"

        def close(self) -> None:
            pass

    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    monkeypatch.delenv("GEMINI_MODEL", raising=False)
    monkeypatch.delenv("GEMINI_FALLBACK_MODELS", raising=False)
    monkeypatch.setattr(gemini_analysis, "load_course_text", lambda: "Complete course")
    monkeypatch.setattr(gemini_analysis.genai, "Client", FakeClient)

    with pytest.raises(gemini_analysis.GeminiAnalysisError, match="GEMINI_API_KEY"):
        gemini_analysis.generate_stock_analysis({"symbol": "TEST"})

    assert attempted_models == ["gemini-4-hydrogen"]


def test_all_transient_model_errors_are_reported(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class FakeInteractions:
        def create(self, **kwargs: object) -> SimpleNamespace:
            raise errors.APIError(503, {"error": {"status": "UNAVAILABLE"}})

    class FakeClient:
        interactions = FakeInteractions()

        def __init__(self, *, api_key: str) -> None:
            assert api_key == "test-key"

        def close(self) -> None:
            pass

    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    monkeypatch.delenv("GEMINI_MODEL", raising=False)
    monkeypatch.delenv("GEMINI_FALLBACK_MODELS", raising=False)
    monkeypatch.setattr(gemini_analysis, "load_course_text", lambda: "Complete course")
    monkeypatch.setattr(gemini_analysis.genai, "Client", FakeClient)

    with pytest.raises(
        gemini_analysis.GeminiAnalysisError,
        match="All approved Free Tier Gemini models",
    ):
        gemini_analysis.generate_stock_analysis({"symbol": "TEST"})


def test_generation_temperature_must_be_within_supported_range(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    monkeypatch.setenv("GEMINI_TEMPERATURE", "2.1")

    with pytest.raises(gemini_analysis.GeminiAnalysisError, match="GEMINI_TEMPERATURE"):
        gemini_analysis.generate_stock_analysis({"symbol": "TEST"})


def test_generation_temperature_is_configurable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("GEMINI_TEMPERATURE", "0.2")

    assert gemini_analysis._generation_temperature() == 0.2


def test_generate_stock_analysis_rejects_malformed_structured_output(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class FakeInteractions:
        def create(self, **kwargs: object) -> SimpleNamespace:
            return SimpleNamespace(output_text='{"swot": {}, "trade_plan": []}')

    class FakeClient:
        interactions = FakeInteractions()

        def __init__(self, *, api_key: str) -> None:
            assert api_key == "test-key"

        def close(self) -> None:
            pass

    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    monkeypatch.delenv("GEMINI_MODEL", raising=False)
    monkeypatch.delenv("GEMINI_FALLBACK_MODELS", raising=False)
    monkeypatch.setattr(gemini_analysis, "load_course_text", lambda: "Complete course")
    monkeypatch.setattr(gemini_analysis.genai, "Client", FakeClient)

    with pytest.raises(gemini_analysis.GeminiAnalysisError, match="SWOT strengths"):
        gemini_analysis.generate_stock_analysis({"symbol": "TEST"})
