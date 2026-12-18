# Airony Installation Guide

## Status

Airony Initial Release R1.0 candidate, 2026-12-18. See the
[validation record](VALIDATION-STATUS.md) for tests by revision.
Complete practical Rebuild and independent Replicate remain pending.
This is not an accepted public Airony release.

## 1. Initial supported environment

- Ubuntu Server 26.04, amd64.
- Local rootful Linux Docker daemon and systemd.
- Administrative access to the target host.
- Active UFW with default deny incoming before runtime installation.
- Internet access for packages, images and model downloads.
- Sufficient storage and memory for the selected models.

The documented reference hardware is not a universal minimum.
CPU deployment is the default. NVIDIA deployment requires a separately
configured compatible NVIDIA driver and Docker NVIDIA runtime.
GPU execution must be validated on the target hardware.
Native Ollama is a future integration option; the current installer targets Docker.

### Hardware and virtualization recommendations

Airony strongly recommends a minimal, native Linux installation with direct access to the underlying hardware, particularly on systems with limited resources.

For virtualized deployments where GPU acceleration is required, the minimum recommended configuration is GPU passthrough or equivalent hardware-accelerated GPU access, with compatible drivers installed inside the guest operating system.

GPU acceleration should be verified during actual model inference.

CPU-only virtualization is suitable for installation testing, recovery exercises and reproducibility validation. Airony does not recommend it for performance-sensitive inference.

## 2. Obtain and verify the software

Use Bash, Git, CA certificates and Python 3.11 or newer. On a minimal
Ubuntu host install missing prerequisites from the configured Ubuntu
repositories with `sudo apt-get update` followed by
`sudo apt-get install git ca-certificates python3`. Use a regular account
with read access to the approved repository. Authenticate separately.
Keep credentials out of URLs, command history and logs.

Obtain the GitHub repository name, full commit ID and SHA-256 of the
root `SHA256SUMS` file from the approved release record. Use the actual
values for this installation. If the record or the commit is unavailable,
stop. Never substitute the current branch tip. Start in a trusted directory
with no existing `airony-install` entry. Run this block as a regular user.

```bash
(
    set -eu
    read -r -p 'Approved GitHub owner/repository: ' project
    read -r -p 'Approved commit (40 lowercase hex digits): ' revision
    read -r -p 'Approved SHA-256 of SHA256SUMS: ' manifest
    [[ "$project" =~ ^[A-Za-z0-9-]+/[A-Za-z0-9_.-]+$ ]]
    [[ "$revision" =~ ^[0-9a-f]{40}$ && "$manifest" =~ ^[0-9a-f]{64}$ ]]
    [[ ! -e airony-install && ! -L airony-install ]]
    git clone --no-checkout "https://github.com/$project.git" airony-install
    cd airony-install
    git checkout --detach "$revision"
    head=$(git rev-parse --verify HEAD)
    [[ "$head" == "$revision" ]]
    status=$(git status --porcelain --untracked-files=all)
    [[ -z "$status" ]]
    printf '%s  SHA256SUMS\n' "$manifest" | sha256sum --strict --check
    sha256sum --strict --quiet --check SHA256SUMS
    python3 -I -B verify.py
    python3 -I -B deploy/install.py --repo "$(pwd -P)" selftest
    git rev-parse HEAD 'HEAD^{tree}'
    echo 'PASS verified checkout'
)
```

**Stop unless the last line is `PASS verified checkout`.** Save both Git
IDs and the root manifest digest. The check establishes consistency with
the approved inputs. Review the code before granting administrative access.
The block runs in a subshell. After success enter the checkout once.

```bash
cd airony-install
```

Run remaining host commands from that directory. Keep it unchanged.
Store logs and downloads elsewhere. Stop at any failed step.

## 3. Prepare the host

```bash
repo="$(pwd -P)"
sudo bash "$repo/deploy/prepare-host.sh"
```

This installs reference host dependencies and explicitly versioned Docker
packages. Do not silently substitute versions if an exact dependency is
unavailable. The script does not configure NVIDIA drivers or enable UFW.

## 4. Establish the firewall policy

```bash
sudo ufw status verbose
```

UFW must be active with default deny incoming before runtime installation.
Preserve necessary administrative access rules before enabling the firewall.
Perform any required firewall configuration from a trusted local console
or with verified recovery access. Do not blindly enable UFW over SSH.
Airony adds restricted Gateway rules during activation; unrelated rules
are retained. Docker-published ports may bypass UFW. Explicit WebUI and
Ollama bind addresses are separate security controls.

## 5. Install and activate the runtime

Choose an unused RFC1918 IPv4 subnet with a prefix length between /16 and /29.
The example below is not mandatory. Preflight checks existing networks,
routes, ports, service accounts and deployment paths.

```bash
repo="$(pwd -P)"
sudo python3 -I -B "$repo/deploy/install.py" \
    --repo "$repo" runtime \
    --subnet 172.30.42.0/24 --apply
```

The default is Qwen3.8 Q4 on CPU. For the native NVIDIA test add
`--gpu nvidia --models q4` to the same runtime command before running
it. Check the host driver with `nvidia-smi` first. For other selections
choose one or more of `q4`, `q8`, `best-effort`, `q4-best-effort` and
`q8-best-effort` after a single `--models`. See the
[model table](INSTALLATION-TOOLKIT.md) for the mapping.
The port defaults are `--webui-port 3000`, `--ollama-port 11434` and
`--gateway-port 8090`. Substitute your chosen ports throughout this guide.

WebUI binds to 127.0.0.1 by default. Binding to another assigned host address
requires both `--webui-bind ADDRESS` and `--allow-nonloopback-webui`.
Review network exposure before approval. The reference deployment does not
provide HTTPS. Use a trusted connection for administration.

Runtime installation prepares images, creates service accounts, generates a
new local API key, assembles configuration and starts services. It does not
download language models. Airony is installed under /opt/airony and /etc/airony.
The plan is retained at /opt/airony/deployment/plan.json.
The runtime installer is fresh-install only; do not overwrite an existing deployment.

## 6. Create a local WebUI administrator

Open WebUI at the reported address (default http://127.0.0.1:3000).
For a remote server with loopback binding and permitted SSH forwarding,
run on the client computer:

```bash
ssh -N -L 3000:127.0.0.1:3000 USER@SERVER
```

Replace USER and SERVER with the actual administrative account and target.
Create your own local administrator. Airony distributes no shared account
or default administrator password.

## 7. Acquire models and configure WebUI

From the software repository root, run interactively:

```bash
repo="$(pwd -P)"
sudo python3 -I -B "$repo/deploy/install.py" \
    --repo "$repo" finish --download --apply
```

The initial selection determines which models are acquired. Without
`--download` only existing exact model identities are accepted. Best
Effort tags are built locally from verified sources. Intermediate models
can remain. Weights come from outside GitHub. A changed manifest stops
acceptance. For Gamma, choose the [appropriate finish command](INSTALLATION-TOOLKIT.md)
before running this step.

Administrator credentials are entered interactively. Use `--session-token`
when an independently obtained administrator session token is required.
The provider API replaces the entire OpenAI-compatible provider configuration.
Review existing providers before authorizing an update with
`--preserve-existing-providers`. Detected masking, conflicts and unsafe global
provider enablement are rejected. Unknown masking schemes cannot be ruled out.
Existing model profiles are never automatically overwritten.
Direct Q4/Q8 reference profiles can be reconstructed. The exact direct Qwen4
system prompt is not included; exact profile equivalence is not claimed.
Direct Ollama catalog access remains available.

### If finish stops

Check the failed stage and the local model inventory. After an interrupted
download, restore connectivity and review any partial results before
retrying `finish --download --apply`. A matching target can be reused.
Do not repeat `runtime` to resume a download.

If the only remaining issue is the existing-provider check, review all
existing providers first. Once the selected tags have been verified and
preservation is approved, the following example completes a standard
installation without downloading again. Retain any applicable Gamma or
session options. Stop on a conflict or an unexpected change.

```bash
repo="$(pwd -P)"
sudo python3 -I -B "$repo/deploy/install.py" --repo "$repo" finish --preserve-existing-providers --apply
```

## 8. Functional acceptance

Ensure no other active Airony requests or users initiating requests during
the exclusive validation window. For the default model:

```bash
repo="$(pwd -P)"
sudo python3 -I -B "$repo/deploy/validate-functional.py" \
    --repo "$repo" validate qwen3.8-q4-pytools --run --exclusive
```

Substitute the actual alias for another selected model. The validator checks
local routing, model identity, numerical correctness, Python execution,
executor exit status and cleanup telemetry. Journal correlation is not a
shared end-to-end request ID. Executor stdout is not present in telemetry;
direct comparison with final model output is outside this validator's scope.
Functional validation is separate from benchmarking. No hardware-independent
speed threshold is imposed. Record results for each tested model/environment.
A successful installation does not establish compatibility with every model.

### Measure the default Q4 route

The validator requests the square root of 4234 through WebUI. Expect
approximately 65.06919393999 and a successful Python call. Save the full
validator result. For NVIDIA, check GPU visibility in the container before
the test and monitor the host during inference from a second terminal.

```bash
sudo docker exec airony-ollama-1 nvidia-smi
nvidia-smi -l 1
```

Stop the monitor with Ctrl+C after recording activity. While the model is
loaded, collect the following on the host. Use the installed loopback port.

```bash
sudo docker exec airony-ollama-1 ollama ps
curl --noproxy '*' --fail --silent --show-error --max-time 10 http://127.0.0.1:11434/api/ps
```

Match `qwen3.8:27b` and its [full digest](REFERENCE-ENVIRONMENT.md).
Compare `context_length` with 65536. Record `size_vram` in bytes and the
processor split. Memory allocation alone cannot confirm GPU computation.
If a diagnostic is unavailable or the model has unloaded, record the gap.
Do not infer a measurement from the generated plan.

Shut the test machine down fully and start it again. Without manually
starting application services, repeat the functional check and measurements.
Keep the two results separate. Use the [evidence checklist](REPRODUCIBILITY.md).

## 9. Optional direct Ollama access on an IPv4 LAN

Skip this section to keep the default loopback listener. The installer
never enables direct LAN access during `runtime` or `finish`. WebUI bind
options affect WebUI only. The LAN proxy bypasses WebUI authentication
and forwards the full local Ollama API without TLS. Only allow trusted
clients on a trusted network. Source IP filters do not authenticate people.

**Candidate feature.** Test on a separate host with console access. Keep
the installer checkout used for that host. Do not run these steps on an
existing manually configured proxy. Complete local installation first.

### Preview as a regular user

```bash
repo="$(pwd -P)"
python3 -I -B "$repo/deploy/install.py" --repo "$repo" lan-plan --list-addresses
```

Choose an assigned server IPv4 address and the client source address
as seen by the server. Replace both example addresses. Use the Docker
subnet and local Ollama port selected during runtime installation.
The Docker subnet must not overlap the LAN. For an ambiguous server
address, add `--interface NAME`. No interface is selected by route order.

```bash
repo="$(pwd -P)"
lan=(--subnet 172.30.42.0/24 --listen 192.0.2.10 --allow 192.0.2.20)
python3 -I -B "$repo/deploy/install.py" --repo "$repo" lan-plan "${lan[@]}"
```

One client becomes a /32 rule. Repeat `--allow` for additional clients.
A CIDR such as `198.51.100.0/28` authorizes the entire range. Use
`--ollama-port` for a nondefault loopback port and `--lan-port` for a
different LAN port. The default is 11434. Use stable address assignments.

### Activate only after reviewing the plan

Run the following in the same Bash session with the reviewed values.
An active UFW policy with default deny incoming is required. The installer
checks the installed Airony runtime, Docker port binding, local API version,
existing listeners, unit files and firewall rules before enabling the socket.
It keeps the Docker host mapping on loopback. It inserts a denial for the
selected interface, address and TCP port before placing the client allow
rules above it. The systemd socket also lists the allowed sources.

```bash
sudo python3 -I -B "$repo/deploy/install.py" --repo "$repo" lan-enable "${lan[@]}" --apply
```

### Verify on the host and two clients

```bash
repo="$(pwd -P)"
sudo python3 -I -B "$repo/deploy/install.py" --repo "$repo" lan-check
```

Check the version from an allowed client and repeat from an excluded
client using the actual server address and LAN port.

```bash
curl --noproxy '*' --connect-timeout 5 --max-time 10 --fail http://192.0.2.10:11434/api/version
```

The allowed client should receive Ollama 0.40.21. The excluded client must
not connect. Verify its route to the server independently before interpreting
a timeout. Repeat the host and client checks after a cold start. A successful
host check alone does not establish client access or filtering.

### Remove the managed proxy

Stop client work first. Removal terminates proxy sessions. The command
requires the installer receipt, matching units and matching firewall rules.

```bash
repo="$(pwd -P)"
sudo python3 -I -B "$repo/deploy/install.py" --repo "$repo" lan-disable --apply
```

Confirm that direct LAN access has ended, the local API still works and
administrative access is intact. To change a managed policy, remove the
old policy and preview the replacement. Never delete a receipt to bypass
a conflict. On a failed operation inspect UFW, both airony-ollama-office
units and the root-only evidence under `/var/lib/airony-ollama-lan/`.
Activation attempts targeted cleanup on failure. A power interruption or
concurrent administration can leave changes requiring manual review.

## 10. Add another locally installed model

```bash
repo="$(pwd -P)"
sudo python3 -I -B "$repo/deploy/register-model.py" \
    --repo "$repo" integrate MODEL_NAME --apply
```

Replace MODEL_NAME with the exact installed Ollama model name. The module
checks model identity and declared tool support, creates a conflict-free alias
and updates Gateway and Backend registries. The initial deployment plan is
preserved; later registrations use a separate local overlay. No duplicated
weights or automatic tuning. A new model requires practical functional
validation before being classified as functionally validated.

## 11. Failure handling

Stop at the first failed operation and inspect the stage and target state.
No global rollback or automatic destructive cleanup is implemented. Do not
blindly rerun fresh-install operations against a partially installed system.
Model registration supports ordinary configuration rollback and retry of
WebUI registration. Atomic replacement of individual files does not provide
a multi-file transaction or guarantee recovery from power loss.
Never delete existing data simply to bypass a preflight conflict.

## 12. Record the result

Record the exact checkout, options, tests, failures and any manual steps.
Use the [current validation record](VALIDATION-STATUS.md) to distinguish
previous evidence from tests still needed for this revision.

*Pro scientia et humanitate!*
