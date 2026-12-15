# FDE skills map: Ops Brain, by Shivasooryan V

Which files, docs and tests show each skill a Forward Deployed Engineer needs. The seven skills
are the ones listed in the project's planning document. Every path below exists; a test checks
that. A skill is "shown" here when a file demonstrates it, not when it is claimed.

| FDE skill | Docs | Code and configs | Tests and reports |
|---|---|---|---|
| Handling messy, inconsistent data | `docs/legacy_layer.md`, `docs/cleaning_rules.md`, `docs/olist_silver.md` | `src/opsbrain/clean/pipeline.py`, `src/opsbrain/clean/contracts.py`, `src/opsbrain/clean/sellers.py`, `src/opsbrain/olist/silver.py` | `tests/test_clean_parsers.py`, `tests/test_clean_sellers.py`, `tests/test_olist_labels.py`, `reports/legacy_cleaning_score.md`, `reports/legacy_pipeline_summary.md` |
| Modeling a business clearly | `docs/ontology.md`, `docs/business_rules.md`, `docs/return_risk_definition.md` | `src/opsbrain/ontology/objects.py`, `src/opsbrain/ontology/stages.py`, `src/opsbrain/ontology/actions.py`, `src/opsbrain/ontology/links.py` | `tests/test_ontology_objects.py`, `tests/test_ontology_actions.py` |
| Applied ML with discipline | `docs/features.md`, `docs/model.md`, `docs/limits.md`, `docs/ops_policy.md` | `src/opsbrain/model/features.py`, `src/opsbrain/model/calibrate.py`, `src/opsbrain/model/costs.py`, `src/opsbrain/model/fairness.py`, `configs/ops_costs.toml` | `tests/test_model_calibration.py`, `tests/test_model_adoption.py`, `tests/test_ops_policies.py`, `tests/test_costs_config.py`, `tests/test_ci_quality_bar.py`, `reports/olist_model_report_v2.md`, `reports/olist_ops_report.md` |
| Deploying AI with controls | `docs/tools.md`, `docs/assistant.md`, `docs/safety_design.md` | `src/opsbrain/agent/dispatcher.py`, `src/opsbrain/agent/assistant.py`, `src/opsbrain/agent/output_checks.py`, `src/opsbrain/store/permissions.py`, `src/opsbrain/store/approvals.py`, `src/opsbrain/store/audit.py`, `configs/approval_policy.toml`, `scripts/verify_audit.py` | `tests/test_tool_dispatch.py`, `tests/test_users_permissions.py`, `tests/test_approvals.py`, `tests/test_self_approval_unconditional.py`, `tests/test_audit_tamper.py`, `tests/test_assistant_compromised_model.py` |
| Adapting to change | `docs/curveballs/curveball_1_schema_change.md`, `docs/curveballs/curveball_2_return_risk.md`, `docs/return_risk_definition.md` | `src/opsbrain/curveballs/schema_change.py`, `src/opsbrain/curveballs/change_footprint.py`, `src/opsbrain/ontology/return_risk.py`, `scripts/run_curveball_1.py`, `scripts/run_curveball_2.py` | `tests/test_curveball_1_writeup.py`, `tests/test_curveball_2_ontology.py`, `docs/curveballs/curveball_1_results.md`, `docs/curveballs/curveball_2_results.md` |
| Security thinking | `docs/attack_scenarios.md`, `docs/curveballs/curveball_3_attack.md`, `docs/text_to_sql_sandbox.md` | `src/opsbrain/agent/prompts.py`, `src/opsbrain/eval/attack_scoring.py`, `src/opsbrain/eval/attack_runner.py`, `src/opsbrain/experiments/sandbox.py`, `scripts/run_attack_eval.py` | `tests/test_curveball_3_writeup.py`, `tests/test_eval_attack_scoring.py`, `tests/test_eval_attack_rawhit.py`, `reports/attack_eval_attack_first.md` |
| Communication | `docs/discovery.md`, `docs/runbook.md`, `docs/training_guide.md`, `docs/handoff.md`, `docs/month2_roadmap.md`, `docs/demo_script.md`, `docs/architecture.md`, `docs/glossary.md`, `docs/decisions_and_lessons.md`, `README.md` | `src/opsbrain/ui/service.py`, `src/opsbrain/ui/app.py` | `tests/test_handoff_docs.py`, `tests/test_readme_docs.py` |

## Also shown (not one of the seven)

| Skill | Where |
|---|---|
| Measuring honestly, with intervals and stated limits | `docs/golden_set.md`, `docs/tools_vs_text_to_sql.md`, `reports/golden_eval_first_run.md`, `reports/sql_eval_sql_first.md`, `src/opsbrain/eval/scoring.py` |
| A quality gate that runs on every push | `docs/ci.md`, `.github/workflows/ci.yml`, `configs/quality_bar.toml`, `tests/test_ci_setup.py` |

## What is not shown yet

- A recorded demo video: not yet recorded. `docs/demo_script.md` is the script for one.
- A real user or business: not yet recorded (`docs/handoff.md`, section 7).
- The human baseline and the second text-to-SQL run (sql_v2): not yet recorded.
