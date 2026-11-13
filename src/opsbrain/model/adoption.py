"""The fixed adoption rule for experiment R2 (declared BEFORE any v2 TEST result was seen).

R2 (intercept-only rolling recalibration) is adopted for Session 2.4 ONLY IF, for BOTH
checkpoints, on the TEST rows purchased from 2017-12 on (identical rows for all predictors):

    ECE(R2) < ECE(static)   AND   log loss(R2) < log loss(static)
    AND   AUC(R2) >= AUC(static) - 0.005

Otherwise the static calibrator stays. This is the ONLY decision TEST data may inform.
"""

AUC_TOLERANCE = 0.005
# Guards the boundary "exactly 0.005 below passes" against floating-point noise in the subtraction.
FLOAT_SLACK = 1e-12

CHECKPOINTS = ("A", "B")
NEEDED = ("ece", "log_loss", "auc")


def compare_checkpoint(static: dict, r2: dict) -> dict:
    """The three comparisons for one checkpoint. Inputs are dicts with ece, log_loss and auc."""
    for name, values in (("static", static), ("r2", r2)):
        missing = [k for k in NEEDED if values.get(k) is None]
        if missing:
            raise ValueError(f"{name} metrics are missing: {missing}")
    return {
        "ece_better": r2["ece"] < static["ece"],
        "log_loss_better": r2["log_loss"] < static["log_loss"],
        "auc_ok": r2["auc"] >= static["auc"] - AUC_TOLERANCE - FLOAT_SLACK,
        "static": dict(static),
        "r2": dict(r2),
    }


def adoption_verdict(by_checkpoint: dict) -> dict:
    """The verdict. `by_checkpoint` = {'A': {'static': {...}, 'r2': {...}}, 'B': {...}}.

    Returns {'adopt': bool, 'A': comparisons, 'B': comparisons}. Both checkpoints are required.
    """
    missing = [c for c in CHECKPOINTS if c not in by_checkpoint]
    if missing:
        raise ValueError(f"The rule needs both checkpoints; missing: {missing}")
    verdict = {c: compare_checkpoint(by_checkpoint[c]["static"], by_checkpoint[c]["r2"])
               for c in CHECKPOINTS}  # fmt: skip
    all_pass = all(
        v["ece_better"] and v["log_loss_better"] and v["auc_ok"] for v in verdict.values()
    )
    return {"adopt": all_pass, **verdict}
