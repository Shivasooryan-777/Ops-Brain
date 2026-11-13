"""The fixed adoption rule for experiment R2, on tiny hand-made tables."""

import pytest

from opsbrain.model import adoption


def tables(
    a_ece=(0.040, 0.030), a_ll=(0.300, 0.290), a_auc=(0.600, 0.600),
    b_ece=(0.040, 0.030), b_ll=(0.300, 0.290), b_auc=(0.700, 0.700),
):  # fmt: skip
    """Each pair is (static, R2). The defaults pass every condition at both checkpoints."""

    def one(ece, ll, auc):
        return {"static": {"ece": ece[0], "log_loss": ll[0], "auc": auc[0]},
                "r2": {"ece": ece[1], "log_loss": ll[1], "auc": auc[1]}}  # fmt: skip

    return {"A": one(a_ece, a_ll, a_auc), "B": one(b_ece, b_ll, b_auc)}


def test_adopted_only_when_all_three_conditions_hold_at_both_checkpoints():
    verdict = adoption.adoption_verdict(tables())
    assert verdict["adopt"] is True
    for cp in ("A", "B"):
        assert (
            verdict[cp]["ece_better"] and verdict[cp]["log_loss_better"] and verdict[cp]["auc_ok"]
        )


@pytest.mark.parametrize("cp", ["A", "B"])
def test_fails_when_ece_is_not_better_at_one_checkpoint(cp):
    key = f"{cp.lower()}_ece"
    verdict = adoption.adoption_verdict(tables(**{key: (0.030, 0.030)}))  # equal is NOT better
    assert verdict["adopt"] is False
    assert verdict[cp]["ece_better"] is False
    assert verdict[cp]["log_loss_better"] and verdict[cp]["auc_ok"]  # only one condition failed


@pytest.mark.parametrize("cp", ["A", "B"])
def test_fails_when_log_loss_is_not_better_at_one_checkpoint(cp):
    key = f"{cp.lower()}_ll"
    verdict = adoption.adoption_verdict(tables(**{key: (0.290, 0.295)}))  # worse
    assert verdict["adopt"] is False
    assert verdict[cp]["log_loss_better"] is False
    assert verdict[cp]["ece_better"] and verdict[cp]["auc_ok"]


@pytest.mark.parametrize("cp", ["A", "B"])
def test_fails_when_auc_drops_by_more_than_the_tolerance(cp):
    key = f"{cp.lower()}_auc"
    verdict = adoption.adoption_verdict(tables(**{key: (0.700, 0.690)}))  # 0.010 lower
    assert verdict["adopt"] is False
    assert verdict[cp]["auc_ok"] is False
    assert verdict[cp]["ece_better"] and verdict[cp]["log_loss_better"]


def test_auc_tolerance_boundary_exactly_0_005_below_passes_and_just_beyond_fails():
    assert adoption.AUC_TOLERANCE == 0.005
    exactly = adoption.adoption_verdict(tables(a_auc=(0.700, 0.700 - 0.005)))
    assert exactly["A"]["auc_ok"] is True  # exactly 0.005 below: passes
    beyond = adoption.adoption_verdict(tables(a_auc=(0.700, 0.700 - 0.005 - 1e-6)))
    assert beyond["A"]["auc_ok"] is False  # just beyond: fails
    assert exactly["adopt"] is True and beyond["adopt"] is False


def test_a_higher_auc_for_r2_is_fine():
    assert adoption.adoption_verdict(tables(a_auc=(0.60, 0.65)))["adopt"] is True


def test_the_rule_needs_both_checkpoints_and_all_numbers():
    only_a = {"A": tables()["A"]}
    with pytest.raises(ValueError):
        adoption.adoption_verdict(only_a)
    broken = tables()
    broken["B"]["r2"]["auc"] = None
    with pytest.raises(ValueError):
        adoption.adoption_verdict(broken)


def test_verdict_carries_all_six_numbers_per_checkpoint():
    verdict = adoption.adoption_verdict(tables())
    for cp in ("A", "B"):
        assert set(verdict[cp]["static"]) == {"ece", "log_loss", "auc"}
        assert set(verdict[cp]["r2"]) == {"ece", "log_loss", "auc"}
