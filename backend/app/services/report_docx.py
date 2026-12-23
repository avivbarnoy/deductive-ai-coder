from __future__ import annotations

import io
from typing import Any

from docx import Document
from docx.oxml import OxmlElement, parse_xml
from docx.oxml.ns import nsdecls, qn
from docx.shared import Inches, Pt, RGBColor

from app.core.config import Settings
from app.core.models import ProtocolVersion, ResearchProject, utc_now

# STRICT CITATION GOVERNANCE:
# Exact verified APA 7 entries from docs/METHODOLOGY_SOURCES.md ONLY.
APPROVED_METHODOLOGY_REFERENCES: dict[str, str] = {
    "gwet_2008": (
        "Gwet, K. L. (2008). Computing inter-rater reliability and its variance in the presence of "
        "high agreement. British Journal of Mathematical and Statistical Psychology, 61(1), 29–48. "
        "https://doi.org/10.1348/000711006X126600"
    ),
    "hayes_krippendorff_2007": (
        "Hayes, A. F., & Krippendorff, K. (2007). Answering the call for a standard reliability "
        "measure for coding data. Communication Methods and Measures, 1(1), 77–89. "
        "https://doi.org/10.1080/19312450709336664"
    ),
    "lacy_2015": (
        "Lacy, S., Watson, B. R., Riffe, D., & Lovejoy, J. (2015). Issues and best practices in "
        "content analysis. Journalism & Mass Communication Quarterly, 92(4), 791–811. "
        "https://doi.org/10.1177/1077699015607338"
    ),
    "landis_koch_1977": (
        "Landis, J. R., & Koch, G. G. (1977). The measurement of observer agreement for categorical "
        "data. Biometrics, 33(1), 159–174. https://doi.org/10.2307/2529310 "
        "(Cited strictly to note that arbitrary verbal kappa benchmarks are intentionally omitted "
        "in favor of numeric reporting bands.)"
    ),
    "lombard_2002": (
        "Lombard, M., Snyder-Duch, J., & Bracken, C. C. (2002). Content analysis in mass "
        "communication: Assessment and reporting of intercoder reliability. Human Communication "
        "Research, 28(4), 587–604. https://doi.org/10.1093/hcr/28.4.587"
    ),
    "mchugh_2012": (
        "McHugh, M. L. (2012). Interrater reliability: The kappa statistic. Biochemia Medica, "
        "22(3), 276–282. https://doi.org/10.11613/BM.2012.031"
    ),
    "neuendorf_2017": (
        "Neuendorf, K. A. (2017). The content analysis guidebook (2nd ed.). SAGE Publications. "
        "https://doi.org/10.4135/9781071873045"
    ),
    "oconnor_joffe_2020": (
        "O'Connor, C., & Joffe, H. (2020). Intercoder reliability in qualitative research: Debates "
        "and practical guidelines. International Journal of Qualitative Methods, 19, 1–13. "
        "https://doi.org/10.1177/1609406919899220"
    ),
    "riffe_2024": (
        "Riffe, D., Lacy, S., Watson, B. R., & Lovejoy, J. (2024). Analyzing media messages: Using "
        "quantitative content analysis in research (5th ed.). Routledge. "
        "https://doi.org/10.4324/9781003288428"
    ),
}

BAND_PLAIN_DESCRIPTIONS: dict[str, str] = {
    "meets_standard_target": "meets standard target threshold (Krippendorff's alpha >= 0.800)",
    "tentative_exploratory": "falls in the tentative/exploratory band (0.700 <= alpha < 0.800)",
    "marginal_tentative_floor": "falls in the marginal tentative floor (0.667 <= alpha < 0.700)",
    "insufficient_or_undefined": "falls below the tentative floor or is undefined (alpha < 0.667)",
}


def _fmt_num(val: float | None, digits: int = 3) -> str:
    if val is None:
        return "Undefined"
    return f"{val:.{digits}f}"


def _fmt_pct(val: float | None) -> str:
    if val is None:
        return "N/A"
    return f"{val * 100:.1f}%"


def _style_table_header_cell(cell: Any, fill_hex: str = "1E1B4B") -> None:
    tc_pr = cell._tc.get_or_add_tcPr()
    shading = parse_xml(f'<w:shd {nsdecls("w")} w:fill="{fill_hex}"/>')
    tc_pr.append(shading)
    for paragraph in cell.paragraphs:
        for run in paragraph.runs:
            run.bold = True
            run.font.color.rgb = RGBColor(0xFF, 0xFF, 0xFF)
            run.font.size = Pt(9)


def _set_table_borders(table: Any) -> None:
    tbl_pr = table._tbl.tblPr
    borders = OxmlElement("w:tblBorders")
    for border_name in ("top", "left", "bottom", "right", "insideH", "insideV"):
        border = OxmlElement(f"w:{border_name}")
        border.set(qn("w:val"), "single")
        border.set(qn("w:sz"), "4")
        border.set(qn("w:space"), "0")
        border.set(qn("w:color"), "CBD5E1")
        borders.append(border)
    tbl_pr.append(borders)


def _add_styled_table(
    doc: Any,
    headers: list[str],
    rows: list[list[str]],
) -> Any:
    table = doc.add_table(rows=1 + len(rows), cols=len(headers))
    _set_table_borders(table)

    hdr_cells = table.rows[0].cells
    for idx, heading in enumerate(headers):
        hdr_cells[idx].text = heading
        _style_table_header_cell(hdr_cells[idx])

    for r_idx, row_vals in enumerate(rows, start=1):
        row_cells = table.rows[r_idx].cells
        for c_idx, val in enumerate(row_vals):
            row_cells[c_idx].text = str(val)
            for paragraph in row_cells[c_idx].paragraphs:
                for run in paragraph.runs:
                    run.font.size = Pt(9)
    return table


def _collect_dropped_prior_codes(
    versions: list[ProtocolVersion],
    active_version: ProtocolVersion | None,
) -> list[list[str]]:
    if not active_version or len(versions) < 2:
        return []
    active_ids = {c.code_id for c in active_version.snapshot.codes}
    dropped: list[list[str]] = []
    seen_dropped: set[tuple[str, str]] = set()
    for ver in versions:
        if ver.version_id == active_version.version_id:
            continue
        for code in ver.snapshot.codes:
            if code.code_id not in active_ids and (ver.version_id, code.code_id) not in seen_dropped:
                seen_dropped.add((ver.version_id, code.code_id))
                dropped.append([ver.version_id, code.code_id, code.name, code.definition or "—"])
    return dropped


def _select_relevant_references(project: ResearchProject) -> list[str]:
    """Dynamically select ONLY verified references from docs/METHODOLOGY_SOURCES.md."""
    keys: set[str] = {
        "riffe_2024",
        "lacy_2015",
        "hayes_krippendorff_2007",
        "oconnor_joffe_2020",
    }

    for run in project.calibration_history:
        if run.sampling_method == "pct_10_20":
            keys.update({"neuendorf_2017", "lombard_2002"})
        if run.decision_band in {"tentative_exploratory", "marginal_tentative_floor"}:
            keys.add("lombard_2002")
        if run.skew_or_rarity_warning or run.metrics_payload.get("gwet_ac1") is not None:
            keys.add("gwet_2008")
        if run.metrics_payload.get("cohen_kappa") is not None:
            keys.update({"mchugh_2012", "neuendorf_2017"})
        keys.add("landis_koch_1977")

    return sorted(APPROVED_METHODOLOGY_REFERENCES[k] for k in keys)


def generate_methodology_report_docx(
    project: ResearchProject,
    settings: Settings,
) -> bytes:
    """Generate a publication-ready Word (.docx) report ALWAYS containing Part 1 & Part 2.

    Part 1: Executive & Plain-Language Study Summary
    Part 2: Analysis Methodological Appendix / Supplemental Material
    Strictly excludes raw participant text, raw article bodies, and unapproved citations.
    """
    doc = Document()

    for section in doc.sections:
        section.top_margin = Inches(0.85)
        section.bottom_margin = Inches(0.85)
        section.left_margin = Inches(0.85)
        section.right_margin = Inches(0.85)

    normal_style = doc.styles["Normal"]
    normal_style.font.name = "Calibri"
    normal_style.font.size = Pt(10.5)

    active_version = project.get_active_version()
    active_snapshot = active_version.snapshot if active_version else project.draft_snapshot
    latest_cal = project.calibration_history[-1] if project.calibration_history else None
    latest_batch = project.batch_runs[-1] if project.batch_runs else None
    exported_iso = utc_now().strftime("%Y-%m-%d %H:%M:%S UTC")

    # Document Title Banner
    title_p = doc.add_heading(active_snapshot.project_name or "Deductive Coding Study Report", level=0)
    title_p.alignment = 0
    subtitle = doc.add_paragraph(
        f"Study Summary & Analysis Methodological Appendix | Project ID: {project.project_id} | "
        f"Exported: {exported_iso} | Deductive AI Coder v{settings.APP_VERSION} ({settings.GIT_COMMIT_SHA})"
    )
    subtitle.runs[0].font.size = Pt(9.5)
    subtitle.runs[0].font.color.rgb = RGBColor(0x47, 0x55, 0x69)

    # =========================================================================
    # PART 1: EXECUTIVE & PLAIN-LANGUAGE STUDY SUMMARY
    # =========================================================================
    doc.add_heading("Part 1: Executive & Plain-Language Study Summary", level=1)

    doc.add_heading("1.1 Study Overview", level=2)
    overview_rows = [
        ["Research Question", active_snapshot.research_question or "(Not specified)"],
        ["Unit of Analysis", active_snapshot.unit_of_analysis or project.stage0.unit_preset],
        ["Study Context", active_snapshot.study_context or "(Not specified)"],
        [
            "Coding Mode",
            f"{active_snapshot.coding_mode} "
            f"({'hierarchy enabled' if active_snapshot.allow_hierarchy else 'flat'}; "
            f"empty multi-code {'allowed' if active_snapshot.allow_empty_multicode else 'disallowed'})",
        ],
        [
            "Active Frozen Protocol",
            (
                f"{active_version.version_id} ({len(active_version.snapshot.assignable_codes)} assignable codes, "
                f"frozen {active_version.created_at_utc.strftime('%Y-%m-%d %H:%M UTC')})"
                if active_version
                else "No frozen version yet (working draft only)"
            ),
        ],
    ]
    _add_styled_table(doc, ["Study Element", "Specification"], overview_rows)

    doc.add_heading("1.2 Calibration Reliability Summary (Plain Language)", level=2)
    if latest_cal is not None:
        band_desc = BAND_PLAIN_DESCRIPTIONS.get(latest_cal.decision_band, latest_cal.decision_band)
        ci_text = (
            f" (95% bootstrap CI: [{_fmt_num(latest_cal.primary_alpha_ci_lower)}, "
            f"{_fmt_num(latest_cal.primary_alpha_ci_upper)}])"
            if latest_cal.primary_alpha_ci_lower is not None
            and latest_cal.primary_alpha_ci_upper is not None
            else ""
        )
        doc.add_paragraph(
            f"Calibration on frozen protocol {latest_cal.protocol_version_id} "
            f"({latest_cal.assessment_status}, coders: {', '.join(latest_cal.coder_setup)}) "
            f"evaluated n = {latest_cal.n_usable} usable units out of {latest_cal.n_attempted} attempted "
            f"(corpus N = {latest_cal.total_corpus_n:,}). Primary nominal Krippendorff's alpha was "
            f"{_fmt_num(latest_cal.primary_alpha)}{ci_text} with observed agreement "
            f"{_fmt_pct(latest_cal.percent_agreement)}, which {band_desc}. "
            "Arbitrary verbal kappa labels (Landis & Koch, 1977) are intentionally omitted in favor of "
            "transparent numeric reporting bands (Hayes & Krippendorff, 2007; Lacy et al., 2015)."
        )
        if latest_cal.skew_or_rarity_warning:
            doc.add_paragraph(
                "Note: Skew, rare-category, or sample coverage advisories were triggered on this "
                "calibration run; Gwet's AC1 and full confusion matrices are reported alongside "
                "Krippendorff's alpha in Section 2.4 (Gwet, 2008; Lacy et al., 2015)."
            )
    else:
        doc.add_paragraph("No Stage 2 calibration run has been recorded for this project yet.")

    doc.add_heading("1.3 Full-Dataset Coding Completion & Category Distribution", level=2)
    if latest_batch is not None:
        doc.add_paragraph(
            f"Stage 3 batch coding executed frozen protocol {latest_batch.protocol_version_id} "
            f"using model {latest_batch.model_name} (temperature={latest_batch.temperature}, "
            f"thinking_level={latest_batch.thinking_level}). Out of {latest_batch.total_rows:,} total rows, "
            f"{latest_batch.coded_ok_rows:,} coded successfully, {latest_batch.blank_skipped_rows:,} blank "
            f"rows were skipped without invoking the model, and {latest_batch.ai_error_rows:,} row(s) "
            f"recorded an explicit AI_Error. Calibration merge policy: {latest_batch.calibration_merge_policy}."
        )
        code_names = {c.code_id: c.name for c in active_snapshot.codes}
        denom = max(1, latest_batch.coded_ok_rows)
        dist_rows = [
            [
                code_id,
                code_names.get(code_id, code_id),
                f"{count:,}",
                f"{(count / denom) * 100:.1f}%",
            ]
            for code_id, count in sorted(
                latest_batch.code_distribution_counts.items(),
                key=lambda kv: (-kv[1], kv[0]),
            )
        ]
        if dist_rows:
            _add_styled_table(
                doc,
                ["Code ID", "Category Name", "Assigned Count", "% of Coded Rows"],
                dist_rows,
            )
    else:
        doc.add_paragraph("No Stage 3 full-dataset batch coding run has been finalized yet.")

    doc.add_page_break()

    # =========================================================================
    # PART 2: ANALYSIS METHODOLOGICAL APPENDIX / SUPPLEMENTAL MATERIAL
    # =========================================================================
    doc.add_heading(
        "Part 2: Analysis Methodological Appendix / Supplemental Material",
        level=1,
    )
    doc.add_paragraph(
        "This appendix documents complete protocol provenance, data governance, codebook definitions, "
        "intercoder reliability diagnostics, and batch-coding audit records for transparent peer review "
        "and journal supplemental submission (Lacy et al., 2015; Riffe et al., 2024)."
    )

    # 2.1 System & Reproducibility Provenance
    doc.add_heading("2.1 System & Reproducibility Provenance", level=2)
    prov_rows = [
        ["Export Timestamp (UTC)", exported_iso],
        ["Project Created / Updated (UTC)", f"{project.created_at_utc.isoformat()} / {project.updated_at_utc.isoformat()}"],
        ["Application Version", settings.APP_VERSION],
        ["Git Commit SHA", settings.GIT_COMMIT_SHA],
        ["Default Coding Model", settings.GEMINI_DEFAULT_MODEL],
        ["Stage 1 Co-Design Model", settings.GEMINI_CODESIGN_MODEL],
        ["Secondary Calibration Model", settings.GEMINI_SECONDARY_MODEL],
        ["Coding Temperature / Thinking Level", f"{settings.GEMINI_CODING_TEMPERATURE} / {settings.GEMINI_THINKING_LEVEL}"],
        [
            "Active Protocol Snapshot Hash (SHA-256)",
            active_version.snapshot_hash if active_version else "(Unfrozen draft)",
        ],
        [
            "Coding Prompt Template Hash (SHA-256)",
            (active_version.prompt_template_hash or "(Not recorded)") if active_version else "(Unfrozen draft)",
        ],
        [
            "Stateless Inference & Zero Retention",
            "Every coding call executes an isolated 1-row stateless request (store=False semantics; "
            "no server-side conversation history across cases). Raw participant text and raw literature "
            "bodies are strictly excluded from stored project metadata.",
        ],
    ]
    _add_styled_table(doc, ["Provenance Parameter", "Recorded Value"], prov_rows)

    # 2.2 Stage 0 Triage & Responsible Data Handling
    doc.add_heading("2.2 Stage 0 Triage & Responsible Data Handling", level=2)
    ds = project.stage0.dataset_summary
    stage0_rows = [
        ["Unit-of-Analysis Preset", project.stage0.unit_preset],
        ["Custom Unit Description", project.stage0.custom_unit_description or "—"],
        ["Stage 1 Co-Design Pathway", project.stage0.codesign_mode],
        ["PII Handling Mode", project.stage0.pii_handling_mode],
        [
            "Dataset Metadata Summary",
            (
                f"{ds.filename_stem}.{ds.file_format} | {ds.total_rows:,} rows | "
                f"text column: {ds.text_column_name} | context columns: "
                f"{', '.join(ds.context_column_names) if ds.context_column_names else '(none)'}"
                if ds
                else "Deferred or not attached at Stage 0"
            ),
        ],
        [
            "Inline PII Screening Status",
            (
                f"Local stripping={'Yes' if ds.pii_stripped_locally else 'No'} | "
                f"Inline pattern warnings: {ds.inline_pii_warnings_count} | "
                f"Researcher acknowledged: {'Yes' if ds.inline_pii_acknowledged else 'No'}"
                if ds
                else "N/A"
            ),
        ],
    ]
    _add_styled_table(doc, ["Stage 0 Governance Field", "Recorded Configuration"], stage0_rows)

    # 2.3 Stage 1 Protocol Development & Complete Frozen Codebook
    doc.add_heading("2.3 Stage 1 Protocol Development & Complete Frozen Codebook", level=2)

    doc.add_heading("Uploaded Reference Literature Metadata (Compartment B — Hashes Only)", level=3)
    if project.literature_sources:
        lit_rows = [
            [
                src.filename,
                src.sha256_hash[:16] + "…",
                f"{src.included_chars:,} / {src.original_chars:,}",
                "Yes" if src.was_truncated else "No",
                str(src.tables_extracted),
                (
                    f"Approved ({src.approved_at_utc.strftime('%Y-%m-%d %H:%M UTC')})"
                    if src.approved_for_codesign and src.approved_at_utc
                    else ("Approved" if src.approved_for_codesign else "Not approved")
                ),
            ]
            for src in project.literature_sources
        ]
        _add_styled_table(
            doc,
            ["Filename", "SHA-256 Digest", "Included/Total Chars", "Truncated", "Tables", "Co-Design Approval"],
            lit_rows,
        )
    else:
        doc.add_paragraph("No uploaded literature documents were registered in Compartment B.")

    doc.add_heading("Compartment A Live Web Search Discovery Log", level=3)
    if project.stage1_search_log:
        search_rows = [
            [
                entry.timestamp_utc.strftime("%Y-%m-%d %H:%M UTC"),
                entry.query_description,
                entry.model_name or "—",
                str(entry.suggestions_returned_count),
            ]
            for entry in project.stage1_search_log
        ]
        _add_styled_table(doc, ["Timestamp (UTC)", "Discovery Query", "Model", "Suggestions"], search_rows)
    else:
        doc.add_paragraph("No Compartment A live web discovery searches were executed.")

    doc.add_heading("Complete Frozen Codebook Definitions", level=3)
    if active_snapshot.general_instructions:
        doc.add_paragraph(f"General Coding Instructions: {active_snapshot.general_instructions}")
    if active_snapshot.codes:
        cb_rows = [
            [
                c.code_id,
                c.name,
                c.parent_id or "—",
                "Yes" if c.is_assignable else "No (Header)",
                c.definition or "—",
                c.include_when or "—",
                c.exclude_when or "—",
                c.examples or "—",
            ]
            for c in active_snapshot.codes
        ]
        _add_styled_table(
            doc,
            ["Code ID", "Name", "Parent", "Assignable", "Operational Definition", "Include When", "Exclude When", "Examples"],
            cb_rows,
        )
    else:
        doc.add_paragraph("No codes defined.")

    dropped_rows = _collect_dropped_prior_codes(project.versions, active_version)
    if dropped_rows:
        doc.add_heading("Dropped or Superseded Prior-Version Codes (Lacy et al., 2015)", level=3)
        _add_styled_table(
            doc,
            ["Prior Version", "Code ID", "Former Name", "Former Definition"],
            dropped_rows,
        )

    doc.add_heading("Structured Methodological Decision Log", level=3)
    if project.decision_log:
        dl_rows = [
            [
                entry.timestamp_utc.strftime("%Y-%m-%d %H:%M UTC"),
                entry.stage,
                entry.category,
                entry.summary,
                entry.rationale or "—",
            ]
            for entry in project.decision_log
        ]
        _add_styled_table(doc, ["Timestamp (UTC)", "Stage", "Category", "Summary", "Rationale"], dl_rows)
    else:
        doc.add_paragraph("No decision log entries recorded.")

    doc.add_heading("Complete Timestamped Stage 1 Co-Design Transcript", level=3)
    if project.stage1_transcript:
        tr_rows = [
            [
                f"Turn {t.turn_index}",
                t.timestamp_utc.strftime("%Y-%m-%d %H:%M UTC"),
                t.researcher_note or (str(t.researcher_selected_options) if t.researcher_selected_options else "—"),
                ", ".join(h[:10] for h in t.approved_source_hashes_used) or "None",
                t.assistant_summary,
                t.proposal_resolution,
            ]
            for t in project.stage1_transcript
        ]
        _add_styled_table(
            doc,
            ["Turn", "Timestamp (UTC)", "Researcher Input", "Approved Source Hashes", "Assistant Summary", "Proposal Resolution"],
            tr_rows,
        )
    else:
        doc.add_paragraph("No Stage 1 AI co-design turns were recorded (researcher-led authoring).")

    # 2.4 Stage 2 Calibration & Intercoder Reliability Assessment
    doc.add_heading("2.4 Stage 2 Calibration & Intercoder Reliability Assessment", level=2)
    if project.calibration_history:
        for idx, run in enumerate(project.calibration_history, start=1):
            doc.add_heading(
                f"Calibration Run {idx} — Protocol {run.protocol_version_id} ({run.assessment_status})",
                level=3,
            )
            run_meta = [
                ["Timestamp (UTC)", run.timestamp_utc.strftime("%Y-%m-%d %H:%M:%S UTC")],
                ["Coders", ", ".join(run.coder_setup)],
                ["AI Model(s)", ", ".join(run.ai_models_used)],
                ["Phase / Unseen Status", f"{run.phase} | Unseen formal assessment: {'Yes' if run.is_unseen_assessment else 'No'}"],
                [
                    "Corpus N / Sample n / Method / Seed",
                    f"N = {run.total_corpus_n:,} | n = {run.sample_n} | method = {run.sampling_method} | seed = {run.sampling_seed}",
                ],
                [
                    "Missingness & Error Accounting",
                    f"N_attempted = {run.n_attempted}, N_usable = {run.n_usable}, "
                    f"N_ai_error = {run.n_ai_error}, N_missing_human = {run.n_missing_human}, "
                    f"N_dual_empty = {run.n_dual_empty}",
                ],
                [
                    "Primary Krippendorff's Alpha & 95% CI",
                    f"{_fmt_num(run.primary_alpha)} "
                    + (
                        f"[{_fmt_num(run.primary_alpha_ci_lower)}, {_fmt_num(run.primary_alpha_ci_upper)}]"
                        if run.primary_alpha_ci_lower is not None and run.primary_alpha_ci_upper is not None
                        else ""
                    )
                    + f" ({run.decision_band})",
                ],
                ["Observed Percent / Exact-Set Agreement", _fmt_pct(run.percent_agreement)],
                ["Gwet's AC1 / Cohen's Kappa", f"AC1 = {_fmt_num(run.metrics_payload.get('gwet_ac1'))} | kappa = {_fmt_num(run.metrics_payload.get('cohen_kappa'))}"],
            ]
            if run.human_human_alpha_all is not None:
                run_meta.append(
                    [
                        "Human–Human Baseline Parity",
                        f"All human-rated rows alpha = {_fmt_num(run.human_human_alpha_all)} | "
                        f"AI-usable subset alpha = {_fmt_num(run.human_human_alpha_ai_usable)}",
                    ]
                )
            if run.skew_or_rarity_warning:
                run_meta.append(
                    ["Skew / Coverage Advisories", " | ".join(run.skew_warning_reasons)]
                )
            _add_styled_table(doc, ["Calibration Metric", "Result"], run_meta)

            # Pairwise table
            pairwise = run.metrics_payload.get("pairwise_comparisons") or []
            if pairwise:
                pw_rows = [
                    [
                        f"{pw.get('coder_a')} vs. {pw.get('coder_b')}",
                        str(pw.get("n_usable", 0)),
                        _fmt_num(pw.get("krippendorff_alpha")),
                        f"[{_fmt_num(pw.get('alpha_ci_lower'))}, {_fmt_num(pw.get('alpha_ci_upper'))}]",
                        _fmt_pct(pw.get("percent_agreement")),
                        _fmt_num(pw.get("gwet_ac1")),
                        _fmt_num(pw.get("cohen_kappa")),
                    ]
                    for pw in pairwise
                ]
                _add_styled_table(
                    doc,
                    ["Coder Pair", "n Usable", "Alpha", "95% CI", "Percent Agree", "Gwet's AC1", "Cohen's Kappa"],
                    pw_rows,
                )

            # Per-code multi-code reliability table
            per_code = run.metrics_payload.get("per_code_results") or []
            if per_code:
                pc_rows = [
                    [
                        f"{pc.get('code_id')} ({pc.get('code_name', '')})",
                        _fmt_num(pc.get("krippendorff_alpha")),
                        f"[{_fmt_num(pc.get('alpha_ci_lower'))}, {_fmt_num(pc.get('alpha_ci_upper'))}]",
                        _fmt_pct(pc.get("percent_agreement")),
                        _fmt_num(pc.get("gwet_ac1")),
                        f"{_fmt_num(pc.get('positive_agreement'))} / {_fmt_num(pc.get('negative_agreement'))}",
                    ]
                    for pc in per_code
                ]
                _add_styled_table(
                    doc,
                    ["Code", "Alpha", "95% CI", "Percent Agree", "Gwet's AC1", "Pos / Neg Agree"],
                    pc_rows,
                )

            # Confusion matrix (single-code primary pair)
            cm = run.metrics_payload.get("confusion_matrix")
            if isinstance(cm, dict) and cm.get("labels") and cm.get("matrix"):
                labels = [str(l) for l in cm["labels"]]
                cm_rows = [
                    [labels[r_idx], *[str(v) for v in row_vals]]
                    for r_idx, row_vals in enumerate(cm["matrix"])
                ]
                doc.add_paragraph(
                    f"Confusion Matrix ({cm.get('coder_a_label', 'Row')} rows × "
                    f"{cm.get('coder_b_label', 'Col')} columns):"
                )
                _add_styled_table(doc, ["Row \\ Col", *labels], cm_rows)

            if run.repeatability_summary:
                rep = run.repeatability_summary
                doc.add_paragraph(
                    f"3-Run AI Repeatability Check: repeatability alpha = "
                    f"{_fmt_num(rep.get('repeatability_alpha'))}, exact stability = "
                    f"{_fmt_pct(rep.get('exact_stability_rate'))}, unstable cases = "
                    f"{', '.join(rep.get('unstable_case_ids') or []) or 'None'}."
                )

        if project.stage2_gate_rationale or project.stage2_approved_version_id:
            doc.add_paragraph(
                f"Stage 2 Calibration Gate Decision: Approved version = "
                f"{project.stage2_approved_version_id or '(not yet approved)'}. "
                f"Logged Rationale: {project.stage2_gate_rationale or '(None recorded)'}"
            )
    else:
        doc.add_paragraph("No Stage 2 calibration runs recorded.")

    # 2.5 Stage 3 Full-Dataset Coding Summary
    doc.add_heading("2.5 Stage 3 Full-Dataset Coding Summary", level=2)
    if project.batch_runs:
        batch_rows = [
            [
                r.run_id,
                r.protocol_version_id,
                r.started_at_utc.strftime("%Y-%m-%d %H:%M UTC"),
                r.completed_at_utc.strftime("%Y-%m-%d %H:%M UTC"),
                r.model_name,
                r.calibration_merge_policy,
                f"{r.coded_ok_rows:,}/{r.total_rows:,} (blanks={r.blank_skipped_rows:,}, errors={r.ai_error_rows:,})",
            ]
            for r in project.batch_runs
        ]
        _add_styled_table(
            doc,
            ["Run ID", "Version", "Started (UTC)", "Completed (UTC)", "Model", "Merge Policy", "Completion Summary"],
            batch_rows,
        )
    else:
        doc.add_paragraph("No Stage 3 full-dataset batch runs recorded.")

    # 2.6 Methodological References (APA 7 — strictly verified entries ONLY)
    doc.add_heading("2.6 Methodological References (APA 7)", level=2)
    for ref in _select_relevant_references(project):
        p = doc.add_paragraph(ref)
        p.paragraph_format.left_indent = Inches(0.35)
        p.paragraph_format.first_line_indent = Inches(-0.35)
        p.runs[0].font.size = Pt(9.5)

    output = io.BytesIO()
    doc.save(output)
    return output.getvalue()
