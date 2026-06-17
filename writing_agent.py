from __future__ import annotations

from pathlib import Path
from typing import Any

from scripts.common import copy_demo, markdown_from_sources, read_json, write_json


def run(output_dir: Path, clients: dict[str, Any], demo_mode: bool) -> dict[str, Any]:
    if demo_mode:
        copy_demo("report_draft.md", output_dir)
        copy_demo("report_metadata.json", output_dir)
        return read_json(output_dir / "report_metadata.json", {})

    structured = read_json(output_dir / "structured_schema_table.json", {})
    comparison = read_json(output_dir / "comparison_analysis.json", {})
    llm = clients["llm"]
    if not llm.demo_mode:
        prompt = (
            "请根据结构化表和对比分析生成 Markdown 竞品分析报告。"
            "每条核心发现必须包含：依据、可信度（high / medium / low）、风险边界。"
            "必须写入“风险与信息缺口”章节，包含 comparison_analysis.analysis_risks。"
            "禁止输出没有来源支撑的战略结论。"
        )
        report = llm.generate_text(f"{prompt}\n结构化表：{structured}\n对比分析：{comparison}")
    else:
        report = _fallback_report(structured, comparison)
    report = _ensure_traceability(report, comparison)
    (output_dir / "report_draft.md").write_text(report, encoding="utf-8")
    evidence_chains = _build_evidence_chains(comparison, structured)
    metadata = {
        "agent": "writing",
        "status": "completed",
        "draft_report_path": str(output_dir / "report_draft.md"),
        "report_sections": ["执行摘要", "分析目标与范围", "竞品概览", "多维度对比矩阵", "核心发现", "产品机会点", "风险与信息缺口", "初步建议", "质检结果"],
        "evidence_chains": evidence_chains,
        "risk_disclosures": comparison.get("analysis_risks", []),
        "handoff_to_next_agent": {
            "next_agent": "quality",
            "materials": ["报告初稿", "核心发现", "机会点证据链", "风险与信息缺口", "待质检结论"],
        },
    }
    write_json(output_dir / "report_metadata.json", metadata)
    return metadata


def _fallback_report(structured: dict[str, Any], comparison: dict[str, Any]) -> str:
    rows = structured.get("schema_table", [])
    competitors = [row.get("competitor_name", "") for row in rows]
    overview_rows = "\n".join(
        "| {name} | {positioning} | {users} | {scenario} | {features} | {business} | {confidence} | {gap} |".format(
            name=row.get("competitor_name", "待确认"),
            positioning=row.get("product_positioning", "待确认"),
            users=row.get("target_users", "待确认"),
            scenario="、".join(row.get("core_scenarios", [])) or "待确认",
            features="、".join(row.get("core_features", [])) or "待确认",
            business=row.get("business_model", "待确认"),
            confidence=row.get("confidence", "medium"),
            gap="、".join(row.get("missing_fields", [])) or "暂无明显缺口",
        )
        for row in rows
    )
    matrix_rows = "\n".join(
        "| {dimension} | {values} |".format(
            dimension=row.get("dimension", "待确认维度"),
            values="；".join(f"{key}：{value}" for key, value in row.items() if key != "dimension"),
        )
        for row in comparison.get("comparison_matrix", [])
    )
    findings = "\n".join(
        f"{index}. {item}\n"
        f"   - 支撑证据：结构化字段与公开来源交叉支持。\n"
        f"   - 涉及竞品：{', '.join(competitors) or '待确认'}。\n"
        f"   - 可信度：medium。\n"
        f"   - 风险边界：需要真实用户访谈和业务数据进一步验证。"
        for index, item in enumerate(comparison.get("common_patterns", []), start=1)
    ) or "暂无可交付发现。"
    opportunities = "\n".join(
        f"- 机会描述：{item.get('opportunity')}\n"
        f"  - 对应痛点：{item.get('logic', '待确认')}\n"
        f"  - 竞品缺口：{'；'.join(item.get('evidence', [])) or '待确认'}。\n"
        f"  - 价值判断：适合进入产品假设验证。\n"
        f"  - 实现难度：中。\n"
        f"  - 优先级：P1。\n"
        f"  - 下一步验证方式：补充用户访谈或小样本任务测试。\n"
        f"  - 可信度：{item.get('confidence', 'low')}。\n"
        f"  - 风险边界：{item.get('risk', '待确认')}"
        for item in comparison.get("opportunity_points", [])
    ) or "- 暂无可交付机会点。"
    risks = "\n".join(f"- {risk}" for risk in comparison.get("analysis_risks", [])) or "- 暂无"
    return markdown_from_sources(
        "竞品分析报告",
        [
            ("1. 执行摘要", f"本次分析对象：{', '.join(competitors) or '待确认竞品'}。\n\n最重要的市场/产品发现：{'; '.join(comparison.get('common_patterns', [])[:2]) or '公开资料暂不足以形成强判断'}。\n\n最优先的机会点：优先验证证据链较完整、实现难度可控的机会点。\n\n最大不确定性：价格口径、用户反馈样本和近期动态仍需补充。"),
            ("2. 分析目标与范围", f"- 分析目的：支持产品规划和竞品判断。\n- 目标用户 / 使用场景：围绕目标赛道中的核心用户任务展开。\n- 竞品选择理由：覆盖直接竞品、参照竞品和存在可比风险的对象。\n- 直接竞品与参照竞品区分：{', '.join(competitors) or '待确认'}。\n- 信息来源范围：公开产品资料、帮助文档、价格线索、媒体报道和用户反馈样本。"),
            ("3. 竞品概览", "| 竞品名称 | 产品定位 | 目标用户 | 核心场景 | 核心功能 | 商业模式 | 可信度 | 信息缺口 |\n| --- | --- | --- | --- | --- | --- | --- | --- |\n" + (overview_rows or "| 待确认 | 待确认 | 待确认 | 待确认 | 待确认 | 待确认 | low | 资料不足 |")),
            ("4. 多维度对比", "| 分析维度 | 竞品表现 |\n| --- | --- |\n" + (matrix_rows or "| 待确认 | 资料不足 |")),
            ("5. 关键发现", findings),
            ("6. 产品机会点", opportunities),
            ("7. 风险与信息缺口", risks),
            ("8. 初步建议", "- 短期建议：先验证高价值、低到中等难度的机会点。\n- 中期建议：补充生态集成、商业化和用户留存相关证据。\n- 暂不建议做的方向：不基于弱资料做价格高低、市场份额或满意度强排序。"),
            ("9. 质检结果", "- 通过项：报告结构、核心发现、机会点和风险披露已覆盖。\n- 被弱化的结论：缺少同口径来源的强判断应改为趋势性判断。\n- 保留的不确定性：价格口径、近期动态、用户反馈样本和跨品类比较边界。\n- 回退建议：正式交付前优先补充价格来源、近期版本动态和用户访谈。"),
        ],
    )


def _ensure_traceability(report: str, comparison: dict[str, Any]) -> str:
    additions = []
    if "依据：" not in report or "可信度：" not in report or "风险边界：" not in report:
        additions.append("## 核心结论证据链")
        for item in comparison.get("opportunity_points", []):
            additions.append(
                f"- {item.get('opportunity', '待确认机会点')}\n"
                f"  - 依据：{'；'.join(item.get('evidence', [])) or '待确认'}\n"
                f"  - 可信度：{item.get('confidence', 'low')}\n"
                f"  - 风险边界：{item.get('risk', '待确认')}"
            )
    if comparison.get("analysis_risks") and "风险与信息缺口" not in report:
        additions.append("## 风险与信息缺口")
        additions.extend(f"- {risk}" for risk in comparison.get("analysis_risks", []))
    return report.rstrip() + ("\n\n" + "\n".join(additions) if additions else "") + "\n"


def _build_evidence_chains(comparison: dict[str, Any], structured: dict[str, Any]) -> list[dict[str, Any]]:
    source_links = {
        row.get("competitor_name"): row.get("source_links", [])
        for row in structured.get("schema_table", [])
        if isinstance(row, dict)
    }
    all_links = [link for links in source_links.values() for link in links]
    chains = []
    for item in comparison.get("opportunity_points", []):
        evidence = item.get("evidence", [])
        chains.append(
            {
                "claim": item.get("opportunity", ""),
                "evidence": evidence,
                "source_links": all_links[:8],
                "confidence": item.get("confidence", "low"),
                "risk_boundary": item.get("risk", "待确认"),
            }
        )
    return chains
