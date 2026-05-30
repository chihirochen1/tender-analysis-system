"""bidmind_tender_analyst.analyzer 单元测试 —— 零主仓库依赖。"""
from __future__ import annotations

import json
import pytest

from bidmind_tender_analyst.analyzer import analyze_tender, _parse_json, _build_result
from bidmind_tender_analyst.types import TenderAnalysisResult


# ── Mock LLM ──────────────────────────────────────────────────────────────────

class MockLLMPort:
    """确定性 Mock：返回固定 JSON 响应。"""

    def __init__(self, response: str):
        self._response = response

    async def acreate(self, messages, system, max_tokens=8000) -> str:
        return self._response


# ── 完整样本（覆盖所有新字段）────────────────────────────────────────────────

SAMPLE_LLM_RESPONSE = json.dumps({
    "title": "某市政道路改造工程招标",
    "deadline": "2026年6月30日 14:00",
    "budget": "人民币500万元",
    "project_type": "工程",
    "procurement_method": "公开招标",
    "bid_bond": "人民币10万元",
    "performance_bond": "合同价款的5%",
    "bidder_qualification_summary": "投标人须具备市政公用工程施工总承包二级及以上资质，并在人员、业绩、财务等方面满足本章要求。",
    "required_qualifications": [
        {
            "id": "Q001",
            "category": "enterprise_cert",
            "name": "建筑业企业资质证书（市政公用工程施工总承包二级及以上）",
            "grade": "市政公用工程施工总承包二级及以上",
            "quantity": 1,
            "purpose": "eligibility",
            "necessity": "fatal_risk",
            "score_weight": 0.0,
            "source": "第二章 投标须知 2.1",
            "linked_scoring_items": [],
            "linked_eligibility_ids": []
        },
        {
            "id": "Q002",
            "category": "personnel_cert",
            "name": "项目经理建造师注册证书",
            "grade": "二级及以上（一级加分）",
            "quantity": 1,
            "purpose": "both",
            "necessity": "fatal_risk",
            "score_weight": 10.0,
            "source": "第二章 2.1 + 第三章 3.3",
            "linked_scoring_items": [],
            "linked_eligibility_ids": []
        },
        {
            "id": "Q003",
            "category": "system_cert",
            "name": "ISO 9001质量管理体系认证证书",
            "grade": "",
            "quantity": 1,
            "purpose": "scoring",
            "necessity": "bonus",
            "score_weight": 5.0,
            "source": "第三章 评分标准 3.4",
            "linked_scoring_items": [],
            "linked_eligibility_ids": []
        },
        {
            "id": "Q004",
            "category": "performance",
            "name": "近三年类似市政工程业绩合同及验收报告",
            "grade": "合同额不低于200万元",
            "quantity": 3,
            "purpose": "scoring",
            "necessity": "bonus",
            "score_weight": 20.0,
            "source": "第三章 评分标准 3.2",
            "linked_scoring_items": [],
            "linked_eligibility_ids": []
        },
        {
            "id": "Q005",
            "category": "financial",
            "name": "近三年经审计的财务报告",
            "grade": "",
            "quantity": 1,
            "purpose": "eligibility",
            "necessity": "required",
            "score_weight": 0.0,
            "source": "第二章 投标须知 2.3",
            "linked_scoring_items": [],
            "linked_eligibility_ids": []
        }
    ],
    "eligibility_checks": [
        {
            "audit_type": "form_check",
            "requirement": "投标文件正本一份、副本三份，封面加盖公章并由法定代表人或授权代理人签字",
            "required_qualification_ids": [],
            "source": "第二章 投标须知 4.1",
            "consequence": "废标"
        },
        {
            "audit_type": "qualification_check",
            "requirement": "投标人须具备市政公用工程施工总承包二级及以上资质，项目经理须为本企业注册的二级及以上建造师",
            "required_qualification_ids": ["Q001", "Q002"],
            "source": "第二章 投标须知 2.1",
            "consequence": "废标"
        },
        {
            "audit_type": "response_check",
            "requirement": "投标报价不得超过招标控制价，超出则作废标处理",
            "required_qualification_ids": [],
            "source": "第二章 投标须知 3.2",
            "consequence": "废标"
        }
    ],
    "scoring_matrix": [
        {
            "item": "企业业绩",
            "max_score": 20,
            "criteria": "近三年承接类似市政工程不少于3项（合同额不低于200万元），每项得5分，最高20分",
            "source": "第三章 评分标准 3.2",
            "score_dimension": "performance",
            "required_qualifications": [
                {
                    "qualification_id": "Q004",
                    "name": "近三年类似市政工程业绩合同及验收报告",
                    "grade_or_quantity": "3项及以上",
                    "is_required_for_score": True,
                    "contributes_to_score": 20.0
                }
            ]
        },
        {
            "item": "项目经理资质",
            "max_score": 10,
            "criteria": "持有一级建造师证书得10分，二级建造师证书得5分",
            "source": "第三章 评分标准 3.3",
            "score_dimension": "qualification",
            "required_qualifications": [
                {
                    "qualification_id": "Q002",
                    "name": "项目经理建造师注册证书",
                    "grade_or_quantity": "一级",
                    "is_required_for_score": False,
                    "contributes_to_score": 10.0
                }
            ]
        },
        {
            "item": "技术实力",
            "max_score": 15,
            "criteria": "持有ISO 9001认证得5分；近三年获得省级及以上工程质量奖得10分",
            "source": "第三章 评分标准 3.4",
            "score_dimension": "technical",
            "required_qualifications": [
                {
                    "qualification_id": "Q003",
                    "name": "ISO 9001质量管理体系认证证书",
                    "grade_or_quantity": "有效期内",
                    "is_required_for_score": False,
                    "contributes_to_score": 5.0
                },
                {
                    "qualification_id": "Q006",
                    "name": "省级及以上工程质量奖证书",
                    "grade_or_quantity": "省级及以上",
                    "is_required_for_score": False,
                    "contributes_to_score": 10.0
                }
            ]
        }
    ],
    "required_chapters": [
        "投标函",
        "法定代表人授权书",
        "投标保证金",
        "企业资质证明",
        "技术方案",
        "商务报价"
    ],
    "disqualifiers": [
        {
            "rule": "投标人未提交投标保证金的，其投标文件作废标处理",
            "risk": "fatal",
            "source": "第二章 投标须知 2.5"
        },
        {
            "rule": "投标报价超过招标控制价的，其投标文件作废标处理",
            "risk": "fatal",
            "source": "第二章 投标须知 3.2"
        }
    ],
    "format_rules": [
        "投标文件正本一份，副本三份",
        "文件采用A4纸打印，正文字体宋体小四号"
    ],
    "format_spec": {
        "body_font": "宋体",
        "body_font_size": 12,
        "line_spacing": 1.5,
        "margin_left": 2.5,
        "margin_right": 2.5,
        "heading1_font": "黑体",
        "heading1_size": 16
    }
}, ensure_ascii=False)


# ── 旧测试（保留，部分加新断言）──────────────────────────────────────────────

@pytest.mark.asyncio
async def test_analyze_tender_returns_correct_title():
    port = MockLLMPort(SAMPLE_LLM_RESPONSE)
    result = await analyze_tender("招标文件正文内容...", port)
    assert result.title == "某市政道路改造工程招标"


@pytest.mark.asyncio
async def test_analyze_tender_scoring_matrix():
    port = MockLLMPort(SAMPLE_LLM_RESPONSE)
    result = await analyze_tender("招标文件正文内容...", port)
    assert len(result.scoring_matrix) == 3
    assert result.scoring_matrix[0].item == "企业业绩"
    assert result.scoring_matrix[0].max_score == 20.0
    assert result.scoring_matrix[1].max_score == 10.0


@pytest.mark.asyncio
async def test_analyze_tender_required_chapters():
    port = MockLLMPort(SAMPLE_LLM_RESPONSE)
    result = await analyze_tender("招标文件正文内容...", port)
    assert len(result.required_chapters) == 6
    assert "投标函" in result.required_chapters


@pytest.mark.asyncio
async def test_analyze_tender_disqualifiers():
    port = MockLLMPort(SAMPLE_LLM_RESPONSE)
    result = await analyze_tender("招标文件正文内容...", port)
    # 原始 2 条 + 后处理从 qualification_check 自动生成 1 条
    assert len(result.disqualifiers) >= 2
    assert any(d.risk == "fatal" for d in result.disqualifiers)


@pytest.mark.asyncio
async def test_analyze_tender_qualifications():
    port = MockLLMPort(SAMPLE_LLM_RESPONSE)
    result = await analyze_tender("招标文件正文内容...", port)
    # Q006（省级奖项）由后处理从 scoring 补全，所以总数 >= 5
    assert len(result.required_qualifications) >= 5
    mandatory = [q for q in result.required_qualifications if q.is_mandatory]
    assert len(mandatory) >= 1
    # 验证新字段
    q001 = next(q for q in result.required_qualifications if q.id == "Q001")
    assert q001.purpose in ("eligibility", "both")
    assert q001.id.startswith("Q")


@pytest.mark.asyncio
async def test_analyze_tender_format_spec():
    port = MockLLMPort(SAMPLE_LLM_RESPONSE)
    result = await analyze_tender("招标文件正文内容...", port)
    assert result.format_spec is not None
    assert result.format_spec.body_font == "宋体"
    assert result.format_spec.body_font_size == 12
    assert result.format_spec.line_spacing == 1.5


@pytest.mark.asyncio
async def test_analyze_tender_preserves_raw_text():
    port = MockLLMPort(SAMPLE_LLM_RESPONSE)
    text = "招标文件正文内容..."
    result = await analyze_tender(text, port)
    assert result.raw_text == text


@pytest.mark.asyncio
async def test_analyze_tender_raises_on_empty_text():
    port = MockLLMPort(SAMPLE_LLM_RESPONSE)
    with pytest.raises(ValueError, match="empty"):
        await analyze_tender("", port)

    with pytest.raises(ValueError, match="empty"):
        await analyze_tender("   ", port)


@pytest.mark.asyncio
async def test_analyze_tender_handles_malformed_json():
    """LLM 返回乱码 —— 应 fallback 到空结果，不崩溃。"""
    port = MockLLMPort("这不是JSON，LLM出错了")
    result = await analyze_tender("招标文件正文内容...", port)
    assert isinstance(result, TenderAnalysisResult)
    assert result.title == "未知项目"
    assert result.scoring_matrix == []


@pytest.mark.asyncio
async def test_analyze_tender_handles_json_with_markdown_fence():
    """LLM 用 ```json ... ``` 包裹 —— 应正常解析。"""
    wrapped = f"```json\n{SAMPLE_LLM_RESPONSE}\n```"
    port = MockLLMPort(wrapped)
    result = await analyze_tender("招标文件正文内容...", port)
    assert result.title == "某市政道路改造工程招标"


# ── 新测试：资格审查独立维度 ──────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_eligibility_checks_extracted():
    """资格审查应独立解析为 3 类 audit_type。"""
    port = MockLLMPort(SAMPLE_LLM_RESPONSE)
    result = await analyze_tender("招标文件正文内容...", port)
    assert len(result.eligibility_checks) == 3
    audit_types = {e.audit_type for e in result.eligibility_checks}
    assert audit_types == {"form_check", "qualification_check", "response_check"}


@pytest.mark.asyncio
async def test_eligibility_links_to_qualification_ids():
    """eligibility.required_qualification_ids 应指向中央表中有效的 id。"""
    port = MockLLMPort(SAMPLE_LLM_RESPONSE)
    result = await analyze_tender("招标文件正文内容...", port)
    qual_ids = {q.id for q in result.required_qualifications}
    for e in result.eligibility_checks:
        for qid in e.required_qualification_ids:
            assert qid in qual_ids, f"eligibility 引用了不存在的资质 id: {qid}"


# ── 新测试：项目元信息 ────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_project_metadata_fields():
    """项目元信息字段应正确提取。"""
    port = MockLLMPort(SAMPLE_LLM_RESPONSE)
    result = await analyze_tender("招标文件正文内容...", port)
    assert result.project_type == "工程"
    assert result.procurement_method == "公开招标"
    assert result.bid_bond == "人民币10万元"
    assert result.performance_bond == "合同价款的5%"
    assert "资质" in result.bidder_qualification_summary


# ── 新测试：中央资质索引 ──────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_all_qualifications_have_unique_id():
    """每条 QualificationItem 都应有 Qxxx 格式且全局唯一的 id。"""
    port = MockLLMPort(SAMPLE_LLM_RESPONSE)
    result = await analyze_tender("招标文件正文内容...", port)
    ids = [q.id for q in result.required_qualifications]
    assert all(id_.startswith("Q") and id_[1:].isdigit() for id_ in ids), \
        f"存在非 Qxxx 格式的 id: {ids}"
    assert len(ids) == len(set(ids)), f"存在重复 id: {ids}"


@pytest.mark.asyncio
async def test_qualification_purpose_field():
    """purpose 字段应在枚举范围内，both 类资质应同时被两端引用。"""
    port = MockLLMPort(SAMPLE_LLM_RESPONSE)
    result = await analyze_tender("招标文件正文内容...", port)
    valid_purposes = {"eligibility", "scoring", "both"}
    for q in result.required_qualifications:
        assert q.purpose in valid_purposes, f"Q{q.id} purpose={q.purpose} 不合法"

    # Q002（项目经理建造师）应为 both
    q002 = next((q for q in result.required_qualifications if q.id == "Q002"), None)
    assert q002 is not None
    assert q002.purpose == "both"
    assert len(q002.linked_scoring_items) > 0
    assert len(q002.linked_eligibility_ids) > 0


# ── 新测试：一条多证 ──────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_scoring_item_with_multiple_qualifications():
    """技术实力评分项应关联多条资质（一条多证）。"""
    port = MockLLMPort(SAMPLE_LLM_RESPONSE)
    result = await analyze_tender("招标文件正文内容...", port)
    tech = next((s for s in result.scoring_matrix if s.item == "技术实力"), None)
    assert tech is not None
    assert len(tech.required_qualifications) >= 2, \
        f"技术实力评分项应有 ≥2 条资质引用，实际: {len(tech.required_qualifications)}"


# ── 新测试：双向回填 ──────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_qualification_linked_scoring_items_populated():
    """QualificationItem.linked_scoring_items 应被反向回填。"""
    port = MockLLMPort(SAMPLE_LLM_RESPONSE)
    result = await analyze_tender("招标文件正文内容...", port)
    q004 = next((q for q in result.required_qualifications if q.id == "Q004"), None)
    assert q004 is not None
    assert "企业业绩" in q004.linked_scoring_items


@pytest.mark.asyncio
async def test_scoring_qualification_id_resolved():
    """ScoringItem.required_qualifications[].qualification_id 应全部能在中央表查到。"""
    port = MockLLMPort(SAMPLE_LLM_RESPONSE)
    result = await analyze_tender("招标文件正文内容...", port)
    qual_ids = {q.id for q in result.required_qualifications}
    for s in result.scoring_matrix:
        for ref in s.required_qualifications:
            assert ref.qualification_id in qual_ids, \
                f"评分项 '{s.item}' 引用了不存在的资质 id: {ref.qualification_id}"


# ── 新测试：后处理自动补全 ────────────────────────────────────────────────────

# 裁剪样本：required_qualifications 故意不含"省级及以上工程质量奖证书"（Q006）
# 但 scoring_matrix 的"技术实力"评分项引用了它，验证后处理能自动补全
_MISSING_QUAL_RESPONSE = json.dumps({
    "title": "测试项目",
    "deadline": "",
    "budget": "",
    "project_type": "",
    "procurement_method": "",
    "bid_bond": "",
    "performance_bond": "",
    "bidder_qualification_summary": "",
    "required_qualifications": [
        {
            "id": "Q001",
            "category": "system_cert",
            "name": "ISO 9001质量管理体系认证证书",
            "grade": "",
            "quantity": 1,
            "purpose": "scoring",
            "necessity": "bonus",
            "score_weight": 5.0,
            "source": "3.4",
            "linked_scoring_items": [],
            "linked_eligibility_ids": []
        }
        # 故意缺少"省级及以上工程质量奖证书"
    ],
    "eligibility_checks": [],
    "scoring_matrix": [
        {
            "item": "技术实力",
            "max_score": 15,
            "criteria": "持有ISO 9001认证得5分；近三年获得省级及以上工程质量奖得10分",
            "source": "3.4",
            "score_dimension": "technical",
            "required_qualifications": [
                {
                    "qualification_id": "Q001",
                    "name": "ISO 9001质量管理体系认证证书",
                    "grade_or_quantity": "",
                    "is_required_for_score": False,
                    "contributes_to_score": 5.0
                },
                {
                    "qualification_id": "",
                    "name": "省级及以上工程质量奖证书",
                    "grade_or_quantity": "省级及以上",
                    "is_required_for_score": False,
                    "contributes_to_score": 10.0
                }
            ]
        }
    ],
    "required_chapters": [],
    "disqualifiers": [],
    "format_rules": [],
    "format_spec": None
}, ensure_ascii=False)


@pytest.mark.asyncio
async def test_autofill_missing_qualification_from_scoring():
    """LLM 遗漏的资质应由后处理从评分项自动补全到中央表。"""
    port = MockLLMPort(_MISSING_QUAL_RESPONSE)
    result = await analyze_tender("招标文件正文内容...", port)
    names = [q.name for q in result.required_qualifications]
    assert any("工程质量奖" in name for name in names), \
        f"后处理未补全'省级及以上工程质量奖证书'，当前资质表: {names}"
    # 补全的资质应为 scoring 用途
    award_q = next(q for q in result.required_qualifications if "工程质量奖" in q.name)
    assert award_q.purpose == "scoring"
    assert award_q.necessity == "bonus"


# ── 新测试：fatal eligibility → disqualifier 自动生成 ────────────────────────

@pytest.mark.asyncio
async def test_autofill_disqualifier_from_fatal_eligibility():
    """qualification_check 类资格审查项应自动生成对应废标条款。"""
    port = MockLLMPort(SAMPLE_LLM_RESPONSE)
    result = await analyze_tender("招标文件正文内容...", port)
    # 原始 disqualifiers 有 2 条，qualification_check 有 1 条 → 应自动补 1 条
    auto_rules = [d.rule for d in result.disqualifiers if d.rule.startswith("未满足资格审查要求")]
    assert len(auto_rules) >= 1, "未自动生成资格审查对应的废标条款"
    assert all(d.risk == "fatal" for d in result.disqualifiers if d.rule.startswith("未满足资格审查要求"))


# ── 新测试：兼容性 ────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_legacy_is_mandatory_inferred_from_purpose():
    """purpose=eligibility/both → is_mandatory=True；purpose=scoring → False。"""
    port = MockLLMPort(SAMPLE_LLM_RESPONSE)
    result = await analyze_tender("招标文件正文内容...", port)
    for q in result.required_qualifications:
        if q.purpose in ("eligibility", "both"):
            assert q.is_mandatory is True, \
                f"Q{q.id} purpose={q.purpose} 但 is_mandatory=False"
        elif q.purpose == "scoring":
            assert q.is_mandatory is False, \
                f"Q{q.id} purpose=scoring 但 is_mandatory=True"


# ── _parse_json 单元测试 ──────────────────────────────────────────────────────

def test_parse_json_clean():
    assert _parse_json('{"a": 1}') == {"a": 1}


def test_parse_json_with_fence():
    assert _parse_json('```json\n{"a": 1}\n```') == {"a": 1}


def test_parse_json_with_prefix_text():
    assert _parse_json('Here is the result:\n{"a": 1}') == {"a": 1}


def test_parse_json_fallback():
    assert _parse_json("not json at all", fallback={"default": True}) == {"default": True}


def test_parse_json_empty_fallback():
    assert _parse_json("", fallback={}) == {}


# ── 确定性验证 ────────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_same_input_produces_same_output():
    """同一输入调用两次，后处理结果必须完全一致（验证确定性）。"""
    port = MockLLMPort(SAMPLE_LLM_RESPONSE)
    text = "招标文件正文内容..."

    r1 = await analyze_tender(text, port)
    r2 = await analyze_tender(text, port)

    # 资质清单：数量和名称完全一致
    names1 = sorted(q.name for q in r1.required_qualifications)
    names2 = sorted(q.name for q in r2.required_qualifications)
    assert names1 == names2, f"资质清单不一致:\n第1次: {names1}\n第2次: {names2}"

    # 评分项：数量和名称完全一致
    items1 = sorted(s.item for s in r1.scoring_matrix)
    items2 = sorted(s.item for s in r2.scoring_matrix)
    assert items1 == items2, f"评分项不一致:\n第1次: {items1}\n第2次: {items2}"

    # 资格审查：数量一致
    assert len(r1.eligibility_checks) == len(r2.eligibility_checks)
