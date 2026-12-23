from __future__ import annotations

import math
from collections import Counter
from collections.abc import Sequence
from typing import Any, Literal

import numpy as np
from pydantic import BaseModel, Field

from app.core.models import ProtocolSnapshot

SamplingMethod = Literal["lacy_riffe_95", "pct_10_20", "custom"]
CalibrationPhase = Literal["pilot_2a", "formal_2b"]
AssessmentStatus = Literal[
    "quick_pilot",
    "unseen_formal_assessment",
    "iterative_development_evidence",
]
DecisionBand = Literal[
    "meets_standard_target",
    "tentative_exploratory",
    "marginal_tentative_floor",
    "insufficient_or_undefined",
]

Z_95 = 1.959963984540054


class SampleSizeRecommendation(BaseModel):
    total_n: int = Field(..., ge=1)
    recommended_n: int = Field(..., ge=1)
    method: SamplingMethod
    is_census: bool
    pct_used: float | None = None
    rationale: str
    citation: str


class SubsampleSelection(BaseModel):
    total_n: int
    requested_n: int
    selected_indices: list[int]
    seed: int
    phase: CalibrationPhase
    is_unseen_assessment: bool
    assessment_status: AssessmentStatus
    overlap_with_excluded_count: int = 0
    note: str = ""


class BootstrapCIResult(BaseModel):
    ci_lower: float | None = None
    ci_upper: float | None = None
    undefined_draw_rate: float = 0.0
    sparse_bootstrap_warning: bool = False
    n_boot: int = 2000


class CohenKappaResult(BaseModel):
    kappa: float | None = None
    se: float | None = None
    ci_lower: float | None = None
    ci_upper: float | None = None


class ClassificationMetrics(BaseModel):
    precision: float | None = None
    recall: float | None = None
    f1: float | None = None
    support: int = 0


class ConfusionMatrixData(BaseModel):
    labels: list[str]
    matrix: list[list[int]]
    coder_a_label: str
    coder_b_label: str


class PairwiseComparisonResult(BaseModel):
    coder_a: str
    coder_b: str
    n_usable: int
    percent_agreement: float | None = None
    krippendorff_alpha: float | None = None
    alpha_ci_lower: float | None = None
    alpha_ci_upper: float | None = None
    alpha_undefined_draw_rate: float = 0.0
    sparse_bootstrap_warning: bool = False
    cohen_kappa: float | None = None
    cohen_kappa_se: float | None = None
    cohen_kappa_ci_lower: float | None = None
    cohen_kappa_ci_upper: float | None = None
    gwet_ac1: float | None = None
    decision_band: DecisionBand = "insufficient_or_undefined"
    specific_agreement: dict[str, float | None] = Field(default_factory=dict)
    classification_by_category: dict[str, ClassificationMetrics] = Field(default_factory=dict)
    macro_f1: float | None = None
    confusion_matrix: ConfusionMatrixData | None = None
    skew_or_rarity_warning: bool = False
    skew_warning_reasons: list[str] = Field(default_factory=list)


class PerCodeBinaryResult(BaseModel):
    code_id: str
    code_name: str
    n_usable: int
    prevalence_counts: dict[str, int] = Field(default_factory=dict)
    percent_agreement: float | None = None
    krippendorff_alpha: float | None = None
    alpha_ci_lower: float | None = None
    alpha_ci_upper: float | None = None
    alpha_undefined_draw_rate: float = 0.0
    sparse_bootstrap_warning: bool = False
    cohen_kappa: float | None = None
    cohen_kappa_se: float | None = None
    cohen_kappa_ci_lower: float | None = None
    cohen_kappa_ci_upper: float | None = None
    gwet_ac1: float | None = None
    positive_agreement: float | None = None
    negative_agreement: float | None = None
    precision: float | None = None
    recall: float | None = None
    f1: float | None = None
    confusion_matrix: ConfusionMatrixData | None = None
    decision_band: DecisionBand = "insufficient_or_undefined"
    skew_or_rarity_warning: bool = False
    skew_warning_reasons: list[str] = Field(default_factory=list)
    pairwise: list[PairwiseComparisonResult] = Field(default_factory=list)


class OutOfSchemaRating(BaseModel):
    case_id: str
    coder: str
    raw_value: str
    reason: str


class CalibrationReliabilityReport(BaseModel):
    coding_mode: Literal["single", "multi"]
    coders: list[str]
    n_attempted: int
    n_usable: int
    n_ai_error: int
    n_missing_human: int
    n_dual_empty: int = 0
    out_of_schema_entries: list[OutOfSchemaRating] = Field(default_factory=list)

    # Primary headline reliability metrics
    primary_alpha: float | None = None
    primary_alpha_ci_lower: float | None = None
    primary_alpha_ci_upper: float | None = None
    primary_alpha_undefined_draw_rate: float = 0.0
    sparse_bootstrap_warning: bool = False
    percent_agreement: float | None = None
    gwet_ac1: float | None = None
    cohen_kappa: float | None = None
    cohen_kappa_se: float | None = None
    cohen_kappa_ci_lower: float | None = None
    cohen_kappa_ci_upper: float | None = None
    decision_band: DecisionBand = "insufficient_or_undefined"

    # Skew / rarity diagnostics (always shown alongside alpha, never hiding alpha)
    skew_or_rarity_warning: bool = False
    skew_warning_reasons: list[str] = Field(default_factory=list)
    category_counts: dict[str, int] = Field(default_factory=dict)
    specific_agreement: dict[str, float | None] = Field(default_factory=dict)
    macro_f1: float | None = None
    classification_by_category: dict[str, ClassificationMetrics] = Field(default_factory=dict)
    confusion_matrix: ConfusionMatrixData | None = None

    # Pairwise & 2-human baseline parity when AI errors exist
    pairwise_comparisons: list[PairwiseComparisonResult] = Field(default_factory=list)
    human_human_alpha_all: float | None = None
    human_human_alpha_ai_usable: float | None = None

    # Multi-code decomposition
    per_code_results: list[PerCodeBinaryResult] = Field(default_factory=list)
    exact_set_agreement: float | None = None
    mean_jaccard_non_empty: float | None = None
    mean_jaccard_all_units: float | None = None
    n_non_empty_units: int = 0


def classify_alpha_decision_band(alpha: float | None) -> DecisionBand:
    """Classify unrounded Krippendorff's alpha into numeric bands (zero verbal kappa labels)."""
    if alpha is None or math.isnan(alpha):
        return "insufficient_or_undefined"
    if alpha >= 0.800:
        return "meets_standard_target"
    if alpha >= 0.700:
        return "tentative_exploratory"
    if alpha >= 0.667:
        return "marginal_tentative_floor"
    return "insufficient_or_undefined"


def recommend_calibration_sample_size(
    total_n: int,
    method: SamplingMethod = "lacy_riffe_95",
    pct: float = 0.15,
    custom_n: int | None = None,
) -> SampleSizeRecommendation:
    """Compute finite-population calibration sample size recommendation."""
    if isinstance(total_n, bool) or not isinstance(total_n, int) or total_n < 1:
        raise ValueError("total_n must be a positive integer.")

    if method == "lacy_riffe_95":
        if total_n <= 50:
            return SampleSizeRecommendation(
                total_n=total_n,
                recommended_n=total_n,
                method="lacy_riffe_95",
                is_census=True,
                rationale=(
                    f"Corpus has {total_n} units (<= 50); coding the full census is recommended "
                    "for reliable agreement estimation."
                ),
                citation="Riffe et al. (2024, Table 7.3)",
            )
        # 95% confidence, assumed population agreement P=0.90, Q=0.10, SE=0.03 (SE^2=0.0009)
        se_sq = 0.0009
        pq = 0.09
        raw_n = ((total_n - 1) * se_sq + pq * total_n) / ((total_n - 1) * se_sq + pq)
        recommended = max(50, min(total_n, int(round(raw_n))))
        return SampleSizeRecommendation(
            total_n=total_n,
            recommended_n=recommended,
            method="lacy_riffe_95",
            is_census=recommended >= total_n,
            rationale=(
                f"Finite-population 95% probability formula (P=0.90, SE=0.03) recommends "
                f"n = {recommended} units out of N = {total_n:,} (minimum floor 50)."
            ),
            citation="Riffe et al. (2024, Table 7.3)",
        )

    if method == "pct_10_20":
        if not (0.0 < pct <= 1.0):
            raise ValueError("pct must be in (0, 1].")
        if total_n <= 50:
            return SampleSizeRecommendation(
                total_n=total_n,
                recommended_n=total_n,
                method="pct_10_20",
                is_census=True,
                pct_used=pct,
                rationale=(
                    f"Corpus has {total_n} units (<= 50); coding the full census is recommended."
                ),
                citation="Neuendorf (2017); Lombard et al. (2002); O'Connor & Joffe (2020)",
            )
        recommended = min(total_n, max(50, min(300, int(round(total_n * pct)))))
        return SampleSizeRecommendation(
            total_n=total_n,
            recommended_n=recommended,
            method="pct_10_20",
            is_census=recommended >= total_n,
            pct_used=pct,
            rationale=(
                f"Proportional rule ({int(round(pct * 100))}% bounded to 50–300 units) "
                f"recommends n = {recommended} units out of N = {total_n:,}."
            ),
            citation="Neuendorf (2017); Lombard et al. (2002); O'Connor & Joffe (2020)",
        )

    if custom_n is None or isinstance(custom_n, bool) or not isinstance(custom_n, int) or custom_n < 1:
        raise ValueError("custom_n must be a positive integer when method='custom'.")
    clamped = min(total_n, custom_n)
    return SampleSizeRecommendation(
        total_n=total_n,
        recommended_n=clamped,
        method="custom",
        is_census=clamped >= total_n,
        rationale=f"Researcher-specified calibration sample of n = {clamped} out of N = {total_n:,}.",
        citation="Lacy et al. (2015); Riffe et al. (2024)",
    )


def draw_calibration_subsample(
    total_n: int,
    sample_n: int,
    seed: int = 42,
    excluded_indices: Sequence[int] | None = None,
    phase: CalibrationPhase = "formal_2b",
    retest_same_rows: bool = False,
) -> SubsampleSelection:
    """Deterministically draw random row indices supporting 2A Pilot and unseen 2B Formal subsets."""
    if total_n < 1:
        raise ValueError("total_n must be at least 1.")
    if sample_n < 1:
        raise ValueError("sample_n must be at least 1.")

    target_n = min(total_n, sample_n)
    excluded_set = {int(i) for i in (excluded_indices or []) if 0 <= int(i) < total_n}
    rng = np.random.default_rng(int(seed))

    if phase == "pilot_2a":
        chosen = sorted(int(i) for i in rng.choice(total_n, size=target_n, replace=False))
        return SubsampleSelection(
            total_n=total_n,
            requested_n=target_n,
            selected_indices=chosen,
            seed=int(seed),
            phase="pilot_2a",
            is_unseen_assessment=False,
            assessment_status="quick_pilot",
            overlap_with_excluded_count=len(set(chosen) & excluded_set),
            note="Phase 2A Quick Pilot subset for early codebook troubleshooting (Riffe et al., 2024).",
        )

    eligible = [i for i in range(total_n) if i not in excluded_set]
    overlap_count = 0
    if not retest_same_rows and len(eligible) >= target_n:
        chosen = sorted(int(i) for i in rng.choice(eligible, size=target_n, replace=False))
        is_unseen = True
        status: AssessmentStatus = "unseen_formal_assessment"
        note = "Drawn strictly from unseen rows excluded from prior Phase 2A pilot."
    elif retest_same_rows and excluded_set:
        pool = sorted(excluded_set)
        if len(pool) >= target_n:
            chosen = pool[:target_n]
        else:
            extra_needed = target_n - len(pool)
            extra = (
                [int(i) for i in rng.choice(eligible, size=min(extra_needed, len(eligible)), replace=False)]
                if eligible
                else []
            )
            chosen = sorted(pool + extra)
        overlap_count = len(set(chosen) & excluded_set)
        is_unseen = False
        status = "iterative_development_evidence"
        note = (
            "Re-tested on previously inspected rows after protocol revision; flagged as "
            "iterative development evidence rather than an unseen formal assessment."
        )
    else:
        # Not enough unseen rows remain; take all unseen rows plus remainder from excluded pool
        chosen_unseen = list(eligible)
        shortfall = target_n - len(chosen_unseen)
        fallback_pool = sorted(excluded_set)
        extra = (
            [int(i) for i in rng.choice(fallback_pool, size=min(shortfall, len(fallback_pool)), replace=False)]
            if shortfall > 0 and fallback_pool
            else []
        )
        chosen = sorted(chosen_unseen + extra)
        overlap_count = len(extra)
        is_unseen = overlap_count == 0
        status = "unseen_formal_assessment" if is_unseen else "iterative_development_evidence"
        note = (
            "Drawn strictly from unseen rows."
            if is_unseen
            else f"Corpus size required reusing {overlap_count} previously sampled pilot row(s); "
            "flagged as iterative development evidence."
        )

    return SubsampleSelection(
        total_n=total_n,
        requested_n=target_n,
        selected_indices=chosen,
        seed=int(seed),
        phase="formal_2b",
        is_unseen_assessment=is_unseen,
        assessment_status=status,
        overlap_with_excluded_count=overlap_count,
        note=note,
    )


def compute_krippendorff_alpha_nominal(
    units: Sequence[Sequence[str | None]],
) -> float | None:
    """Compute exact nominal Krippendorff's alpha for 2+ coders with missing-data tolerance.

    Formula (Hayes & Krippendorff, 2007):
        alpha = 1 - (N - 1) * [sum_u (m_u^2 - sum_k c_uk^2) / (m_u - 1)] / [N^2 - sum_k n_k^2]
    over usable units u with m_u >= 2 valid ratings. Returns None if < 2 usable units or zero variance.
    """
    usable_units = [[r for r in unit if r is not None] for unit in units]
    usable_units = [u for u in usable_units if len(u) >= 2]
    if len(usable_units) < 2:
        return None

    total_ratings = 0
    numerator = 0.0
    category_totals: Counter[str] = Counter()

    for ratings in usable_units:
        m_u = len(ratings)
        total_ratings += m_u
        counts = Counter(ratings)
        sum_sq = sum(c * c for c in counts.values())
        numerator += (m_u * m_u - sum_sq) / (m_u - 1)
        category_totals.update(counts)

    denominator = total_ratings * total_ratings - sum(n_k * n_k for n_k in category_totals.values())
    if denominator <= 0:
        return None

    alpha = 1.0 - (total_ratings - 1) * (numerator / denominator)
    return float(alpha)


def bootstrap_alpha_ci(
    units: Sequence[Sequence[str | None]],
    *,
    n_boot: int = 2000,
    seed: int = 202604,
) -> BootstrapCIResult:
    """Compute unit-level 95% percentile bootstrap CI for nominal Krippendorff's alpha."""
    usable_units = [[r for r in unit if r is not None] for unit in units]
    usable_units = [u for u in usable_units if len(u) >= 2]
    u_count = len(usable_units)
    if u_count < 2 or n_boot < 1:
        return BootstrapCIResult(
            ci_lower=None,
            ci_upper=None,
            undefined_draw_rate=1.0,
            sparse_bootstrap_warning=True,
            n_boot=n_boot,
        )

    categories = sorted({r for u in usable_units for r in u})
    cat_to_idx = {cat: i for i, cat in enumerate(categories)}
    k_count = len(categories)

    m_vec = np.empty(u_count, dtype=np.float64)
    d_vec = np.empty(u_count, dtype=np.float64)
    c_mat = np.zeros((u_count, k_count), dtype=np.float64)

    for u_idx, ratings in enumerate(usable_units):
        m_u = len(ratings)
        m_vec[u_idx] = float(m_u)
        counts = Counter(ratings)
        sum_sq = 0.0
        for cat, cnt in counts.items():
            c_mat[u_idx, cat_to_idx[cat]] = float(cnt)
            sum_sq += float(cnt * cnt)
        d_vec[u_idx] = (float(m_u * m_u) - sum_sq) / float(m_u - 1)

    rng = np.random.default_rng(int(seed))
    # Exact unit-level bootstrap with replacement using multinomial draw weights
    weights = rng.multinomial(u_count, np.full(u_count, 1.0 / u_count), size=n_boot).astype(
        np.float64
    )

    n_b = weights @ m_vec
    num_b = weights @ d_vec
    cat_totals_b = weights @ c_mat
    den_b = n_b * n_b - np.sum(cat_totals_b * cat_totals_b, axis=1)

    valid_mask = den_b > 1e-12
    valid_count = int(np.sum(valid_mask))
    undefined_rate = 1.0 - (valid_count / float(n_boot))
    sparse_warning = undefined_rate > 0.20

    if valid_count < 2:
        return BootstrapCIResult(
            ci_lower=None,
            ci_upper=None,
            undefined_draw_rate=undefined_rate,
            sparse_bootstrap_warning=True,
            n_boot=n_boot,
        )

    alphas = 1.0 - (n_b[valid_mask] - 1.0) * (num_b[valid_mask] / den_b[valid_mask])
    lower, upper = np.percentile(alphas, [2.5, 97.5])
    return BootstrapCIResult(
        ci_lower=float(lower),
        ci_upper=float(upper),
        undefined_draw_rate=undefined_rate,
        sparse_bootstrap_warning=sparse_warning,
        n_boot=n_boot,
    )


def compute_percent_agreement(units: Sequence[Sequence[str | None]]) -> float | None:
    """Compute exact proportion of agreeing coder pairs averaged across usable units."""
    unit_agreements: list[float] = []
    for unit in units:
        valid = [r for r in unit if r is not None]
        m_u = len(valid)
        if m_u < 2:
            continue
        counts = Counter(valid)
        agree_pairs = sum(c * (c - 1) for c in counts.values())
        total_pairs = m_u * (m_u - 1)
        unit_agreements.append(agree_pairs / total_pairs)
    if not unit_agreements:
        return None
    return float(sum(unit_agreements) / len(unit_agreements))


def compute_gwet_ac1(
    units: Sequence[Sequence[str | None]],
    num_categories: int | None = None,
) -> float | None:
    """Compute Gwet's AC1 for 2+ coders and q >= 2 nominal categories (Gwet, 2008)."""
    usable_units = [[r for r in unit if r is not None] for unit in units]
    usable_units = [u for u in usable_units if len(u) >= 2]
    if not usable_units:
        return None

    observed_cats = sorted({r for u in usable_units for r in u})
    q = num_categories if (num_categories is not None and num_categories >= 2) else max(2, len(observed_cats))

    u_count = len(usable_units)
    p_a_sum = 0.0
    pi_sums: Counter[str] = Counter()

    for ratings in usable_units:
        m_u = len(ratings)
        counts = Counter(ratings)
        p_a_sum += sum(c * (c - 1) for c in counts.values()) / (m_u * (m_u - 1))
        for cat, cnt in counts.items():
            pi_sums[cat] += cnt / m_u

    p_a = p_a_sum / u_count
    p_e_sum = 0.0
    for cat in observed_cats:
        pi_k = pi_sums[cat] / u_count
        p_e_sum += pi_k * (1.0 - pi_k)
    p_e = p_e_sum / float(q - 1)

    if abs(1.0 - p_e) < 1e-12:
        return None
    return float((p_a - p_e) / (1.0 - p_e))


def compute_cohen_kappa_with_ci(
    coder_a: Sequence[str | None],
    coder_b: Sequence[str | None],
    categories: Sequence[str] | None = None,
) -> CohenKappaResult:
    """Compute two-coder nominal Cohen's kappa with analytical 95% SE/CI (McHugh, 2012; Neuendorf, 2017)."""
    pairs = [(a, b) for a, b in zip(coder_a, coder_b) if a is not None and b is not None]
    n = len(pairs)
    if n < 2:
        return CohenKappaResult()

    cats = (
        list(categories)
        if categories
        else sorted({a for a, _ in pairs} | {b for _, b in pairs})
    )
    if not cats:
        return CohenKappaResult()

    idx = {c: i for i, c in enumerate(cats)}
    k = len(cats)
    mat = np.zeros((k, k), dtype=np.float64)
    for a, b in pairs:
        if a in idx and b in idx:
            mat[idx[a], idx[b]] += 1.0

    p = mat / float(n)
    p_row = np.sum(p, axis=1)
    p_col = np.sum(p, axis=0)
    p_o = float(np.trace(p))
    p_e = float(np.sum(p_row * p_col))

    if abs(1.0 - p_e) < 1e-12:
        return CohenKappaResult()

    kappa = (p_o - p_e) / (1.0 - p_e)

    # Analytical asymptotic variance
    a_term = 0.0
    b_term = 0.0
    for i in range(k):
        a_term += p[i, i] * (1.0 - (p_row[i] + p_col[i]) * (1.0 - kappa)) ** 2
        for j in range(k):
            if i != j:
                b_term += p[i, j] * ((p_col[i] + p_row[j]) ** 2)
    b_term *= (1.0 - kappa) ** 2
    c_term = (kappa - p_e * (1.0 - kappa)) ** 2

    var_num = max(0.0, a_term + b_term - c_term)
    se = math.sqrt(var_num) / ((1.0 - p_e) * math.sqrt(float(n)))
    ci_lower = max(-1.0, kappa - Z_95 * se)
    ci_upper = min(1.0, kappa + Z_95 * se)

    return CohenKappaResult(
        kappa=float(kappa),
        se=float(se),
        ci_lower=float(ci_lower),
        ci_upper=float(ci_upper),
    )


def _build_confusion_matrix(
    coder_a: Sequence[str | None],
    coder_b: Sequence[str | None],
    labels: Sequence[str],
    coder_a_label: str,
    coder_b_label: str,
) -> ConfusionMatrixData:
    idx = {lbl: i for i, lbl in enumerate(labels)}
    size = len(labels)
    matrix = [[0] * size for _ in range(size)]
    for a, b in zip(coder_a, coder_b):
        if a is not None and b is not None and a in idx and b in idx:
            matrix[idx[a]][idx[b]] += 1
    return ConfusionMatrixData(
        labels=list(labels),
        matrix=matrix,
        coder_a_label=coder_a_label,
        coder_b_label=coder_b_label,
    )


def _compute_specific_agreement_and_f1(
    reference_ratings: Sequence[str | None],
    candidate_ratings: Sequence[str | None],
    labels: Sequence[str],
) -> tuple[dict[str, float | None], dict[str, ClassificationMetrics], float | None]:
    """Compute per-category specific agreement (2*n_kk / (n_Ak + n_Bk)) and P/R/F1 vs reference."""
    pairs = [(r, c) for r, c in zip(reference_ratings, candidate_ratings) if r is not None and c is not None]
    specific: dict[str, float | None] = {}
    metrics_map: dict[str, ClassificationMetrics] = {}
    f1_values: list[float] = []

    for lbl in labels:
        tp = sum(1 for r, c in pairs if r == lbl and c == lbl)
        fp = sum(1 for r, c in pairs if r != lbl and c == lbl)
        fn = sum(1 for r, c in pairs if r == lbl and c != lbl)
        n_a = tp + fn
        n_b = tp + fp

        specific[lbl] = (2.0 * tp / float(n_a + n_b)) if (n_a + n_b) > 0 else None

        prec = (tp / float(tp + fp)) if (tp + fp) > 0 else None
        rec = (tp / float(tp + fn)) if (tp + fn) > 0 else None
        if prec is not None and rec is not None and (prec + rec) > 0:
            f1 = 2.0 * prec * rec / (prec + rec)
        elif (tp + fp + fn) > 0:
            f1 = 0.0
        else:
            f1 = None
        if f1 is not None:
            f1_values.append(f1)

        metrics_map[lbl] = ClassificationMetrics(
            precision=prec,
            recall=rec,
            f1=f1,
            support=n_a,
        )

    macro_f1 = (sum(f1_values) / len(f1_values)) if f1_values else None
    return specific, metrics_map, macro_f1


def _evaluate_skew_and_coverage_warnings(
    *,
    units: Sequence[Sequence[str | None]],
    coder_names: Sequence[str],
    all_expected_categories: Sequence[str],
    percent_agreement: float | None,
    alpha: float | None,
    is_binary_code: bool = False,
) -> tuple[bool, list[str], dict[str, int]]:
    """Detect skew, rare categories, zero-occurrence coverage gaps, and single-coder-only codes."""
    usable_units = [[r for r in unit if r is not None] for unit in units]
    usable_units = [u for u in usable_units if len(u) >= 2]

    total_counts: Counter[str] = Counter()
    coder_usage: dict[str, set[str]] = {cat: set() for cat in all_expected_categories}

    for unit in units:
        valid_count = sum(1 for r in unit if r is not None)
        if valid_count < 2:
            continue
        for c_idx, rating in enumerate(unit):
            if rating is not None:
                total_counts[rating] += 1
                coder_usage.setdefault(rating, set()).add(coder_names[c_idx])

    counts_dict = {cat: int(total_counts.get(cat, 0)) for cat in all_expected_categories}
    total_ratings = sum(total_counts.values())
    reasons: list[str] = []

    if total_ratings > 0:
        for cat, cnt in total_counts.items():
            share = cnt / float(total_ratings)
            if share >= 0.90:
                reasons.append(
                    f"Category '{cat}' accounts for {share * 100:.1f}% (>= 90%) of ratings; "
                    "chance-corrected alpha is sensitive to extreme skew (Gwet, 2008)."
                )

    if percent_agreement is not None and percent_agreement >= 0.90 and (alpha is None or alpha < 0.80):
        alpha_str = "undefined" if alpha is None else f"{alpha:.3f}"
        reasons.append(
            f"High observed agreement ({percent_agreement * 100:.1f}%) alongside low/undefined "
            f"alpha ({alpha_str}) indicates prevalence skew; inspect Gwet's AC1 and confusion matrix "
            "alongside alpha (Gwet, 2008; Lacy et al., 2015)."
        )

    zero_cats = [cat for cat in all_expected_categories if total_counts.get(cat, 0) == 0]
    if zero_cats:
        if is_binary_code:
            reasons.append(
                f"Binary value(s) {', '.join(zero_cats)} appeared 0 times in this sample; "
                "sample coverage is insufficient to assess reliability for an unobserved state "
                "(Lacy et al., 2015)."
            )
        else:
            reasons.append(
                f"Assignable category(ies) never observed in this sample: {', '.join(zero_cats)} "
                "(Lacy et al., 2015 coverage warning)."
            )

    single_coder_cats = [
        cat
        for cat in all_expected_categories
        if total_counts.get(cat, 0) > 0 and len(coder_usage.get(cat, set())) == 1
    ]
    if single_coder_cats:
        reasons.append(
            f"Category(ies) used by only one coder: {', '.join(single_coder_cats)}."
        )

    return len(reasons) > 0, reasons, counts_dict


def _compute_pairwise_single(
    *,
    coder_a_name: str,
    coder_b_name: str,
    ratings_a: Sequence[str | None],
    ratings_b: Sequence[str | None],
    all_categories: Sequence[str],
    n_boot: int,
    seed: int,
    is_binary_code: bool = False,
) -> PairwiseComparisonResult:
    pair_units = [[a, b] for a, b in zip(ratings_a, ratings_b)]
    usable = [u for u in pair_units if u[0] is not None and u[1] is not None]
    pa = compute_percent_agreement(pair_units)
    alpha = compute_krippendorff_alpha_nominal(pair_units)
    boot = bootstrap_alpha_ci(pair_units, n_boot=n_boot, seed=seed)
    kappa_res = compute_cohen_kappa_with_ci(ratings_a, ratings_b, categories=all_categories)
    ac1 = compute_gwet_ac1(pair_units, num_categories=max(2, len(all_categories)))
    specific, cls_metrics, macro_f1 = _compute_specific_agreement_and_f1(
        ratings_a, ratings_b, all_categories
    )
    cm = _build_confusion_matrix(
        ratings_a, ratings_b, all_categories, coder_a_name, coder_b_name
    )
    skew_flag, skew_reasons, _ = _evaluate_skew_and_coverage_warnings(
        units=pair_units,
        coder_names=[coder_a_name, coder_b_name],
        all_expected_categories=all_categories,
        percent_agreement=pa,
        alpha=alpha,
        is_binary_code=is_binary_code,
    )

    return PairwiseComparisonResult(
        coder_a=coder_a_name,
        coder_b=coder_b_name,
        n_usable=len(usable),
        percent_agreement=pa,
        krippendorff_alpha=alpha,
        alpha_ci_lower=boot.ci_lower,
        alpha_ci_upper=boot.ci_upper,
        alpha_undefined_draw_rate=boot.undefined_draw_rate,
        sparse_bootstrap_warning=boot.sparse_bootstrap_warning,
        cohen_kappa=kappa_res.kappa,
        cohen_kappa_se=kappa_res.se,
        cohen_kappa_ci_lower=kappa_res.ci_lower,
        cohen_kappa_ci_upper=kappa_res.ci_upper,
        gwet_ac1=ac1,
        decision_band=classify_alpha_decision_band(alpha),
        specific_agreement=specific,
        classification_by_category=cls_metrics,
        macro_f1=macro_f1,
        confusion_matrix=cm,
        skew_or_rarity_warning=skew_flag,
        skew_warning_reasons=skew_reasons,
    )


def _normalize_single_coder_value(
    raw_value: list[str] | str | None,
    *,
    case_id: str,
    coder_name: str,
    assignable_lower_map: dict[str, str],
    out_of_schema: list[OutOfSchemaRating],
) -> str | None:
    if raw_value is None:
        return None
    if isinstance(raw_value, list):
        cleaned = [str(v).strip() for v in raw_value if str(v).strip()]
        if not cleaned:
            return None
        if len(cleaned) > 1:
            out_of_schema.append(
                OutOfSchemaRating(
                    case_id=case_id,
                    coder=coder_name,
                    raw_value=", ".join(cleaned),
                    reason="Multiple codes provided in single-code mode.",
                )
            )
            return None
        token = cleaned[0]
    else:
        token = str(raw_value).strip()
        if not token:
            return None

    canonical = assignable_lower_map.get(token.lower())
    if canonical is None:
        out_of_schema.append(
            OutOfSchemaRating(
                case_id=case_id,
                coder=coder_name,
                raw_value=token,
                reason=f"Code '{token}' is not an active assignable code_id in the frozen protocol.",
            )
        )
        return None
    return canonical


def _normalize_multi_coder_value(
    raw_value: list[str] | None,
    *,
    case_id: str,
    coder_name: str,
    assignable_lower_map: dict[str, str],
    allow_empty_multicode: bool,
    out_of_schema: list[OutOfSchemaRating],
) -> set[str] | None:
    if raw_value is None:
        return None
    result: set[str] = set()
    invalid_found = False
    for item in raw_value:
        token = str(item).strip()
        if not token:
            continue
        canonical = assignable_lower_map.get(token.lower())
        if canonical is None:
            invalid_found = True
            out_of_schema.append(
                OutOfSchemaRating(
                    case_id=case_id,
                    coder=coder_name,
                    raw_value=token,
                    reason=f"Code '{token}' is not an active assignable code_id in the frozen protocol.",
                )
            )
        else:
            result.add(canonical)
    if invalid_found:
        return None
    if not result and not allow_empty_multicode:
        out_of_schema.append(
            OutOfSchemaRating(
                case_id=case_id,
                coder=coder_name,
                raw_value="[]",
                reason="Empty multi-code rating provided when allow_empty_multicode=False.",
            )
        )
        return None
    return result


def compute_calibration_reliability(
    *,
    snapshot: ProtocolSnapshot,
    case_ids: Sequence[str],
    coder_ratings: dict[str, Sequence[list[str] | None]],
    human_coder_names: Sequence[str],
    ai_coder_names: Sequence[str],
    ai_error_flags_by_case: dict[str, bool] | None = None,
    n_boot: int = 2000,
    seed: int = 202604,
) -> CalibrationReliabilityReport:
    """Compute complete Stage 2 reliability diagnostics for single-code or multi-code protocols.

    `coder_ratings[coder][i]` is:
      - `None` if that coder did NOT provide a valid rating (missing human or AI_Error).
      - `list[str]` (including `[]` for valid "No code applies" in multi-code mode when allowed).
    """
    assignable_codes = snapshot.assignable_codes
    assignable_ids = [c.code_id for c in assignable_codes]
    assignable_name_map = {c.code_id: c.name for c in assignable_codes}
    assignable_lower_map = {c.code_id.lower(): c.code_id for c in assignable_codes}

    coder_names = list(coder_ratings.keys())
    n_attempted = len(case_ids)
    out_of_schema: list[OutOfSchemaRating] = []

    ai_error_map = ai_error_flags_by_case or {}
    n_ai_error = sum(1 for cid in case_ids if ai_error_map.get(cid, False))

    if snapshot.coding_mode == "single":
        norm_by_coder: dict[str, list[str | None]] = {}
        for cname in coder_names:
            raw_seq = coder_ratings[cname]
            norm_by_coder[cname] = [
                _normalize_single_coder_value(
                    raw_seq[i] if i < len(raw_seq) else None,
                    case_id=case_ids[i],
                    coder_name=cname,
                    assignable_lower_map=assignable_lower_map,
                    out_of_schema=out_of_schema,
                )
                for i in range(n_attempted)
            ]

        n_missing_human = sum(
            1
            for i in range(n_attempted)
            if any(norm_by_coder[h][i] is None for h in human_coder_names if h in norm_by_coder)
        )

        all_units = [[norm_by_coder[c][i] for c in coder_names] for i in range(n_attempted)]
        n_usable = sum(1 for u in all_units if sum(1 for r in u if r is not None) >= 2)

        # Pairwise comparisons ordered with Human-Human first, then Human-AI, then AI-AI
        ordered_pairs: list[tuple[str, str]] = []
        for idx_a in range(len(coder_names)):
            for idx_b in range(idx_a + 1, len(coder_names)):
                ordered_pairs.append((coder_names[idx_a], coder_names[idx_b]))

        pairwise_results: list[PairwiseComparisonResult] = []
        for pair_idx, (ca, cb) in enumerate(ordered_pairs):
            pairwise_results.append(
                _compute_pairwise_single(
                    coder_a_name=ca,
                    coder_b_name=cb,
                    ratings_a=norm_by_coder[ca],
                    ratings_b=norm_by_coder[cb],
                    all_categories=assignable_ids,
                    n_boot=n_boot,
                    seed=seed + 17 * (pair_idx + 1),
                )
            )

        primary_alpha = compute_krippendorff_alpha_nominal(all_units)
        primary_boot = bootstrap_alpha_ci(all_units, n_boot=n_boot, seed=seed)
        primary_pa = compute_percent_agreement(all_units)
        primary_ac1 = compute_gwet_ac1(all_units, num_categories=max(2, len(assignable_ids)))
        skew_flag, skew_reasons, cat_counts = _evaluate_skew_and_coverage_warnings(
            units=all_units,
            coder_names=coder_names,
            all_expected_categories=assignable_ids,
            percent_agreement=primary_pa,
            alpha=primary_alpha,
        )

        # Two-coder Cohen's kappa, specific agreement, F1, and primary confusion matrix
        primary_pair: PairwiseComparisonResult | None = None
        if len(coder_names) == 2 and pairwise_results:
            primary_pair = pairwise_results[0]
        elif human_coder_names and ai_coder_names:
            primary_pair = next(
                (p for p in pairwise_results if p.coder_a == human_coder_names[0] and p.coder_b == ai_coder_names[0]),
                pairwise_results[0] if pairwise_results else None,
            )

        # Human-Human baseline parity when 2 humans and AI errors exist
        hh_all: float | None = None
        hh_ai_usable: float | None = None
        if len(human_coder_names) >= 2:
            h1, h2 = human_coder_names[0], human_coder_names[1]
            hh_units_all = [[norm_by_coder[h1][i], norm_by_coder[h2][i]] for i in range(n_attempted)]
            hh_all = compute_krippendorff_alpha_nominal(hh_units_all)
            if n_ai_error > 0:
                hh_units_ai_ok = [
                    [norm_by_coder[h1][i], norm_by_coder[h2][i]]
                    for i in range(n_attempted)
                    if not ai_error_map.get(case_ids[i], False)
                ]
                hh_ai_usable = compute_krippendorff_alpha_nominal(hh_units_ai_ok)
            else:
                hh_ai_usable = hh_all

        return CalibrationReliabilityReport(
            coding_mode="single",
            coders=coder_names,
            n_attempted=n_attempted,
            n_usable=n_usable,
            n_ai_error=n_ai_error,
            n_missing_human=n_missing_human,
            n_dual_empty=0,
            out_of_schema_entries=out_of_schema,
            primary_alpha=primary_alpha,
            primary_alpha_ci_lower=primary_boot.ci_lower,
            primary_alpha_ci_upper=primary_boot.ci_upper,
            primary_alpha_undefined_draw_rate=primary_boot.undefined_draw_rate,
            sparse_bootstrap_warning=primary_boot.sparse_bootstrap_warning,
            percent_agreement=primary_pa,
            gwet_ac1=primary_ac1,
            cohen_kappa=primary_pair.cohen_kappa if primary_pair else None,
            cohen_kappa_se=primary_pair.cohen_kappa_se if primary_pair else None,
            cohen_kappa_ci_lower=primary_pair.cohen_kappa_ci_lower if primary_pair else None,
            cohen_kappa_ci_upper=primary_pair.cohen_kappa_ci_upper if primary_pair else None,
            decision_band=classify_alpha_decision_band(primary_alpha),
            skew_or_rarity_warning=skew_flag,
            skew_warning_reasons=skew_reasons,
            category_counts=cat_counts,
            specific_agreement=primary_pair.specific_agreement if primary_pair else {},
            macro_f1=primary_pair.macro_f1 if primary_pair else None,
            classification_by_category=(
                primary_pair.classification_by_category if primary_pair else {}
            ),
            confusion_matrix=primary_pair.confusion_matrix if primary_pair else None,
            pairwise_comparisons=pairwise_results,
            human_human_alpha_all=hh_all,
            human_human_alpha_ai_usable=hh_ai_usable,
        )

    # -----------------------------------------------------------------------
    # MULTI-CODE DECOMPOSITION: per-code binary (0/1) metrics + set-level metrics
    # -----------------------------------------------------------------------
    norm_sets: dict[str, list[set[str] | None]] = {}
    for cname in coder_names:
        raw_seq = coder_ratings[cname]
        norm_sets[cname] = [
            _normalize_multi_coder_value(
                raw_seq[i] if i < len(raw_seq) else None,
                case_id=case_ids[i],
                coder_name=cname,
                assignable_lower_map=assignable_lower_map,
                allow_empty_multicode=snapshot.allow_empty_multicode,
                out_of_schema=out_of_schema,
            )
            for i in range(n_attempted)
        ]

    n_missing_human = sum(
        1
        for i in range(n_attempted)
        if any(norm_sets[h][i] is None for h in human_coder_names if h in norm_sets)
    )
    n_usable = sum(
        1
        for i in range(n_attempted)
        if sum(1 for c in coder_names if norm_sets[c][i] is not None) >= 2
    )

    # Set-level Exact-Set Agreement and Jaccard (separating dual-empty from non-empty units)
    n_dual_empty = 0
    n_non_empty_units = 0
    exact_matches: list[float] = []
    jaccard_non_empty_scores: list[float] = []
    jaccard_all_scores: list[float] = []

    for i in range(n_attempted):
        valid_sets = [norm_sets[c][i] for c in coder_names if norm_sets[c][i] is not None]
        if len(valid_sets) < 2:
            continue

        all_empty = all(len(s) == 0 for s in valid_sets if s is not None)
        if all_empty:
            n_dual_empty += 1
        else:
            n_non_empty_units += 1

        pair_exact: list[float] = []
        pair_jaccard_all: list[float] = []
        pair_jaccard_ne: list[float] = []
        for idx_a in range(len(valid_sets)):
            for idx_b in range(idx_a + 1, len(valid_sets)):
                sa = valid_sets[idx_a]
                sb = valid_sets[idx_b]
                assert sa is not None and sb is not None
                pair_exact.append(1.0 if sa == sb else 0.0)
                union = sa | sb
                if not union:
                    pair_jaccard_all.append(1.0)
                else:
                    score = len(sa & sb) / float(len(union))
                    pair_jaccard_all.append(score)
                    pair_jaccard_ne.append(score)

        exact_matches.append(sum(pair_exact) / len(pair_exact))
        jaccard_all_scores.append(sum(pair_jaccard_all) / len(pair_jaccard_all))
        if pair_jaccard_ne:
            jaccard_non_empty_scores.append(sum(pair_jaccard_ne) / len(pair_jaccard_ne))

    exact_set_agreement = (sum(exact_matches) / len(exact_matches)) if exact_matches else None
    mean_jaccard_non_empty = (
        sum(jaccard_non_empty_scores) / len(jaccard_non_empty_scores)
        if jaccard_non_empty_scores
        else None
    )
    mean_jaccard_all = (
        sum(jaccard_all_scores) / len(jaccard_all_scores) if jaccard_all_scores else None
    )

    per_code_results: list[PerCodeBinaryResult] = []
    category_counts: dict[str, int] = {}
    any_skew = False
    aggregate_skew_reasons: list[str] = []

    ordered_pairs = [
        (coder_names[a], coder_names[b])
        for a in range(len(coder_names))
        for b in range(a + 1, len(coder_names))
    ]

    for code_idx, code_id in enumerate(assignable_ids):
        bin_by_coder: dict[str, list[str | None]] = {}
        for cname in coder_names:
            bin_by_coder[cname] = [
                None
                if norm_sets[cname][i] is None
                else ("1" if code_id in (norm_sets[cname][i] or set()) else "0")
                for i in range(n_attempted)
            ]

        bin_units = [[bin_by_coder[c][i] for c in coder_names] for i in range(n_attempted)]
        code_alpha = compute_krippendorff_alpha_nominal(bin_units)
        code_boot = bootstrap_alpha_ci(bin_units, n_boot=n_boot, seed=seed + 101 * (code_idx + 1))
        code_pa = compute_percent_agreement(bin_units)
        code_ac1 = compute_gwet_ac1(bin_units, num_categories=2)
        code_skew, code_skew_reasons, prev_counts = _evaluate_skew_and_coverage_warnings(
            units=bin_units,
            coder_names=coder_names,
            all_expected_categories=["1", "0"],
            percent_agreement=code_pa,
            alpha=code_alpha,
            is_binary_code=True,
        )
        category_counts[code_id] = prev_counts.get("1", 0)
        if code_skew:
            any_skew = True
            for r in code_skew_reasons:
                aggregate_skew_reasons.append(f"[{code_id}] {r}")

        code_pairwise: list[PairwiseComparisonResult] = []
        for p_idx, (ca, cb) in enumerate(ordered_pairs):
            code_pairwise.append(
                _compute_pairwise_single(
                    coder_a_name=ca,
                    coder_b_name=cb,
                    ratings_a=bin_by_coder[ca],
                    ratings_b=bin_by_coder[cb],
                    all_categories=["1", "0"],
                    n_boot=n_boot,
                    seed=seed + 101 * (code_idx + 1) + 7 * (p_idx + 1),
                    is_binary_code=True,
                )
            )

        primary_bin_pair = (
            next(
                (
                    p
                    for p in code_pairwise
                    if human_coder_names
                    and ai_coder_names
                    and p.coder_a == human_coder_names[0]
                    and p.coder_b == ai_coder_names[0]
                ),
                code_pairwise[0] if code_pairwise else None,
            )
        )
        pos_metrics = (
            primary_bin_pair.classification_by_category.get("1") if primary_bin_pair else None
        )

        per_code_results.append(
            PerCodeBinaryResult(
                code_id=code_id,
                code_name=assignable_name_map[code_id],
                n_usable=sum(1 for u in bin_units if sum(1 for r in u if r is not None) >= 2),
                prevalence_counts=prev_counts,
                percent_agreement=code_pa,
                krippendorff_alpha=code_alpha,
                alpha_ci_lower=code_boot.ci_lower,
                alpha_ci_upper=code_boot.ci_upper,
                alpha_undefined_draw_rate=code_boot.undefined_draw_rate,
                sparse_bootstrap_warning=code_boot.sparse_bootstrap_warning,
                cohen_kappa=primary_bin_pair.cohen_kappa if primary_bin_pair else None,
                cohen_kappa_se=primary_bin_pair.cohen_kappa_se if primary_bin_pair else None,
                cohen_kappa_ci_lower=(
                    primary_bin_pair.cohen_kappa_ci_lower if primary_bin_pair else None
                ),
                cohen_kappa_ci_upper=(
                    primary_bin_pair.cohen_kappa_ci_upper if primary_bin_pair else None
                ),
                gwet_ac1=code_ac1,
                positive_agreement=(
                    primary_bin_pair.specific_agreement.get("1") if primary_bin_pair else None
                ),
                negative_agreement=(
                    primary_bin_pair.specific_agreement.get("0") if primary_bin_pair else None
                ),
                precision=pos_metrics.precision if pos_metrics else None,
                recall=pos_metrics.recall if pos_metrics else None,
                f1=pos_metrics.f1 if pos_metrics else None,
                confusion_matrix=primary_bin_pair.confusion_matrix if primary_bin_pair else None,
                decision_band=classify_alpha_decision_band(code_alpha),
                skew_or_rarity_warning=code_skew,
                skew_warning_reasons=code_skew_reasons,
                pairwise=code_pairwise,
            )
        )

    # Headline multi-code summary: use the minimum defined per-code alpha as conservative gate metric
    # (or None if any code is undefined and no valid code exists), while exposing ALL per-code results.
    defined_alphas = [r.krippendorff_alpha for r in per_code_results if r.krippendorff_alpha is not None]
    mean_alpha = (sum(defined_alphas) / len(defined_alphas)) if defined_alphas else None
    min_alpha = min(defined_alphas) if defined_alphas else None
    any_undefined_code = any(r.krippendorff_alpha is None for r in per_code_results)
    headline_band = (
        "insufficient_or_undefined"
        if (any_undefined_code and not defined_alphas)
        else classify_alpha_decision_band(min_alpha)
    )

    # Human-Human baseline parity for multi-code (mean binary alpha across assignable codes)
    hh_all_multi: float | None = None
    hh_ai_usable_multi: float | None = None
    if len(human_coder_names) >= 2:
        h1, h2 = human_coder_names[0], human_coder_names[1]
        all_vals: list[float] = []
        usable_vals: list[float] = []
        for code_id in assignable_ids:
            u_all = [
                [
                    None if norm_sets[h1][i] is None else ("1" if code_id in (norm_sets[h1][i] or set()) else "0"),
                    None if norm_sets[h2][i] is None else ("1" if code_id in (norm_sets[h2][i] or set()) else "0"),
                ]
                for i in range(n_attempted)
            ]
            a_all = compute_krippendorff_alpha_nominal(u_all)
            if a_all is not None:
                all_vals.append(a_all)
            if n_ai_error > 0:
                u_ok = [u_all[i] for i in range(n_attempted) if not ai_error_map.get(case_ids[i], False)]
                a_ok = compute_krippendorff_alpha_nominal(u_ok)
                if a_ok is not None:
                    usable_vals.append(a_ok)
            elif a_all is not None:
                usable_vals.append(a_all)
        hh_all_multi = (sum(all_vals) / len(all_vals)) if all_vals else None
        hh_ai_usable_multi = (sum(usable_vals) / len(usable_vals)) if usable_vals else None

    return CalibrationReliabilityReport(
        coding_mode="multi",
        coders=coder_names,
        n_attempted=n_attempted,
        n_usable=n_usable,
        n_ai_error=n_ai_error,
        n_missing_human=n_missing_human,
        n_dual_empty=n_dual_empty,
        out_of_schema_entries=out_of_schema,
        primary_alpha=mean_alpha,
        percent_agreement=exact_set_agreement,
        decision_band=headline_band,
        skew_or_rarity_warning=any_skew,
        skew_warning_reasons=aggregate_skew_reasons,
        category_counts=category_counts,
        human_human_alpha_all=hh_all_multi,
        human_human_alpha_ai_usable=hh_ai_usable_multi,
        per_code_results=per_code_results,
        exact_set_agreement=exact_set_agreement,
        mean_jaccard_non_empty=mean_jaccard_non_empty,
        mean_jaccard_all_units=mean_jaccard_all,
        n_non_empty_units=n_non_empty_units,
        sparse_bootstrap_warning=any(r.sparse_bootstrap_warning for r in per_code_results),
    )


def compute_repeatability_metrics(
    *,
    snapshot: ProtocolSnapshot,
    case_ids: Sequence[str],
    runs_by_case: dict[str, list[list[str] | None]],
) -> dict[str, Any]:
    """Evaluate 3-run AI repeatability stability and flag unstable case IDs."""
    unstable_case_ids: list[str] = []
    valid_run_units: list[list[str | None]] = []

    for cid in case_ids:
        runs = runs_by_case.get(cid, [])
        serialized = [
            None if r is None else "|".join(sorted(r))
            for r in runs
        ]
        valid_run_units.append(serialized)
        non_null = [s for s in serialized if s is not None]
        if len(set(non_null)) > 1 or len(non_null) < len(runs):
            unstable_case_ids.append(cid)

    alpha = compute_krippendorff_alpha_nominal(valid_run_units)
    pa = compute_percent_agreement(valid_run_units)
    stable_count = len(case_ids) - len(unstable_case_ids)
    exact_stability_rate = (stable_count / len(case_ids)) if case_ids else None

    return {
        "n_cases": len(case_ids),
        "n_runs": max((len(v) for v in runs_by_case.values()), default=0),
        "repeatability_alpha": alpha,
        "pairwise_agreement": pa,
        "exact_stability_rate": exact_stability_rate,
        "unstable_case_ids": unstable_case_ids,
        "coding_mode": snapshot.coding_mode,
    }
