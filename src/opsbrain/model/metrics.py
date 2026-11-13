"""Reusable prediction-quality metrics (scikit-learn).

Probabilities are clipped to [CLIP_LOW, CLIP_HIGH] before the log loss, so a 0 or 1 never
gives an infinite loss. The Brier score and the ranking metrics use the probabilities as given.
"""

import numpy as np
from sklearn.metrics import average_precision_score, brier_score_loss, log_loss, roc_auc_score

CLIP_LOW = 0.001
CLIP_HIGH = 0.999


def _arrays(y_true, y_prob):
    y = np.asarray(y_true, dtype=int)
    p = np.asarray(y_prob, dtype=float)
    if len(y) != len(p):
        raise ValueError("y_true and y_prob must have the same length")
    return y, p


def clip_probabilities(y_prob):
    return np.clip(np.asarray(y_prob, dtype=float), CLIP_LOW, CLIP_HIGH)


def brier(y_true, y_prob) -> float:
    y, p = _arrays(y_true, y_prob)
    return float(brier_score_loss(y, p))


def logloss(y_true, y_prob) -> float:
    y, p = _arrays(y_true, y_prob)
    return float(log_loss(y, clip_probabilities(p), labels=[0, 1]))


def auc(y_true, y_prob) -> float | None:
    """ROC AUC, or None when only one class is present (AUC is undefined then)."""
    y, p = _arrays(y_true, y_prob)
    if len(set(y.tolist())) < 2:
        return None
    return float(roc_auc_score(y, p))


def pr_auc(y_true, y_prob) -> float | None:
    """Average precision (area under the precision-recall curve); None without any late order."""
    y, p = _arrays(y_true, y_prob)
    if y.sum() == 0:
        return None
    return float(average_precision_score(y, p))


def all_metrics(y_true, y_prob) -> dict:
    """n, late rate and the four metrics. Empty input gives only n = 0."""
    y, p = _arrays(y_true, y_prob)
    if len(y) == 0:
        return {"n": 0, "late_rate": None, "roc_auc": None, "pr_auc": None, "brier": None,
                "log_loss": None}  # fmt: skip
    return {
        "n": len(y),
        "late_rate": float(y.mean()),
        "roc_auc": auc(y, p),
        "pr_auc": pr_auc(y, p),
        "brier": brier(y, p),
        "log_loss": logloss(y, p),
    }


def constant_reference(y_true, rate: float) -> dict:
    """Brier score and log loss of predicting the same probability (`rate`) for every row."""
    y = np.asarray(y_true, dtype=int)
    p = np.full(len(y), float(rate))
    if len(y) == 0:
        return {"rate": rate, "brier": None, "log_loss": None}
    return {"rate": float(rate), "brier": brier(y, p), "log_loss": logloss(y, p)}


# ---------------------------------------------------------------- calibration metrics (2.3)


def equal_frequency_bins(y_prob, n_bins: int) -> list:
    """Index arrays of `n_bins` groups of (nearly) equal size, ordered by predicted probability.

    Ties are broken by row position (a stable sort), so the result is deterministic.
    """
    order = np.argsort(np.asarray(y_prob, dtype=float), kind="mergesort")
    return [chunk for chunk in np.array_split(order, n_bins) if len(chunk) > 0]


def reliability_table(y_true, y_prob, n_bins: int = 10) -> list:
    """Per equal-frequency bin: dicts with n, mean predicted probability and observed rate."""
    y, p = _arrays(y_true, y_prob)
    return [
        {"bin": i + 1, "n": len(idx), "mean_pred": float(p[idx].mean()),
         "observed": float(y[idx].mean())}
        for i, idx in enumerate(equal_frequency_bins(p, n_bins))
    ]  # fmt: skip


def ece(y_true, y_prob, n_bins: int = 10) -> float | None:
    """Expected calibration error: sum over bins of (n_bin / n) x |mean predicted - observed|."""
    y, p = _arrays(y_true, y_prob)
    if len(y) == 0:
        return None
    table = reliability_table(y, p, n_bins)
    return float(sum(r["n"] / len(y) * abs(r["mean_pred"] - r["observed"]) for r in table))


def logit(y_prob):
    """Log-odds of probabilities clipped to [CLIP_LOW, CLIP_HIGH]."""
    p = clip_probabilities(y_prob)
    return np.log(p / (1.0 - p))


def calibration_slope_intercept(y_true, y_prob) -> tuple:
    """(slope, intercept) of a logistic regression of the outcome on the log-odds of the prediction.

    Ideal: slope 1, intercept 0. Returns (None, None) when it is undefined (one class only, or
    the same prediction for every row).
    """
    from sklearn.linear_model import LogisticRegression

    y, p = _arrays(y_true, y_prob)
    scores = logit(p)
    if len(set(y.tolist())) < 2 or float(np.std(scores)) < 1e-12:
        return None, None
    model = LogisticRegression(C=np.inf, max_iter=1000).fit(scores.reshape(-1, 1), y)
    return float(model.coef_[0][0]), float(model.intercept_[0])


def full_metrics(y_true, y_prob, n_bins: int = 10) -> dict:
    """all_metrics plus ECE, calibration slope and calibration intercept."""
    result = all_metrics(y_true, y_prob)
    if result["n"] == 0:
        return {**result, "ece": None, "cal_slope": None, "cal_intercept": None}
    slope, intercept = calibration_slope_intercept(y_true, y_prob)
    return {**result, "ece": ece(y_true, y_prob, n_bins), "cal_slope": slope,
            "cal_intercept": intercept}  # fmt: skip
