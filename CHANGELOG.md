# Airony changelog

## Unreleased · Initial Release R1.0 candidate

### Installation

- Install on a fresh Ubuntu Server 26.04 amd64 host from a verified Git
  checkout. Select CPU or NVIDIA support and choose an unused Docker subnet.
- Keep WebUI and Ollama on loopback by default. Configure the WebUI
  address independently of optional, source-restricted Ollama LAN access.
- Verify the package offline and run a functional test through Open WebUI
  after installation. Check the actual Python call and the numeric result.

### Model choices

- The original three PyTools selections were `q4`, `q8` and `best-effort`.
  The last selects Qwen4. The addition of `q4-best-effort` and
  `q8-best-effort` brings the installer to five choices. Q4 remains the default.
- New deployments request a context length of 65536 for the Q4 PyTools
  alias. Measure the loaded context and memory use on the target host.
- Gamma R2 is an optional Open WebUI Code Interpreter profile. It uses a
  separate installation option and requires its own validation.

See the [model table](docs/INSTALLATION-TOOLKIT.md) and the
[validation record](docs/VALIDATION-STATUS.md) for tested configurations,
known limits and pending tests. Record the full commit and model digest
with each installation so results remain comparable as defaults change.
