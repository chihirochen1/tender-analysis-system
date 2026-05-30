"""招标文件分析核心逻辑 —— 纯函数，无框架依赖。"""
from __future__ import annotations

import json
import os
import re
from typing import Any

from .llm_port import LLMPort
from .types import (
    TenderAnalysisResult,
    ScoringItem,
    QualificationRef,
    Disqualifier,
    EligibilityItem,
    QualificationItem,
    FormatSpec,
)

EXTRACTION_PROMPT = """你是招投标文件分析师，从招标文件中**逐字提取**关键信息，严禁概括、改写或推测。

招标文件原文：
{tender_text}

【提取五大维度】
A. 项目元信息：title / deadline / budget / project_type / procurement_method
   / bid_bond / performance_bond / bidder_qualification_summary
B. 资格审查（eligibility_checks）：投标人参与投标的门槛条件，分三类：
   - form_check：形式审查（签章、密封、份数、装订）
   - qualification_check：资格审查（营业执照、资质等级、业绩门槛、人员配备、财务）
   - response_check：响应性审查（实质性条款响应、报价合规、工期合规）
C. 评分项（scoring_matrix）：所有有得分的条款，必须给出分值、原文细则、评分维度，
   并通过 required_qualifications[].qualification_id 关联到资质中央表。
D. 资质中央表（required_qualifications）：所有需提交的证书/资质/证明材料的**唯一索引**。
   每条必须有全局唯一 id（"Q" + 三位数字，从 Q001 开始）。
E. 废标条款（disqualifiers）+ 编制要求（format_rules / format_spec）

【提取顺序（重要）】
第一遍：先建立 required_qualifications 中央表，给每条材料分配 id（Q001, Q002, ...）。
第二遍：填写 eligibility_checks，通过 required_qualification_ids 引用第一遍的 id。
第三遍：填写 scoring_matrix，通过 required_qualifications[].qualification_id 引用第一遍的 id。
        若评分细则提到了第一遍未列出的材料，必须**回头补**到中央表，分配新 id。

【硬性规则】
1. 每条记录的原文字段（criteria / rule / source / requirement / name）必须为**原文字符串**，
   不得改写、翻译、概括。**资质名称（name 字段）必须与招标文件原文完全一致**，
   不得添加括号注释、不得合并或拆分名称（如原文是"建造师注册证书"就不能写成"建造师证书"）。
2. 分值字段必须为数字；无分值的条款放入 disqualifiers，不混入 scoring_matrix。
3. 资格审查 vs 废标条款 的区别：
   - eligibility_checks：投标人**资格门槛**（"必须具备 xxx"）
   - disqualifiers：**任何**导致废标的情形（"未提供 xxx 则废标"、"报价超预算则废标"等）
   - 任何 qualification_check 类型的资格审查项，必须同时在 disqualifiers 中生成一条对应记录。
4. required_qualifications 的 purpose 字段：
   - eligibility：仅用于资格审查
   - scoring：仅参与评分
   - both：既是资格门槛又是评分依据（**不要拆为两条**，用 both 表达）
5. required_qualifications 的 necessity 字段：
   - fatal_risk：不提供将导致废标
   - bonus：提供可获得加分（score_weight > 0）
   - required：必须提供但不直接废标
6. **关键约束**：每个 ScoringItem.criteria 中提到的资质材料必须在 required_qualifications
   中有对应条目。例如评分细则"持有一级建造师证书得 10 分"必须产生：
     a. required_qualifications 中一条含 id 的记录
     b. ScoringItem.required_qualifications 中一条 qualification_id 引用
   **严禁** ScoringItem.required_qualifications 为空列表——只要 criteria 中提到了任何
   证书、认证、业绩、奖项等材料，就必须在 required_qualifications 中列出对应引用。
   若某评分项确实不依赖任何可提交材料（如"报价最低得满分"），才允许为空列表。
7. **一条多证必须拆分为多条独立 ScoringItem**：若一条评分细则涉及多个独立的证明材料，
   必须拆成多条 ScoringItem，每条只对应一个资质材料，禁止在一条 ScoringItem 的
   required_qualifications 中列出多个不同名称的资质。拆分规则：
   - OR 关系（"A 或 B 或 C 得 X 分"）：拆成多条，每条 max_score 相同，
     criteria 中注明"与[其他选项]任选其一"
   - 累加关系（"每个 X 分，最多 Y 分"）：拆成多条，每条 max_score=X，
     criteria 中注明"最多累计 Y 分"
   - AND 关系（"A + B 共得 X 分"）：拆成多条，分值按原文分配或均分
   - 附加条件（"提供 A，且须满足条件 B"）：条件 B 若无独立分值则并入 A 的 criteria，
     不单独建 ScoringItem
   **【穷举要求】**：拆分时必须穷举原文中提到的**每一种**证书/材料，不得用"同理"、
   "以此类推"、"其余类似"等方式省略任何一条。提取前先在草稿中列出原文所有证书名称，
   确认数量后再逐一建 ScoringItem，数量必须与原文一致。
8. category 字段必须从枚举中选：
   enterprise_cert | personnel_cert | performance | equipment
   | system_cert | ip_cert | award | financial | other
9. score_dimension 字段必须从枚举中选：
   technical | commercial | qualification | performance | service | price
10. 必须返回**严格 JSON**，不要 ```json 包裹，不要解释，不要注释。

【拆分示范】
原文："3.3 项目经理：持一级建造师注册证书且具有市政专业的得 10 分，二级得 5 分。"
      "2.1 投标人须知：项目经理须为本企业注册的二级及以上建造师。"
应拆为：
- required_qualifications:
    {{"id":"Q005","category":"personnel_cert","name":"项目经理建造师注册证书",
      "grade":"二级及以上（一级加分）","quantity":1,"purpose":"both",
      "necessity":"fatal_risk","score_weight":10.0,"source":"3.3 + 2.1"}}
- eligibility_checks:
    {{"audit_type":"qualification_check","requirement":"项目经理须为本企业注册的二级及以上建造师",
      "required_qualification_ids":["Q005"],"source":"2.1","consequence":"废标"}}
- scoring_matrix:
    {{"item":"项目经理资质","max_score":10,"criteria":"持一级...得10分，二级得5分",
      "source":"3.3","score_dimension":"qualification",
      "required_qualifications":[
        {{"qualification_id":"Q005","name":"项目经理建造师注册证书",
          "grade_or_quantity":"一级","is_required_for_score":false,
          "contributes_to_score":10.0}}]}}
- disqualifiers:
    {{"rule":"项目经理未为本企业注册或资质低于二级建造师的，废标",
      "risk":"fatal","source":"2.1"}}

【一条多证拆分示范】
原文："响应人或所响应品牌制造商获得过具有国家认可的第三方检测机构出具的质量、环境、健康、能源管理体系认证证书（一个得3分，最多得12分）"
先列出所有证书：质量(1)、环境(2)、健康(3)、能源(4)，共 4 种，必须拆为 4 条：
  {{"item":"质量管理体系认证","max_score":3,
    "criteria":"获得ISO 9001质量管理体系认证证书，一个得3分，最多累计12分",
    "source":"评分标准","score_dimension":"technical",
    "required_qualifications":[{{"qualification_id":"Q013",
      "name":"ISO 9001质量管理体系认证证书","grade_or_quantity":"有效期内",
      "is_required_for_score":false,"contributes_to_score":3.0}}]}}
  {{"item":"环境管理体系认证","max_score":3,
    "criteria":"获得ISO 14001环境管理体系认证证书，一个得3分，最多累计12分",
    "source":"评分标准","score_dimension":"technical",
    "required_qualifications":[{{"qualification_id":"Q014",
      "name":"ISO 14001环境管理体系认证证书","grade_or_quantity":"有效期内",
      "is_required_for_score":false,"contributes_to_score":3.0}}]}}
  {{"item":"职业健康安全管理体系认证","max_score":3,
    "criteria":"获得ISO 45001职业健康安全管理体系认证证书，一个得3分，最多累计12分",
    "source":"评分标准","score_dimension":"technical",
    "required_qualifications":[{{"qualification_id":"Q015",
      "name":"ISO 45001职业健康安全管理体系认证证书","grade_or_quantity":"有效期内",
      "is_required_for_score":false,"contributes_to_score":3.0}}]}}
  {{"item":"能源管理体系认证","max_score":3,
    "criteria":"获得ISO 50001能源管理体系认证证书，一个得3分，最多累计12分",
    "source":"评分标准","score_dimension":"technical",
    "required_qualifications":[{{"qualification_id":"Q016",
      "name":"ISO 50001能源管理体系认证证书","grade_or_quantity":"有效期内",
      "is_required_for_score":false,"contributes_to_score":3.0}}]}}

原文："节能认证证书或VDI4707(A)级能效认证或ISO25745电梯能效认证(A)级，得3分"
先列出所有选项：节能认证证书(1)、VDI4707(A)级能效认证(2)、ISO25745电梯能效认证(A)级(3)，共 3 种 OR 关系，必须拆为 3 条：
  {{"item":"节能认证（节能认证证书）","max_score":3,
    "criteria":"获得节能认证证书，与VDI4707/ISO25745任选其一得3分",
    "source":"评分标准","score_dimension":"technical",
    "required_qualifications":[{{"qualification_id":"Q010",
      "name":"节能认证证书","grade_or_quantity":"有效期内",
      "is_required_for_score":false,"contributes_to_score":3.0}}]}}
  {{"item":"节能认证（VDI4707 A级）","max_score":3,
    "criteria":"获得VDI4707(A)级能效认证，与节能认证证书/ISO25745任选其一得3分",
    "source":"评分标准","score_dimension":"technical",
    "required_qualifications":[{{"qualification_id":"Q011",
      "name":"VDI4707(A)级能效认证","grade_or_quantity":"A级",
      "is_required_for_score":false,"contributes_to_score":3.0}}]}}
  {{"item":"节能认证（ISO25745 A级）","max_score":3,
    "criteria":"获得ISO25745电梯能效认证(A)级，与节能认证证书/VDI4707任选其一得3分",
    "source":"评分标准","score_dimension":"technical",
    "required_qualifications":[{{"qualification_id":"Q012",
      "name":"ISO25745电梯能效认证(A)级","grade_or_quantity":"A级",
      "is_required_for_score":false,"contributes_to_score":3.0}}]}}

注意：示范中的证书名称仅为举例，实际提取时必须使用招标文件原文中的名称，
不得用标准名称替换原文表述（如原文写"质量管理体系认证"就不能替换为"ISO 9001"）。

【返回格式】（字段顺序固定，重要字段在前，截断时优先保留）
{{
  "title": "...",
  "deadline": "...",
  "budget": "...",
  "project_type": "工程/货物/服务/政府采购/PPP",
  "procurement_method": "公开招标/邀请招标/竞争性磋商/竞争性谈判/询价/单一来源",
  "bid_bond": "...",
  "performance_bond": "...",
  "bidder_qualification_summary": "...",
  "required_qualifications": [
    {{"id":"Q001","category":"enterprise_cert","name":"...","grade":"...",
      "quantity":1,"purpose":"eligibility/scoring/both",
      "necessity":"fatal_risk/bonus/required","score_weight":0.0,
      "source":"...","linked_scoring_items":[],"linked_eligibility_ids":[]}}
  ],
  "eligibility_checks": [
    {{"audit_type":"form_check/qualification_check/response_check",
      "requirement":"...","required_qualification_ids":["Q001"],
      "source":"...","consequence":"废标/无效投标/不予受理"}}
  ],
  "scoring_matrix": [
    {{"item":"...","max_score":0,"criteria":"...","source":"...",
      "score_dimension":"technical/commercial/qualification/performance/service/price",
      "required_qualifications":[
        {{"qualification_id":"Q001","name":"...","grade_or_quantity":"...",
          "is_required_for_score":true,"contributes_to_score":0.0}}]}}
  ],
  "required_chapters": ["..."],
  "disqualifiers": [
    {{"rule":"...","risk":"fatal/serious/minor","source":"..."}}
  ],
  "format_rules": ["..."],
  "format_spec": {{
    "body_font":"","body_font_size":0,"line_spacing":0.0,
    "margin_left":0.0,"margin_right":0.0,
    "heading1_font":"","heading1_size":0
  }}
}}"""

async def analyze_tender(
    tender_text: str,
    llm_port: LLMPort,
    max_tokens: int = 32000,
) -> TenderAnalysisResult:
    """分析招标文件文本，返回结构化需求。

    系统提示词从环境变量 SYSTEM_PROMPT 读取，可在 .env 中随时修改，
    无需改动代码。

    Args:
        tender_text: 招标文件全文。
        llm_port: 实现 LLMPort 协议的 LLM 适配器。
        max_tokens: LLM 响应最大 token 数。

    Returns:
        TenderAnalysisResult，包含所有提取的结构化数据。

    Raises:
        ValueError: 若 tender_text 为空。
    """
    if not tender_text or not tender_text.strip():
        raise ValueError("tender_text is empty")

    # 从环境变量读取系统提示词，支持 .env 动态配置
    system_prompt = os.environ.get(
        "SYSTEM_PROMPT",
        "你是招投标文件分析师，从招标文件中逐字提取关键信息。",
    )

    prompt = EXTRACTION_PROMPT.format(tender_text=tender_text)
    raw_response = await llm_port.acreate(
        messages=[{"role": "user", "content": prompt}],
        system=system_prompt,
        max_tokens=max_tokens,
    )

    data = _parse_json(raw_response, {})
    return _build_result(data, tender_text)


# ── 构建结果 ──────────────────────────────────────────────────────────────────

def _build_result(data: dict, raw_text: str) -> TenderAnalysisResult:
    """将 LLM 返回的原始 dict 组装为 TenderAnalysisResult，并执行全部后处理步骤。"""
    # Step 1: 解析资质中央表
    qualifications = _parse_qualifications(data.get("required_qualifications", []))

    # Step 2: 解析评分项（含资质引用）
    scoring = _parse_scoring(data.get("scoring_matrix", []))

    # Step 3: 解析资格审查
    eligibility = _parse_eligibility(data.get("eligibility_checks", []))

    # Step 4: 解析废标条款和格式规范
    disqualifiers = _parse_disqualifiers(data.get("disqualifiers", []))
    format_spec = _parse_format_spec(data.get("format_spec"))

    # 后处理 1: 给缺 id 的资质补 id
    _ensure_qualification_ids(qualifications)

    # 后处理 2: 从评分项自动补全中央表中遗漏的资质（解决问题③）
    _autofill_qualifications_from_scoring(scoring, qualifications)

    # 后处理 3: 双向回填 linked_scoring_items / linked_eligibility_ids
    _backfill_qualification_links(qualifications, scoring, eligibility)

    # 后处理 4: fatal 级资格审查项自动生成对应废标条款
    _autofill_disqualifiers_from_eligibility(disqualifiers, eligibility)

    # 后处理 5: 由 purpose 推导兼容字段 is_mandatory / necessity
    for q in qualifications:
        _reconcile_legacy_flags(q)

    return TenderAnalysisResult(
        title=data.get("title", "未知项目"),
        deadline=data.get("deadline", ""),
        budget=data.get("budget", ""),
        project_type=data.get("project_type", ""),
        procurement_method=data.get("procurement_method", ""),
        bid_bond=data.get("bid_bond", ""),
        performance_bond=data.get("performance_bond", ""),
        bidder_qualification_summary=data.get("bidder_qualification_summary", ""),
        scoring_matrix=scoring,
        eligibility_checks=eligibility,
        required_qualifications=qualifications,
        required_chapters=data.get("required_chapters", []),
        disqualifiers=disqualifiers,
        format_rules=data.get("format_rules", []),
        format_spec=format_spec,
        raw_text=raw_text,
    )


# ── 解析函数 ──────────────────────────────────────────────────────────────────

def _parse_qualifications(raw: list) -> list[QualificationItem]:
    """将 LLM 返回的 required_qualifications 列表转换为 QualificationItem 对象列表。
    跳过缺少 name 字段的无效条目，necessity 字段由 _infer_necessity 推导。
    """
    result = []
    for q in raw:
        if not isinstance(q, dict) or not q.get("name"):
            continue
        necessity = _infer_necessity(q)
        result.append(QualificationItem(
            id=q.get("id", ""),
            category=q.get("category", "enterprise_cert"),
            name=q.get("name", ""),
            grade=q.get("grade", ""),
            quantity=int(q.get("quantity", 1)),
            is_mandatory=necessity == "fatal_risk",
            source=q.get("source", ""),
            score_weight=float(q.get("score_weight", 0.0)),
            necessity=necessity,
            purpose=q.get("purpose", "eligibility"),
            linked_scoring_items=list(q.get("linked_scoring_items", [])),
            linked_eligibility_ids=list(q.get("linked_eligibility_ids", [])),
        ))
    return result


def _parse_scoring(raw: list) -> list[ScoringItem]:
    """将 LLM 返回的 scoring_matrix 列表转换为 ScoringItem 对象列表。
    每条评分项内嵌的 required_qualifications 同步转换为 QualificationRef 列表。
    """
    result = []
    for s in raw:
        if not isinstance(s, dict):
            continue
        refs = [
            QualificationRef(
                qualification_id=r.get("qualification_id", ""),
                name=r.get("name", ""),
                grade_or_quantity=r.get("grade_or_quantity", ""),
                is_required_for_score=bool(r.get("is_required_for_score", True)),
                contributes_to_score=float(r.get("contributes_to_score", 0.0)),
            )
            for r in s.get("required_qualifications", [])
            if isinstance(r, dict)
        ]
        result.append(ScoringItem(
            item=s.get("item", ""),
            max_score=float(s.get("max_score", 0)),
            criteria=s.get("criteria", ""),
            source=s.get("source", ""),
            score_dimension=s.get("score_dimension", "technical"),
            required_qualifications=refs,
        ))
    return result


def _parse_eligibility(raw: list) -> list[EligibilityItem]:
    """将 LLM 返回的 eligibility_checks 列表转换为 EligibilityItem 对象列表。
    audit_type 枚举：form_check（形式审查）/ qualification_check（资格审查）/ response_check（响应性审查）。
    """
    result = []
    for e in raw:
        if not isinstance(e, dict):
            continue
        result.append(EligibilityItem(
            audit_type=e.get("audit_type", "qualification_check"),
            requirement=e.get("requirement", ""),
            required_qualification_ids=list(e.get("required_qualification_ids", [])),
            source=e.get("source", ""),
            consequence=e.get("consequence", "废标"),
        ))
    return result


def _parse_disqualifiers(raw: list) -> list[Disqualifier]:
    """将 LLM 返回的 disqualifiers 列表转换为 Disqualifier 对象列表。"""
    return [
        Disqualifier(
            rule=d.get("rule", ""),
            risk=d.get("risk", "fatal"),
            source=d.get("source", ""),
        )
        for d in raw
        if isinstance(d, dict)
    ]


def _parse_format_spec(raw) -> FormatSpec | None:
    """将 LLM 返回的 format_spec 字典转换为 FormatSpec 对象；raw 为 None 或非 dict 时返回 None。"""
    if not raw or not isinstance(raw, dict):
        return None
    return FormatSpec(
        body_font=raw.get("body_font", ""),
        body_font_size=int(raw.get("body_font_size", 0)),
        line_spacing=float(raw.get("line_spacing", 0.0)),
        margin_left=float(raw.get("margin_left", 0.0)),
        margin_right=float(raw.get("margin_right", 0.0)),
        heading1_font=raw.get("heading1_font", ""),
        heading1_size=int(raw.get("heading1_size", 0)),
    )


# ── 后处理函数 ────────────────────────────────────────────────────────────────

def _ensure_qualification_ids(quals: list[QualificationItem]) -> None:
    """给缺 id 的资质自动分配 Q{n:03d}。"""
    existing = set()
    max_n = 0
    for q in quals:
        if q.id:
            existing.add(q.id)
            m = re.match(r"Q(\d+)$", q.id)
            if m:
                max_n = max(max_n, int(m.group(1)))

    counter = max_n + 1
    for q in quals:
        if not q.id:
            while f"Q{counter:03d}" in existing:
                counter += 1
            q.id = f"Q{counter:03d}"
            existing.add(q.id)
            counter += 1


def _autofill_qualifications_from_scoring(
    scoring: list[ScoringItem],
    quals: list[QualificationItem],
) -> None:
    """扫描评分项中的资质引用，若中央表缺失则自动补全。
    使用递增计数器分配新 id，避免重复遍历和空 id 导致的静默跳过。
    """
    by_id = {q.id: q for q in quals if q.id}
    by_name = {q.name: q for q in quals if q.name}

    # 计算当前最大编号，后续直接递增
    max_n = 0
    for q in quals:
        m = re.match(r"Q(\d+)$", q.id)
        if m:
            max_n = max(max_n, int(m.group(1)))

    for s in scoring:
        for ref in s.required_qualifications:
            # id 命中
            if ref.qualification_id and ref.qualification_id in by_id:
                continue
            # name 命中：补上 id
            if ref.name and ref.name in by_name:
                ref.qualification_id = by_name[ref.name].id
                continue
            # 未命中：自动建一条
            if not ref.name:
                continue
            max_n += 1
            new_id = f"Q{max_n:03d}"
            new_q = QualificationItem(
                id=new_id,
                category=_guess_category(ref.name),
                name=ref.name,
                grade=ref.grade_or_quantity,
                purpose="scoring",
                necessity="bonus",
                score_weight=ref.contributes_to_score or s.max_score,
                source=s.source,
            )
            quals.append(new_q)
            by_id[new_id] = new_q
            by_name[ref.name] = new_q
            ref.qualification_id = new_id


def _backfill_qualification_links(
    quals: list[QualificationItem],
    scoring: list[ScoringItem],
    eligibility: list[EligibilityItem],
) -> None:
    """双向回填 linked_scoring_items / linked_eligibility_ids，并智能升级 purpose。"""
    by_id = {q.id: q for q in quals if q.id}

    for s in scoring:
        for ref in s.required_qualifications:
            q = by_id.get(ref.qualification_id)
            if not q:
                continue
            if s.item not in q.linked_scoring_items:
                q.linked_scoring_items.append(s.item)
            if q.purpose == "eligibility":
                q.purpose = "both"
            elif q.purpose == "":
                q.purpose = "scoring"

    for idx, e in enumerate(eligibility):
        eid = f"E{idx:03d}"
        for qid in e.required_qualification_ids:
            q = by_id.get(qid)
            if not q:
                continue
            if eid not in q.linked_eligibility_ids:
                q.linked_eligibility_ids.append(eid)
            if q.purpose == "scoring":
                q.purpose = "both"
            elif q.purpose == "":
                q.purpose = "eligibility"


def _autofill_disqualifiers_from_eligibility(
    disqs: list[Disqualifier],
    eligibility: list[EligibilityItem],
) -> None:
    """把 qualification_check 类资格审查项自动转成对应废标条款（若尚未存在）。"""
    existing_rules = {d.rule for d in disqs}
    for e in eligibility:
        if e.audit_type != "qualification_check":
            continue
        auto_rule = f"未满足资格审查要求：{e.requirement}"
        if auto_rule not in existing_rules:
            disqs.append(Disqualifier(
                rule=auto_rule,
                risk="fatal",
                source=e.source,
            ))
            existing_rules.add(auto_rule)


def _reconcile_legacy_flags(q: QualificationItem) -> None:
    """由 purpose 推导兼容字段 is_mandatory / necessity，保证下游零破坏。"""
    if q.purpose in ("eligibility", "both"):
        q.is_mandatory = True
        if q.necessity == "required":
            q.necessity = "fatal_risk"
    elif q.purpose == "scoring":
        q.is_mandatory = False
        if q.score_weight > 0 and q.necessity == "required":
            q.necessity = "bonus"


# ── 辅助函数 ──────────────────────────────────────────────────────────────────

def _infer_necessity(q: dict) -> str:
    """从 LLM 原始字典推导 necessity 枚举值。
    优先使用 LLM 已给出的合法值；否则按 score_weight > 0 → bonus、is_mandatory → fatal_risk 的顺序推导。
    """
    if q.get("necessity") in ("fatal_risk", "bonus", "required"):
        return q["necessity"]
    sw = float(q.get("score_weight", 0.0))
    if sw > 0:
        return "bonus"
    if q.get("is_mandatory"):
        return "fatal_risk"
    return "required"


_CATEGORY_KEYWORDS: list[tuple[str, list[str]]] = [
    ("personnel_cert", ["建造师", "工程师", "监理", "造价师", "安全员", "特种作业", "职称", "执业"]),
    ("system_cert",    ["ISO", "CMMI", "等保", "体系认证", "质量管理", "环境管理", "职业健康"]),
    ("ip_cert",        ["软件著作权", "软著", "专利", "商标", "知识产权"]),
    ("performance",    ["业绩", "合同", "验收", "案例", "项目经验"]),
    ("equipment",      ["设备", "仪器", "机械", "车辆", "校准"]),
    ("award",          ["鲁班奖", "国优", "省优", "荣誉", "奖项", "表彰"]),
    ("financial",      ["审计", "纳税", "银行资信", "财务", "资产"]),
]


def _guess_category(name: str) -> str:
    """根据资质名称关键词猜测 category 枚举值；无匹配时默认返回 enterprise_cert。"""
    for category, keywords in _CATEGORY_KEYWORDS:
        if any(kw in name for kw in keywords):
            return category
    return "enterprise_cert"


# ── JSON 解析 ─────────────────────────────────────────────────────────────────

def _parse_json(text: str, fallback: Any = None) -> Any:
    """解析 LLM 返回的 JSON 文本。
    依次尝试：直接解析 → 去除 markdown fence → 定位首尾括号 → 截断修复。
    全部失败时返回 fallback。
    """
    cleaned = re.sub(r"```(?:json)?\s*", "", text)
    cleaned = re.sub(r"```\s*$", "", cleaned).strip()
    cleaned = _fix_chinese_quotes(cleaned)
    try:
        return json.loads(cleaned)
    except Exception:
        pass

    for s_char, e_char in [('{', '}'), ('[', ']')]:
        s = cleaned.find(s_char)
        e = cleaned.rfind(e_char)
        if s != -1 and e != -1 and e > s:
            try:
                return json.loads(cleaned[s:e + 1])
            except Exception:
                pass

    try:
        return _recover_truncated_json(cleaned)
    except Exception:
        pass

    return fallback


def _recover_truncated_json(text: str) -> Any:
    """尝试修复被截断的 JSON，向后扫描最后一个可闭合位置。"""
    s = text.find(chr(123))
    if s == -1:
        raise ValueError("no opening brace")
    cleaned = text[s:]
    DQUOTE = chr(34)
    BACKSLASH = chr(92)
    LBRACE = chr(123)
    RBRACE = chr(125)
    LBRACKET = chr(91)
    RBRACKET = chr(93)

    for end_pos in range(len(cleaned) - 1, 0, -1):
        if cleaned[end_pos] != RBRACE:
            continue
        fragment = cleaned[:end_pos + 1]
        stack = []
        in_str = False
        i = 0
        n = len(fragment)
        while i < n:
            ch = fragment[i]
            if ch == BACKSLASH and in_str:
                i += 2
                continue
            if ch == DQUOTE:
                in_str = not in_str
            elif not in_str:
                if ch == LBRACE or ch == LBRACKET:
                    stack.append(ch)
                elif ch == RBRACE and stack and stack[-1] == LBRACE:
                    stack.pop()
                elif ch == RBRACKET and stack and stack[-1] == LBRACKET:
                    stack.pop()
            i += 1
        if in_str:
            continue
        suffix = "".join(RBRACE if c == LBRACE else RBRACKET for c in reversed(stack))
        try:
            return json.loads(fragment + suffix)
        except Exception:
            continue
    raise ValueError("could not recover truncated JSON")


def _fix_chinese_quotes(text: str) -> str:
    """转义 JSON 字符串值内部未转义的 ASCII 双引号，同时将中文弯引号替换为转义双引号。
    LLM 有时在 criteria/rule 等字段中直接输出原文引号，导致 json.loads 失败。
    """
    result = []
    in_string = False
    i = 0
    n = len(text)
    DQUOTE = chr(34)
    BACKSLASH = chr(92)
    while i < n:
        ch = text[i]
        if ch == BACKSLASH and in_string:
            result.append(ch)
            i += 1
            if i < n:
                result.append(text[i])
                i += 1
            continue
        if ch == DQUOTE:
            if not in_string:
                in_string = True
                result.append(ch)
                i += 1
                continue
            j = i + 1
            while j < n and text[j] in ' \t\r\n':
                j += 1
            next_ch = text[j] if j < n else ''
            if next_ch in (':', ',', '}', ']', ''):
                in_string = False
                result.append(ch)
            else:
                result.append(BACKSLASH + DQUOTE)
        elif in_string and ord(ch) in (0x201C, 0x201D):
            result.append(BACKSLASH + DQUOTE)
        else:
            result.append(ch)
        i += 1
    return ''.join(result)
