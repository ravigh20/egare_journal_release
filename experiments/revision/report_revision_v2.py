"""Regenerate compact reviewer-response tables and publication figures."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from .run_revision_v2 import METHODS, LABELS


SHORT = {"egare_cert": "EGARE-CERT", "uniform": "Uniform", "widest": "Width",
         "widest_fair": "Width + fairness", "gates_first": "Gates first",
         "no_blocker": "Contraction", "no_blocker_fair": "Contraction + fairness"}
COLOURS = {"egare_cert": "#513b74", "widest": "#555555",
           "widest_fair": "#087e8b", "no_blocker_fair": "#bd6018"}


def interval_text(item, scale=100., digits=2):
    if item["mean"] is None:
        return "NA"
    return (f"{scale*item['mean']:.{digits}f} "
            f"[{scale*item['ci_lower']:.{digits}f}, {scale*item['ci_upper']:.{digits}f}]")


def report(study):
    summary = json.loads((study / "summary.json").read_bytes())
    execution = json.loads((study / "execution_summary.json").read_bytes())
    design = json.loads((study / "study_design.json").read_bytes())
    final_budget = max(design["budgets"])
    aggregates = [row for row in summary["aggregates"] if row["requested_budget"] == final_budget]
    contrasts = [row for row in summary["paired_contrasts"] if row["requested_budget"] == final_budget]
    lookup = {(row["probe_cost_multiplier"], row["method"]): row for row in aggregates}
    numbers = {"design": {key: design[key] for key in ("study_id", "seeds", "candidate_count", "sharing",
               "probe_cost_multipliers", "budgets", "primary_endpoints", "analysis_status")},
               "execution": execution, "final_budget": final_budget,
               "table_rows": [], "paired_contrasts": contrasts,
               "interpretation": "Fresh fixed-design fairness-factor study; same finite synthetic model family. Pressure was not retuned. No production-efficacy inference."}
    lines = ["EGARE-CERT reviewer-response revision v2: publication numbers", "",
        f"Study: {design['study_id']}",
        f"Seeds: {design['seeds'][0]}–{design['seeds'][-1]}; {execution['independent_seed_blocks']} independent seed blocks, "
        f"{execution['constructed_instances']} price-conditioned instances, {execution['policy_runs']} policy runs, "
        f"{execution['budget_reports']} reports including budget zero.",
        f"All values below use B={final_budget:g}. Front/acceptability means exclude empty oracle sets; denominators retained.",
        "Continuous intervals are descriptive paired-seed/seed-bootstrap 95% intervals. Binary rates use Wilson intervals.",
        "The primary endpoints are frontier recall and newly resolved candidate fraction. Acceptable recall is secondary.", "",
        "Price | Policy | Front recall % [95% CI] | Any true-front certificate | Complete NONEMPTY front | "
        "Newly resolved % [95% CI] | Already resolved at B0 % | Acceptable recall % [95% CI] | Empty-front closure"]
    for price in design["probe_cost_multipliers"]:
        for method in METHODS:
            a = lookup[price, method]
            row = {"probe_cost_multiplier": price, "method": method, "label": SHORT[method],
                **{key: a[key] for key in ("front_recall", "any_true_front_certified", "complete_nonempty_front_identified",
                    "incremental_resolution_fraction", "initial_resolution_fraction", "resolution_fraction",
                    "acceptable_recall", "empty_front_identified", "first_front_cost", "first_front_restricted_cost",
                    "complete_front_cost", "complete_front_restricted_cost", "evidence_cost", "paired_samples")}}
            numbers["table_rows"].append(row)
            any_front, complete, empty = (a[key] for key in
                ("any_true_front_certified", "complete_nonempty_front_identified", "empty_front_identified"))
            lines.append(f"{price} | {SHORT[method]} | {interval_text(a['front_recall'])} | "
                f"{any_front['events']}/{any_front['n']} ({interval_text(any_front)}%) | "
                f"{complete['events']}/{complete['n']} | {interval_text(a['incremental_resolution_fraction'])} | "
                f"{100*a['initial_resolution_fraction']['mean']:.2f} | {interval_text(a['acceptable_recall'])} | "
                f"{empty['events']}/{empty['n']}")
    lines += ["", "Prespecified paired contrasts; differences in percentage points:",
        "Price | Contrast (left minus right) | Frontier recall | Newly resolved | Acceptable recall (secondary)"]
    for c in contrasts:
        lines.append(f"{c['probe_cost_multiplier']} | {SHORT[c['left']]} minus {SHORT[c['right']]} | "
            f"{interval_text(c['front_recall'])} | {interval_text(c['incremental_resolution_fraction'])} | "
            f"{interval_text(c['acceptable_recall'])}")
    lines += ["", "Cost to first frontier certificate; conditional costs are not stand-alone efficiency comparisons:",
        "Price | Policy | Conditional mean cost [CI], number achieved | Budget-restricted mean cost [CI] (nonempty fronts)"]
    for row in numbers["table_rows"]:
        lines.append(f"{row['probe_cost_multiplier']} | {row['label']} | "
            f"{interval_text(row['first_front_cost'],1.,1)}, n={row['first_front_cost']['n']} | "
            f"{interval_text(row['first_front_restricted_cost'],1.,1)}, n={row['first_front_restricted_cost']['n']}")
    lines += ["", "Interpretation:",
        "- Width with identical fairness directly isolates the contribution of forced exploration. The full pressure rule was not tuned after these results.",
        "- A frontier-directed policy may stop before verifying acceptable but dominated candidates; acceptable recall is secondary.",
        "- No nonempty-front completion is inferred from correctly closing an empty-front case.",
        "- Initial known exclusions are common free inputs; newly resolved fractions subtract their contribution.",
        "- Independent seed blocks remain draws from one declared model family, not independently measured application architectures.",
        "- After-action audit counts are repeated consistency checks, not independent statistical trials.",
        "- Exact model/sample agreement validates the declared simulation, not the realism of its security, availability or maintainability proxies."]
    (study / "publication_numbers.json").write_text(json.dumps(numbers, indent=2) + "\n")
    (study / "publication_numbers.txt").write_text("\n".join(lines) + "\n")
    return summary, numbers


def figures(study, summary):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.ticker import MaxNLocator
    plt.rcParams.update({"font.family": "DejaVu Sans", "font.size": 8, "axes.titlesize": 8,
                        "axes.labelsize": 8, "xtick.labelsize": 7, "ytick.labelsize": 7,
                        "legend.fontsize": 7, "svg.fonttype": "none", "pdf.fonttype": 42,
                        "axes.spines.top": False, "axes.spines.right": False})
    destination = study / "figures"
    destination.mkdir(exist_ok=True)
    final_budget = max(a["requested_budget"] for a in summary["aggregates"])
    lookup = {(a["probe_cost_multiplier"], a["method"]): a
               for a in summary["aggregates"] if a["requested_budget"] == final_budget}
    prices = [1, 16, 64]
    selected = ["egare_cert", "widest", "widest_fair", "no_blocker_fair"]
    markers = ["o", "s", "^", "D"]
    fig, axes = plt.subplots(1, 2, figsize=(7.0, 2.85))
    for ax, metric, ylabel in zip(axes, ("front_recall", "incremental_resolution_fraction"),
                                  ("True-front recall (%)", "Newly resolved (%)")):
        for i, method in enumerate(selected):
            values = [lookup[price, method][metric] for price in prices]
            x = [j + (i-1.5)*.035 for j in range(3)]
            means = [100*v["mean"] for v in values]
            errors = [[100*(v["mean"]-v["ci_lower"]) for v in values],
                      [100*(v["ci_upper"]-v["mean"]) for v in values]]
            ax.errorbar(x, means, yerr=errors, color=COLOURS[method], marker=markers[i],
                        markersize=4, linewidth=1.2, elinewidth=.6, capsize=2,
                        linestyle="--" if method == "widest" else "-", label=SHORT[method])
        ax.set_xticks(range(3), ["×1", "×16", "×64"])
        ax.set_xlabel("Predicate price multiplier")
        ax.set_ylabel(ylabel)
        ax.set_ylim(bottom=0)
        ax.yaxis.set_major_locator(MaxNLocator(5))
        ax.grid(axis="y", color="#dddddd", linewidth=.5)
    axes[0].set_title("(a) Frontier recovery; empty fronts excluded")
    axes[1].set_title("(b) Resolution gained beyond budget zero")
    fig.legend(*axes[0].get_legend_handles_labels(), loc="lower center", ncol=2,
               bbox_to_anchor=(.5, -.005), frameon=False)
    fig.tight_layout(rect=(0, .16, 1, 1))
    for extension in ("svg", "pdf", "png"):
        fig.savefig(destination / f"revision_frontier.{extension}", dpi=350, bbox_inches="tight", pad_inches=.04)
    plt.close(fig)

    contrasts = {(c["probe_cost_multiplier"], c["contrast"]): c
                  for c in summary["paired_contrasts"] if c["requested_budget"] == final_budget}
    selected_contrasts = [("fairness_with_width", "Fairness: (width + fairness) − width", "#087e8b", "o"),
                         ("pressure_with_fairness", "Pressure: CERT − (contraction + fairness)", "#513b74", "s")]
    fig, axes = plt.subplots(1, 2, figsize=(7.0, 2.8))
    for ax, metric, title in zip(axes, ("front_recall", "incremental_resolution_fraction"),
                                 ("(a) Difference in true-front recall", "(b) Difference in newly resolved fraction")):
        ax.axhline(0, color="#555555", linewidth=.7)
        for i, (contrast, label, colour, marker) in enumerate(selected_contrasts):
            values = [contrasts[price, contrast][metric] for price in prices]
            means = [100*v["mean"] for v in values]
            errors = [[100*(v["mean"]-v["ci_lower"]) for v in values],
                      [100*(v["ci_upper"]-v["mean"]) for v in values]]
            ax.errorbar([j+(i-.5)*.08 for j in range(3)], means, yerr=errors,
                        color=colour, marker=marker, markersize=4, linewidth=1.2,
                        elinewidth=.9, capsize=3, label=label)
        ax.set_xticks(range(3), ["×1", "×16", "×64"])
        ax.set_xlabel("Predicate price multiplier")
        ax.set_ylabel("Difference (percentage points)")
        ax.set_title(title)
        ax.grid(axis="y", color="#dddddd", linewidth=.5)
        ax.yaxis.set_major_locator(MaxNLocator(6))
    fig.legend(*axes[0].get_legend_handles_labels(), loc="lower center", ncol=1,
               bbox_to_anchor=(.5, -.005), frameon=False)
    fig.tight_layout(rect=(0, .18, 1, 1))
    for extension in ("svg", "pdf", "png"):
        fig.savefig(destination / f"fairness_components.{extension}", dpi=350, bbox_inches="tight", pad_inches=.04)
    plt.close(fig)
    (destination / "captions.txt").write_text(
        "revision_frontier: Fresh frozen study with 16 candidates, 30 new mechanism seeds, matched predicate prices, "
        "and budget 32,000. Panel (a) reports frontier recall over 26 nonempty true fronts; panel (b) reports the fraction "
        "of all candidates newly resolved beyond common budget-zero evidence. Bars are descriptive 95% seed-bootstrap intervals. "
        "All policies use identical inference; two controls receive the same every-tenth-action fairness as EGARE-CERT.\n\n"
        "fairness_components: Prespecified paired contrasts separate forced exploration from dependency pressure "
        "on frontier-directed primary endpoints. Positive values favor the first policy in each legend label. "
        "Intervals are descriptive 95% paired-seed bootstrap intervals. Expensive predicates expose width starvation; "
        "matched fairness repairs much of it, while pressure weighting shows no established additional frontier benefit.\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--study", type=Path, required=True)
    args = parser.parse_args()
    summary, numbers = report(args.study)
    figures(args.study, summary)
    print(json.dumps({"publication_numbers": str(args.study / "publication_numbers.json"),
                      "figures": str(args.study / "figures"), "table_rows": len(numbers["table_rows"])}))
