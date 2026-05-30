"""
bidmind_tender_analyst — standalone tender document analysis module

Public API:
    analyze_tender(tender_text, llm_port) -> TenderAnalysisResult
"""
from .types import (
    TenderAnalysisResult,
    QualificationItem,
    QualificationRef,
    EligibilityItem,
    ScoringItem,
    Disqualifier,
    FormatSpec,
)
from .analyzer import analyze_tender
from .llm_port import LLMPort
from .llm_adapters import create_llm_port, AnthropicLLMPort, DeepSeekLLMPort

__all__ = [
    "analyze_tender",
    "create_llm_port",
    "AnthropicLLMPort",
    "DeepSeekLLMPort",
    "TenderAnalysisResult",
    "QualificationItem",
    "QualificationRef",
    "EligibilityItem",
    "ScoringItem",
    "Disqualifier",
    "FormatSpec",
    "LLMPort",
]
