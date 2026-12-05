# Repository instructions

Before extending the project, read docs/STATUS.md and the decision index docs/DECISIONS.md
(records in docs/adr/). Read docs/PROJECT_SPEC.md only when a change touches scope, claims or live calls.
Preserve failures. Keep fixture, replay and live results distinct, and record measured evidence
and provenance when updating status or decisions.
Never read workplace credentials. Live calls stay disabled until personal configuration and an
explicit run spending cap exist; never infer permission or budget from API credits (ADR 0089).
A key in the `live-eval` GitHub environment still needs that cap and a recorded personal-account acknowledgement.
Setup and checks: README.md#development-checks. After editing src/, reinstall the wheel with
--reinstall-package chess-analytics-lab.
Assign pull requests you open to jfkbot.
