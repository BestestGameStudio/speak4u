"""Fit and validate local acoustic response directions."""
from __future__ import annotations

import numpy as np

from .weight_features import SCALES


def trial_plan(size, step, seed):
    rng = np.random.default_rng(seed)
    axes = np.eye(size)
    # Keep independent mixtures out of the fit to test superposition.
    mixtures = rng.choice((-1, 1), size=(6, size)) / np.sqrt(size)
    return [
        {"id": f"{kind}-{index + 1:02d}", "kind": kind, "weights": (step * weights).tolist()}
        for kind, rows in (("axis", axes), ("mixture", mixtures))
        for index, weights in enumerate(rows)
    ]


def fit(probes, observations, axes, step, ridge, collateral, scales=SCALES):
    names = list(scales)
    x = np.asarray([probe["weights"] for probe in probes]) / step
    train = np.array([probe["kind"] == "axis" for probe in probes])
    # Each pair contributes once after averaging its responses across cases.
    y = np.array([
        [
            (plus["delta"][name] - minus["delta"][name]) / (2 * scales[name])
            if plus["delta"][name] is not None and minus["delta"][name] is not None else np.nan
            for name in names
        ]
        for plus, minus in observations
    ]).reshape(len(probes), -1, len(names))
    counts = np.isfinite(y).sum(axis=1)
    measured = np.divide(np.nansum(y, axis=1), counts,
                         out=np.full(counts.shape, np.nan), where=counts > 0)
    coefficients, evaluation, rankings, missing = {}, {}, {}, []
    for index, name in enumerate(names):
        values = measured[:, index]
        observed = train & np.isfinite(values)
        if observed.sum() < 0.8 * train.sum():
            missing.append(name)
            continue
        design = x[observed]
        weights = np.linalg.solve(design.T @ design + ridge * np.eye(x.shape[1]), design.T @ values[observed])
        coefficients[name] = weights
        test = ~train & (counts[:, index] == y.shape[1])
        actual = values[test]
        prediction = x[test] @ weights
        scale = scales[name]
        axis_rows = []
        for axis, value, case_values in zip(axes, values[train], y[train, :, index]):
            if np.isfinite(value):
                axis_rows.append({
                    "coordinate": axis["id"],
                    "mean_paired_delta": float(value * scale),
                    "case_paired_deltas": [float(v * scale) if np.isfinite(v) else None for v in case_values],
                })
        rankings[name] = sorted(axis_rows, key=lambda row: abs(row["mean_paired_delta"]), reverse=True)
        complete = train & (counts[:, index] == y.shape[1])
        evaluation[name] = {
            "observed_axes": int(observed.sum()),
            "complete_axes": int(complete.sum()),
            "test_pairs": int(test.sum()),
            "rmse": float(np.sqrt(np.mean((actual - prediction)**2)) * scale) if test.any() else None,
            "zero_change_rmse": float(np.sqrt(np.mean(actual**2)) * scale) if test.any() else None,
            "test_sign_agreement": float(np.mean(np.sign(actual) == np.sign(prediction))) if test.any() else None,
            "axis_case_sign_agreement": float(np.mean(np.all(np.sign(y[complete, :, index])
                                                            == np.sign(values[complete, None]), axis=1)))
            if complete.any() else None,
        }
    directions = {}
    single_axes = []
    for name in names:
        if name not in coefficients:
            continue
        target = coefficients[name]
        others = np.asarray([value for metric, value in coefficients.items() if metric != name]).reshape(-1, x.shape[1])
        if not np.any(target):
            continue
        penalty = np.eye(x.shape[1]) + collateral * (others.T @ others)
        supported = np.isfinite(measured[train, names.index(name)])
        direction = np.zeros(x.shape[1])
        direction[supported] = np.linalg.solve(penalty[np.ix_(supported, supported)], target[supported])
        direction /= np.linalg.norm(direction)
        directions[name] = {
            "weights": (step * direction).tolist(),
            "predicted_delta": {metric: float(coef @ direction * scales[metric])
                                for metric, coef in coefficients.items()},
        }
        # A shared sign on all discovery cases can favor a simple edit even if
        # the linear mixture predictor fails. Compare at most two such edits.
        responses = y[train, :, names.index(name)]
        stable = np.sign(np.mean(responses, axis=1))
        target_floor = np.min(responses * stable[:, None], axis=1)
        off_target = np.linalg.norm(others, axis=0) / np.sqrt(max(len(others), 1))
        scores = target_floor / (1 + off_target)
        scores = np.where(np.isfinite(scores) & (target_floor >= 1), scores, -np.inf)
        index = int(np.argmax(scores))
        if np.isfinite(scores[index]):
            signed_axis = np.zeros(x.shape[1])
            signed_axis[index] = stable[index]
            single_axes.append((float(scores[index]), name, index, signed_axis))
    for _, name, index, direction in sorted(single_axes, key=lambda entry: -entry[0])[:2]:
        directions[f"{name}-axis"] = {
            "target": name,
            "coordinate": axes[index]["id"],
            "weights": (step * direction).tolist(),
            "predicted_delta": {metric: float(coef @ direction * scales[metric])
                                for metric, coef in coefficients.items()},
        }
    return {
        "coefficients_per_step": {k: (v * scales[k]).tolist() for k, v in coefficients.items()},
        "mixture_test": evaluation, "axis_effects": rankings, "missing_metrics": missing,
        "directions": directions,
    }


def validate(name, cases, baselines, scales=SCALES):
    results = []
    for (case_id, dose, plus, minus), baseline in zip(cases, baselines):
        p, m = plus["delta"], minus["delta"]
        effect = {k: (p[k] - m[k]) / 2 if p[k] is not None and m[k] is not None else None
                  for k in scales}
        collateral = [max(abs(p[k]), abs(m[k])) / scale for k, scale in scales.items()
                      if k != name and p[k] is not None and m[k] is not None]
        spill = float(np.sqrt(np.mean(np.square(collateral)))) if collateral else None
        repeat = baseline["repeat_delta"][name]
        correct_signs = bool(p[name] is not None and m[name] is not None and p[name] > 0 > m[name])
        audible_scale = max(scales[name], 2 * abs(repeat)) if repeat is not None else scales[name]
        complete = effect[name] is not None and len(collateral) == len(scales) - 1
        sufficient = complete and effect[name] >= dose * audible_scale
        speaker_ok = "speaker_cosine" not in scales or name == "speaker_cosine" or (
            p["speaker_cosine"] is not None and m["speaker_cosine"] is not None
            and min(p["speaker_cosine"], m["speaker_cosine"]) >= -scales["speaker_cosine"]
        )
        results.append({
            "case": case_id, "dose": dose, "paired_delta": effect, "positive_delta": p, "negative_delta": m,
            "correct_signs": correct_signs, "complete_measurements": complete,
            "collateral_rms_in_scale_units": spill,
            "passes": bool(correct_signs and sufficient and speaker_ok and (spill is None or spill <= effect[name] / scales[name])),
        })
    full = [row for row in results if row["dose"] == 1]
    monotonic = [full_row["paired_delta"][name] is not None and half_row["paired_delta"][name] is not None
                 and full_row["paired_delta"][name] >= half_row["paired_delta"][name] > 0
                 for half_row, full_row in zip(results[::2], results[1::2])]
    return {
        "passes_acoustic_screen": bool(full and all(row["passes"] for row in full)),
        "full_dose_passes": sum(row["passes"] for row in full),
        "full_dose_cases": len(full),
        "monotonic_cases": int(sum(monotonic)),
        "cases": results,
    }
