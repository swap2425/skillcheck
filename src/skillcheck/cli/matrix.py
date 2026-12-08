"""Pure expansion of suites x targets x conditions x repeats into RunConfigs."""

from __future__ import annotations

from skillcheck.models import (
    ArtifactSpec,
    Condition,
    OutcomeSuite,
    RunConfig,
    TargetSpec,
    TriggerSuite,
)


def build_run_configs(
    triggers: list[TriggerSuite],
    outcomes: list[OutcomeSuite],
    target_specs: list[TargetSpec],
    conditions: list[Condition],
    *,
    mode: str = "all",
    max_cases: int = 0,
    repeats: int = 1,
) -> list[RunConfig]:
    configs: list[RunConfig] = []
    if mode in ("all", "trigger"):
        for ts in triggers:
            qs = ts.queries[:max_cases] if max_cases > 0 else ts.queries
            for target in target_specs:
                for q in qs:
                    for rep in range(repeats):
                        configs.append(
                            RunConfig(
                                target=target,
                                artifact=ts.artifact,
                                condition="skill_on",
                                mode="trigger",
                                case_id=q.id,
                                prompt=q.prompt,
                                repeat=rep,
                                timeout_s=60,
                                expect_trigger=q.expect_trigger,
                            )
                        )

    if mode in ("all", "outcome"):
        for os_suite in outcomes:
            cs = os_suite.cases[:max_cases] if max_cases > 0 else os_suite.cases
            for target in target_specs:
                for c in cs:
                    for cond in conditions:
                        if cond == "rule_on" and os_suite.rule_variant is None:
                            continue
                        art: ArtifactSpec = (
                            os_suite.rule_variant
                            if (cond == "rule_on" and os_suite.rule_variant is not None)
                            else os_suite.artifact
                        )
                        for rep in range(repeats):
                            configs.append(
                                RunConfig(
                                    target=target,
                                    artifact=art,
                                    condition=cond,
                                    mode="outcome",
                                    case_id=c.id,
                                    prompt=c.prompt,
                                    fixture_dir=c.fixture,
                                    repeat=rep,
                                    timeout_s=300,
                                    checker=os_suite.checker,
                                )
                            )
    return configs
