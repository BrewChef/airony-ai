# Airony architecture

## Scope

The R1.0 installer builds on the Integration V4 runtime and uses Open
WebUI 0.14.0 and Ollama 0.40.21. The installer generates host-specific
configuration from reference files. The [toolkit](INSTALLATION-TOOLKIT.md)
lists the model choices for new installations.

## Component responsibilities

### Open WebUI

User interface, conversation management and file input.

Airony Gateway model aliases use file upload and file
preloading. WebUI built-in tools are disabled for these
profiles. Airony controls its internal Python tool calls.

### Gateway

OpenAI-compatible HTTP API.

- Authenticated requests.
- Explicit client restrictions.
- Model alias routing.
- Request size and concurrency limits.
- External tool definitions are not accepted for the
  Airony Gateway model workflow.

Authentication uses a separately stored API key and
hmac.compare_digest.

### Backend and Integration

- Unix socket communication.
- Operating-system peer credential verification.
- Model inference orchestration.
- Internal tool-call handling.
- Executor coordination.
- Telemetry.

### Executor

Python code is executed in an isolated Docker container.

The container image is pinned to an immutable image ID.

Each execution uses a fresh container. Persistent
cross-call workspace support is not part of V4.

### Ollama

Language model inference. Deterministic calculations
can be delegated to the Python Executor.

## Security boundaries

The Gateway and Backend use separate non-root service
accounts and systemd restrictions.

The Backend verifies the connecting peer UID through
SO_PEERCRED on the Unix socket.

The Python execution container has no network access
and uses configured CPU, memory, process and time limits.

The Backend has access to the Docker daemon.
This is privileged access and must be treated as such.

Container restrictions do not eliminate the security
implications of Docker daemon access.

API keys are stored separately and must never be
committed to the repository.

## Reference implementation

See source/runtime, config/reference-v4 and deploy.

The Integration V1-V3 archives are kept separately. See the
[installation guide](INSTALLATION-GUIDE.md) for deployment steps.


## Request paths

- **PyTools** uses Open WebUI, Gateway, Backend and Ollama. The Backend
  coordinates any Python calls with the Executor. The installer registers
  the selected aliases with WebUI. A model alias does not duplicate weights.
- **Direct Ollama** uses WebUI's internal connection to the Ollama
  container. Gateway restrictions and the Airony Executor apply only to
  the PyTools path. The direct catalog can include intermediate tags.
- **Optional Gamma R2** uses a separate WebUI profile with Code Interpreter.
  Check its tool output independently of the PyTools validator.

## Address selection

The selected Docker network provides the first usable address to the
bridge and Gateway, the second to WebUI and the third to Ollama. The
Gateway accepts the configured WebUI client. Docker publishes WebUI and
Ollama on host loopback by default. Changing the WebUI binding leaves
the Ollama binding unchanged.

The optional systemd socket proxy listens on a selected host LAN address
and forwards to loopback. Its client list and UFW rules restrict sources.
This route exposes the full Ollama API outside WebUI and Gateway access
controls. Review the [LAN procedure](INSTALLATION-GUIDE.md) separately.
