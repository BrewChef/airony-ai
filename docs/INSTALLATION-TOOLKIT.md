# Airony Installation Toolkit

Use the [installation guide](INSTALLATION-GUIDE.md) for the order of
operations. Run the examples from a verified checkout under Bash.

## Choosing a model

Pass the selection names to `install.py runtime --models`. The default
is `q4`. Select only the models the host has room to store and run.

| Selection | Local Ollama tag | PyTools alias | Think |
|---|---|---|---|
| q4 | qwen3.8:27b | qwen3.8-q4-pytools | default |
| q8 | qwen3.8:27b-q8_0 | qwen3.8-q8-pytools | default |
| best-effort | qwen4:35b-a3b-best-effort | qwen4-best-effort-pytools | high |
| q4-best-effort | qwen3.8:27b-best-effort | qwen3.8-q4-best-effort-pytools | medium |
| q8-best-effort | qwen3.8:27b-q8_0-best-effort | qwen3.8-q8-best-effort-pytools | medium |

The shorthand `best-effort` selects Qwen4. The Qwen3.8 variants require
the full selection name. `finish` reads the saved selection. The optional
Gamma profile uses a separate flag and a different tool path.

## Which program handles each step?

| Task | Entry point in `deploy/` |
|---|---|
| Install host packages and Docker | `prepare-host.sh` |
| Run offline checks | `install.py selftest` |
| Check host, generate a plan, prepare images, install and activate | `install.py runtime` |
| Acquire or verify model identities and configure WebUI | `install.py finish` |
| Inspect recipes and verify installed tags independently | `model-acquisition.py catalog` and `check-local` |
| Test one PyTools alias through WebUI | `validate-functional.py validate` |
| Integrate another local model after setup | `register-model.py integrate` |
| Preview, enable, inspect or remove optional Ollama access | `install.py` with `lan-plan`, `lan-enable`, `lan-check` or `lan-disable` |

Keep credentials, model files, generated settings and test logs outside
the source tree. Check the [expected digests](REFERENCE-ENVIRONMENT.md)
before accepting a model. Review the [validation record](VALIDATION-STATUS.md)
before relying on an optional profile.

## Qwen3.8 Best Effort with Airony PyTools

**Preview on a trusted checkout before installation.** Run these checks
from the repository root. The checks below use no live model requests.

```bash
python3 -I -B verify.py
python3 -I -B deploy/install.py --repo "$(pwd -P)" selftest
python3 -I -B deploy/model-acquisition.py catalog --models q4-best-effort q8-best-effort
```

For a fresh test host follow the installation guide. In the runtime step
supply e.g. `--models q4-best-effort` or `--models q8-best-effort`.
Multiple choices follow one --models flag. Confirm resources before selecting
both. Do not run runtime on an existing installation. Create the local
administrator, then use finish with --download and --apply for acquisition.
Without --download the selected tags must already match. The WebUI provider
exposes the selected aliases. Their managed PyTools profiles have empty
parameters and disable built-in tools. Use a separate clone for custom
settings. A direct profile is separate from the alias.

For functional acceptance on the isolated installation, use an exclusive
test window. The following example issues a real inference request. Set
alias to the exact installed name. Repeat separately for each selected route.

```bash
alias=qwen3.8-q4-best-effort-pytools
sudo python3 -I -B deploy/validate-functional.py --repo "$(pwd -P)" validate "$alias" --run --exclusive
```

Check the alias, manifest, numerical answer, Python execution and postflight.
A successful plan or simulated provider cannot establish live tool execution.
A clean installation and restart test for these new routes are pending.

### Standalone model preparation

This alternative prepares only the Ollama tags. Skip it when finish handles
the download. Never pull a PyTools alias from the Ollama registry.

| Standalone choice | Source in Ollama | Local result |
|---|---|---|
| q4-best-effort | qwen3.8:27b | qwen3.8:27b-best-effort |
| q8-best-effort | qwen3.8:27b-q8_0 | qwen3.8:27b-q8_0-best-effort |

Inspect the recorded source and target manifest digests and the nine recipe
parameters from the repository root. This preview and self-test run offline.

```bash
python3 -I -B deploy/model-acquisition.py catalog --models q4-best-effort q8-best-effort
python3 -I -B deploy/model-acquisition.py selftest
```

**Only run the next block on an isolated test installation with enough disk
space and exclusive model management.** Confirm that the intended Ollama
instance is on 127.0.0.1 port 11434. Choose one variant. The first command
can download a large base model and create a derived tag. Run the second
command only after success.

```bash
variant=q4-best-effort
python3 -I -B deploy/model-acquisition.py acquire --models "$variant" --apply &&
python3 -I -B deploy/model-acquisition.py check-local --models "$variant"
```

Use q8-best-effort for Q8. Specify the choice explicitly when checking it.
Without model arguments, check-local retains the three earlier targets and
acquire defaults to direct Q4. An exact target can be reused. A new build
checks the source digest first, including for Qwen4 Best Effort. A mismatch
stops the operation. Newly created tags may remain for inspection. Review
the inventory before retrying. No automatic replacement or rollback occurs.

The recipe specifies eight threads. A client can supply other settings.
A matching manifest does not establish effective inference settings.
Standalone acquisition does not configure a gateway route or WebUI profile.

## Optional Gamma R1.0 profile with system prompt R2

**Use an isolated test host with exclusive access to model management.**
The optional profile `airony-gamma-r10-r2` uses Open WebUI Code Interpreter.
Keep the usual PyTools selection. Leave both Gamma options out to preserve
the normal installation. Other profiles keep their own IDs.

1. Prepare the runtime and create the first local administrator as described
   in the installation guide. Choose one of the two paths below.
2. For a new base, download the [Gamma GGUF](https://huggingface.co/Gamb3/Qwen4-35B-Coder-Reasoning-IQ4_XS/blob/main/Qwen4-35B-A3B-Q4-code-IQ4_XS.gguf)
   separately into a trusted directory outside the repository. Keep the
   original filename. Allow space for both the 29,957,395,712-byte file and
   the Ollama copy, plus the selected PyTools downloads. The upstream link can
   change. The expected file SHA-256 is
   `5999d24662c7a749dd1bea2f5be1befbb5623ade889a5b9dada0ed645db940e1`.
3. Preview the profile offline from the verified package root.

```bash
python3 -I -B deploy/configure-webui.py gamma-preview
```

### New Gamma base from a local file

**This procedure still needs a clean installation test.** Set the absolute
path to the file on the Docker host. Avoid symlinks. Keep the file unchanged
throughout the import. The command includes downloads for selected PyTools
models. Remove `--download` if those are already present.

```bash
gguf="$HOME/Downloads/Qwen4-35B-A3B-Q4-code-IQ4_XS.gguf"
sudo python3 -I -B deploy/install.py --repo "$(pwd -P)" finish --download --gamma --gamma-gguf "$gguf" --apply
```

The installer checks the file and streams it to local Ollama. It verifies the
stored weight before requesting creation using only the original GGUF filename
and digest. It checks the resulting manifest, its weight reference and the
other model names and digests. An exact existing tag skips upload and creation.
The local file is still checked when supplied. Disk checks cover the Gamma
copy only. No atomic lock prevents a second operator from changing a tag.

### Existing Gamma base

For an already imported `Qwen4-35B-A3B-Q4-code-IQ4_XS:latest`, confirm its
manifest digest `176c03030f6e1901040f114de18083786cc9dc9060775a1209d40299d1e5573d`.
Omit the file argument to use catalog checks without rereading the GGUF.

```bash
sudo python3 -I -B deploy/install.py --repo "$(pwd -P)" finish --download --gamma --apply
```

### Check the result

Both paths require the expected Ollama ID and digest in Open WebUI.
If the list is stale after import, refresh the base model list and verify
the exact tag before retrying. If the API omits the digest, stop for review.
Check private access, Base Model, enabled status, temperature 0.4 and Code
Interpreter in a new chat. Run a calculation and inspect the actual tool
output. Repeat after restart. The engineering test used R2 at 0.27. R2 at
0.4 remains a recommendation pending a live test. Adapt it for other uses.

**On failure, inspect the current state.** An upload, new tag, other downloads,
provider settings or newly created profiles may remain. There is no automatic
rollback. Never replace a mismatched tag or edited profile to force a pass.
Leave global model defaults unchanged.

## Q4 PyTools context for fresh deployments

The q4 selection maps qwen3.8-q4-pytools to qwen3.8:27b with think set to
default and a single backend option, num_ctx = 65536. The same mapping applies
to later registration of this exact reference model. The planner writes the
mapping into the plan, backend and gateway. The archived V4 fixtures stay intact.
The direct Ollama route and other profiles retain their own defaults.

On a prepared NVIDIA host select --gpu nvidia --models q4 for the runtime
step. After a PyTools request, inspect /api/ps while the model is loaded.
Record the model digest, context_length and size_vram. An offline plan alone
cannot confirm the effective context or GPU use. A larger context may require
more memory. Keep the installer for an existing deployment with that deployment.
