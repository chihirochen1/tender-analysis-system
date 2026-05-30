"""CLI entry point for standalone tender analysis.

Usage:
    python -m bidmind_tender_analyst path/to/tender.docx [--output result.json]
    bidmind-tender-analyst path/to/tender.docx [--output result.json]
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from pathlib import Path


def _parse_docx(file_path: str) -> str:
    """Extract text from DOCX/PDF. PoC: delegates to main repo document_parser."""
    try:
        sys.path.insert(0, str(Path(__file__).parent.parent.parent.parent.parent / "backend"))
        from core.document_parser import DocumentParser
        parser = DocumentParser()
        result = parser.parse(file_path)
        return result.get("text", "") if isinstance(result, dict) else str(result)
    except ImportError:
        # Fallback: plain text read (for .txt files in tests)
        with open(file_path, encoding="utf-8") as f:
            return f.read()


async def _run(input_path: str, output_path: str | None) -> None:
    from bidmind_tender_analyst import analyze_tender
    from bidmind_tender_analyst.llm_adapters import AnthropicLLMPort

    print(f"[bidmind-tender-analyst] Parsing: {input_path}", flush=True)
    text = _parse_docx(input_path)
    if not text.strip():
        print("ERROR: Could not extract text from file.", file=sys.stderr)
        sys.exit(1)

    print(f"[bidmind-tender-analyst] Analyzing {len(text)} chars...", flush=True)
    llm_port = AnthropicLLMPort()
    result = await analyze_tender(text, llm_port)

    output = {
        "title": result.title,
        "deadline": result.deadline,
        "budget": result.budget,
        "scoring_matrix": [
            {"item": s.item, "max_score": s.max_score, "criteria": s.criteria, "source": s.source}
            for s in result.scoring_matrix
        ],
        "required_chapters": result.required_chapters,
        "disqualifiers": [
            {"rule": d.rule, "risk": d.risk, "source": d.source}
            for d in result.disqualifiers
        ],
        "format_rules": result.format_rules,
        "format_spec": (
            {
                "body_font": result.format_spec.body_font,
                "body_font_size": result.format_spec.body_font_size,
                "line_spacing": result.format_spec.line_spacing,
                "margin_left": result.format_spec.margin_left,
                "margin_right": result.format_spec.margin_right,
                "heading1_font": result.format_spec.heading1_font,
                "heading1_size": result.format_spec.heading1_size,
            }
            if result.format_spec else None
        ),
        "required_qualifications": [
            {
                "category": q.category,
                "name": q.name,
                "grade": q.grade,
                "quantity": q.quantity,
                "is_mandatory": q.is_mandatory,
                "source": q.source,
                "score_weight": q.score_weight,
            }
            for q in result.required_qualifications
        ],
    }

    json_str = json.dumps(output, ensure_ascii=False, indent=2)

    if output_path:
        Path(output_path).write_text(json_str, encoding="utf-8")
        print(f"[bidmind-tender-analyst] Result saved to: {output_path}", flush=True)
    else:
        print(json_str)

    print(
        f"\nSummary: {result.title} | "
        f"scoring={len(result.scoring_matrix)} | "
        f"chapters={len(result.required_chapters)} | "
        f"disqualifiers={len(result.disqualifiers)} | "
        f"qualifications={len(result.required_qualifications)}",
        flush=True,
    )


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Analyze a tender document and output structured JSON."
    )
    parser.add_argument("input", help="Path to tender document (DOCX, PDF, or TXT)")
    parser.add_argument("--output", "-o", help="Output JSON file path (default: stdout)")
    args = parser.parse_args()

    if not os.path.exists(args.input):
        print(f"ERROR: File not found: {args.input}", file=sys.stderr)
        sys.exit(1)

    asyncio.run(_run(args.input, args.output))


if __name__ == "__main__":
    main()
