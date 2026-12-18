# Reference environment and installation defaults

## Reference host

- Ubuntu Server 26.04.1
- AMD processor with 8 cores and 16 threads
- 64 GB DDR4 RAM
- NVIDIA GPU with 8 GB VRAM

These are reference hardware specifications,
not minimum requirements.

## Runtime software

- Ollama 0.40.21
- Open WebUI 0.14.0
- Airony Integration V5 Candidate
- Airony Python image 1.0.0

Ollama and Open WebUI are digest-pinned in Compose.

The Executor uses an immutable local image ID.

The Python base image is also digest-pinned.

Exact image identities are retained in the reference
configuration and deployment files.

Remote image availability has not been revalidated
during repository construction.

## Model aliases in the V4 reference files

| Alias | Model | Think |
|---|---|---|
| qwen4-best-effort-pytools | qwen4:35b-a3b-best-effort | high |
| qwen3.8-q4-pytools | qwen3.8:27b | default |
| qwen3.8-q8-pytools | qwen3.8:27b-q8_0 | default |

The three reference aliases have empty option dictionaries. For a
fresh deployment the planner sets `num_ctx=65536` on
`qwen3.8-q4-pytools` only. It writes the same entry to the plan,
Gateway and Backend. This does not change the direct Ollama profile.
Measure the loaded context during the functional test. The
[toolkit](INSTALLATION-TOOLKIT.md) lists all five installation choices.

## Executor reference limits

- CPU: 2
- Memory: 2g
- Memory plus swap: 2g
- Network: none
- PID limit: 64
- Execution timeout: 30 seconds
- Maximum code size: 65536 bytes
- Maximum output size: 65536 bytes
- Tmpfs: 128m
- Container user: 10001:10001

## Integration reference settings

- API timeout: 7200 seconds
- Executor timeout: 45 seconds
- Maximum tool calls: 8
- Keep alive: 30m
- Seed: 42
- num_predict: 12288

These are recorded reference configuration values,
not a claim that every model generates this many tokens.

## Installation-specific configuration

Service UIDs, network addresses, ports, socket paths,
executable locations and image availability must be
resolved or verified during installation.

The historical configuration must remain unchanged.

Consult the actual reference files for exact values.


## Integration V5 candidate model identities

The three original model manifests retained these digests during consolidation.

| Ollama model | Manifest SHA256 |
|---|---|
| qwen3.8:27b | aaee06c39dcf2437cde036998d960e1fc1494b8191be7cc9657d01e509097813 |
| qwen3.8:27b-q8_0 | 8f5fb6b71ea00052cbe8545738c55ce61112c4e571cb60ca4dad00b131766039 |
| qwen4:35b-a3b-best-effort | 9f30528c1a656ce972b3c77fbfeb215c6170464c445cc746aa0aec717f0aeba4 |

Consolidated Ollama storage: approximately 78.02 GiB.

## Additional R1.0 model identities

The two optional Qwen3.8 Best Effort recipes have separate target digests.

| Ollama model | Manifest SHA256 |
|---|---|
| qwen3.8:27b-best-effort | f6e80318be8bb7f96ea5ec1ac3fb684b47db1dfe41cf96f25c1330569addeb0f |
| qwen3.8:27b-q8_0-best-effort | 346ab5b34652955bd0470445698544d47b45cc1ab3ccf7734dadcb1ef13df885 |

Verify every selected target after acquisition. A digest match identifies
the manifest. Functional tests establish whether the route works.

## Independent recovery platform

The V5 environment was restored on 2026-12-11 using
Ubuntu Server 26.04.1, Hyper-V,
12 virtual CPUs, 8 GiB assigned RAM and no guest GPU.

Observed guest memory:
- Total visible: 7.2 GiB.
- Used before model inference: 1.5 GiB.
- Available: 5.8 GiB.

All application services reached their expected
operational state without loading language models.

These observations do not establish a universal
minimum RAM requirement.

Model size, quantization, context length, runtime
configuration and available GPU resources determine
the additional inference requirements.

The three retained models are validated reference
configurations from the original environment, not
mandatory installation defaults.
