"""Independent DTO definitions for tender analysis results."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional


@dataclass
class QualificationRef:
    """评分项关联资质的引用。一个评分项可有多条 QualificationRef（一条多证）。"""
    qualification_id: str = ""
    name: str = ""
    grade_or_quantity: str = ""
    is_required_for_score: bool = True
    contributes_to_score: float = 0.0


@dataclass
class ScoringItem:
    item: str = ""
    max_score: float = 0.0
    criteria: str = ""
    source: str = ""
    score_dimension: str = "technical"
    # technical | commercial | qualification | performance | service | price
    required_qualifications: list[QualificationRef] = field(default_factory=list)


@dataclass
class Disqualifier:
    rule: str = ""
    risk: str = "fatal"
    source: str = ""


@dataclass
class EligibilityItem:
    """资格审查项 - 投标人参与投标的门槛条件。
    与 Disqualifier 的区别：本项描述'门槛是什么'，Disqualifier 描述'不满足会怎样'。
    """
    audit_type: str = "qualification_check"
    # form_check 形式审查 | qualification_check 资格审查 | response_check 响应性审查
    requirement: str = ""
    required_qualification_ids: list[str] = field(default_factory=list)
    source: str = ""
    consequence: str = "废标"


@dataclass
class QualificationItem:
    id: str = ""                        # 全局唯一，格式 Q001
    category: str = "enterprise_cert"
    # enterprise_cert  企业资质（建筑业资质、安全生产许可证等）
    # personnel_cert   人员资质（建造师、工程师、特种作业证）
    # performance      业绩证明（合同+验收报告）
    # equipment        设备清单（自有/租赁）
    # system_cert      体系认证（ISO 9001/14001/45001、CMMI、信息安全等保）
    # ip_cert          知识产权（软著、专利、商标）
    # award            荣誉奖项（鲁班奖、国优、省优）
    # financial        财务证明（审计报告、纳税证明、银行资信）
    # other            其他
    name: str = ""
    grade: str = ""
    quantity: int = 1
    is_mandatory: bool = False          # 兼容下游，由 purpose 推导
    source: str = ""
    score_weight: float = 0.0
    necessity: str = "required"         # fatal_risk | bonus | required（兼容下游）
    purpose: str = "eligibility"        # eligibility | scoring | both
    linked_scoring_items: list[str] = field(default_factory=list)
    linked_eligibility_ids: list[str] = field(default_factory=list)


@dataclass
class FormatSpec:
    body_font: str = ""
    body_font_size: int = 0
    line_spacing: float = 0.0
    margin_left: float = 0.0
    margin_right: float = 0.0
    heading1_font: str = ""
    heading1_size: int = 0


@dataclass
class TenderAnalysisResult:
    title: str = ""
    deadline: str = ""
    budget: str = ""
    project_type: str = ""              # 工程 / 货物 / 服务 / 政府采购 / PPP
    procurement_method: str = ""        # 公开招标 / 邀请招标 / 竞争性磋商 / 竞争性谈判 / 询价 / 单一来源
    bid_bond: str = ""                  # 投标保证金（原文）
    performance_bond: str = ""          # 履约保证金（原文）
    bidder_qualification_summary: str = ""  # 资格条件概述原文段落
    scoring_matrix: list[ScoringItem] = field(default_factory=list)
    eligibility_checks: list[EligibilityItem] = field(default_factory=list)
    required_qualifications: list[QualificationItem] = field(default_factory=list)
    required_chapters: list[str] = field(default_factory=list)
    disqualifiers: list[Disqualifier] = field(default_factory=list)
    format_rules: list[str] = field(default_factory=list)
    format_spec: Optional[FormatSpec] = None
    raw_text: str = ""
