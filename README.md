# Airony

### Making local AI practical, affordable and reproducible

*Pro scientia et humanitate!*

## Airony Initial Release R1.0 candidate

Airony runs language models locally on existing hardware. Open WebUI
provides the chat interface. Ollama runs the selected model. A PyTools
profile lets the model delegate calculations to Python in a fresh,
network-isolated container. A direct Ollama chat uses a different route.

**Start with the [installation guide](docs/INSTALLATION-GUIDE.md).**
Use a clean Ubuntu Server 26.04 amd64 host and an independently approved
Git commit. The installer defaults to CPU, Qwen3.8 Q4 and loopback
bindings. You can choose the Docker network, host ports, WebUI address,
NVIDIA support and [model profiles](docs/INSTALLATION-TOOLKIT.md).
Direct Ollama access from the LAN requires a separate, explicit action.

This repository contains installation scripts, runtime sources and
reference configuration. The installer obtains images and model weights
separately. Create your own administrator account on the new host.
No production backup or private knowledge repository is required.

**Validation is in progress.** A previous package passed a clean CPU
installation and two Python tests across a cold start. The current
candidate still needs a fresh installation from GitHub, live Q4 and
GPU measurements, and a separate LAN access test. See the
[validation record](docs/VALIDATION-STATUS.md) for the scope of each result.

## Verify the package before installation

Start with a trusted release or commit. Use Python 3.11 or later on Linux.
If the release provides a trusted SHA-256 digest through a separate
channel, run `sha256sum SHA256SUMS` and compare the result with that
digest before running project code. **Stop on a mismatch.**

From the root of a fresh checkout, run this command as your regular user.

```bash
python3 -I -B verify.py
```

**Stop if verification fails.** Check for a missing or modified file, a
changed executable flag or an unexpected file. Keep local settings, logs
and downloads outside the checkout. The verifier skips the top-level
`.git` directory and rejects symbolic links, hard-linked files and special
files. It reads the root `SHA256SUMS` list and checks the lists in
`config/reference-v4`, `deploy` and `docs`.

A pass confirms consistency with the included checksums. To check all
listed files with the system utility before running project code, use
`sha256sum --strict --check --quiet SHA256SUMS` after authenticating the
list. The Python check also detects extra files and changed executable
flags.

## Further reading

- [Changes and model selections](CHANGELOG.md)
- [Architecture and trust boundaries](docs/ARCHITECTURE.md)
- [Reference hardware and model digests](docs/REFERENCE-ENVIRONMENT.md)
- [Restore, rebuild and replicate](docs/REPRODUCIBILITY.md)
- [Testing a model profile in Open WebUI, in Norwegian](docs/AIRONY-Miniguide.md)

## License

Airony's original source code is licensed under the
[Apache License, Version 2.0](LICENSE) (`Apache-2.0`).

The installer retrieves external software and models separately.
Their respective licenses and terms apply. Check the terms for your
chosen model, container images and dependencies before redistribution.

## Design principles

- Maximize the utility of existing hardware.
- Delegate deterministic tasks to deterministic tools.
- Reserve language model inference for tasks requiring it.
- Minimize unnecessary computation.
- Preserve local autonomy and security.
- Measure, validate, reproduce and share.
