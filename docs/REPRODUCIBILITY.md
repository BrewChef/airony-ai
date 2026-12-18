# Restore, rebuild and replicate

Record each result independently. A successful backup recovery cannot
establish that a new user can install the software from GitHub.

## Restore

Recover a known environment from its private backup on a separate
machine. Verify archived checksums, runtime images, models, configuration,
persistent data, access controls and service health. The Integration V5
candidate passed the environment recovery exercise on 11 December 2026.
See the [validation record](VALIDATION-STATUS.md) for its scope.

The frozen Baseline V1.0 backup, Integration V4 reference files and
Initial Release R1.0 candidate identify different things. Leave the
original backup and its recovery procedure unchanged.

## Rebuild

Start on clean Ubuntu Server 26.04 amd64. Follow the
[installation guide](INSTALLATION-GUIDE.md) using the approved GitHub
commit. Obtain dependencies and images, build the Executor, generate
the local configuration and acquire the selected models. Create new
credentials. Do not copy a working deployment, model store or database.

Verify the selected PyTools route, Python result and cleanup before
and after a cold start. Record any extra steps needed to complete the
guide. An installed image ID identifies an image. A claim of bit-for-bit
build reproducibility would require a separate comparison.

## Replicate

Repeat the documented procedure on an independently configured host
with a fresh checkout. Use the same approved source and functional
settings. Choose suitable local network values and record hardware
differences. No private repository, backup, production credentials or
chat history should be necessary. Document any undeclared dependency.

## Evidence checklist

Keep a separate record per host and revision. Store evidence outside
the checkout. Remove secrets and private identifiers before sharing.

| Stage | Record |
|---|---|
| Source | UTC date, repository, commit, Git tree, clean status, root manifest digest, verifier and self-test results |
| Host | Ubuntu version, kernel, CPU, RAM, swap, storage, GPU, driver and container access |
| Deployment | Docker and Compose versions, image identities, Executor build result, model selection, GPU mode, ports and binding policy |
| Acquisition | Model tag and full digest, provider decisions, interruptions, retries and any manual steps |
| Functional check | Alias, routing, numeric answer, Python and Ollama call counts, executor status, cleanup and command exit code |
| Loaded Q4 | Context length, VRAM allocation, processor split and observed GPU activity during inference |
| Cold start | Automatic service startup, access controls and repeated functional and hardware measurements |
| Optional LAN | Preview, explicit activation, allowed and excluded clients, persistence across cold start, removal and continued local and administrative access |

Use PASS, FAIL or PENDING for each criterion. Identify skipped optional
features individually. Keep raw errors and distinguish resource failures
from incorrect results. Performance comparisons require separate tests.
A simulated LAN lifecycle leaves the live access test pending.

## Reproducing a published revision

Keep the full Git commit, tree and SHA-256 of the root manifest with
the test record. Use those exact inputs when repeating an installation.
Consult the [changelog](../CHANGELOG.md) before comparing results from
different revisions. Report changes to defaults and observed behavior
separately. Share only the test evidence needed to reproduce the result.
