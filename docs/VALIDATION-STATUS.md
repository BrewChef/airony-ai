# Validation status

## R1.0 candidate validation on 18 December 2026

The numbers beginning with 04 identify earlier engineering checkpoints.
They distinguish test inputs and are independent of release tags.

| Test | Observed result | Scope |
|---|---|---|
| Clean installation | On Ubuntu Server 26.04.1 LTS in Hyper-V, the operator resumed setup after a network interruption. The installer reused the verified model and preserved the existing provider. | Installation archive 04.16, 12 virtual CPUs and 48 GiB of RAM. |
| Python execution | The Q4 PyTools route computed the square root of 4234 before shutdown and again after a cold start. Both results rounded to 65.06919394. Each request used one successful Python call. | Two requests, one per state, before the Q4 configuration change. |
| Q4 configuration | The plan, backend and gateway agreed on qwen3.8:27b with default thinking and num_ctx set to 65536 as the only alias option. | Revision 04.33. No inference followed the change in that test. |
| Deployment plans | Eight offline self-tests and 650 CPU and NVIDIA plans passed for the expanded installer. | Configuration generation only. GPU use requires a live measurement. |
| Optional LAN planning | Two valid plans and 19 rejection cases passed. Unit syntax and an alternate port and client range were checked. | Revision 04.40, planning only. |
| Optional LAN lifecycle | Five CLI guards, four deployment mismatch checks and ten simulated failure scenarios passed. The simulation retained SSH access rules. | Revision 04.42, no activation on a live host. |
| Package | Eight offline self-tests, isolated local clone, 49 tracked files, checksum verification and Gitleaks controls passed. The candidate scan reported zero findings. | Revision 04.42. The scan covered the package. |

The two 04.16 requests took 140.667 s and 76.802 s excluding login,
respectively. Each started with no loaded model and made two Ollama
calls. One observation per state cannot establish a cause for the timing
difference. The installer came from an archive transferred over SSH.
This exercise did not test a checkout of the R1.0 candidate from GitHub.

### Checks still required for release

1. Install from a fresh GitHub checkout of the exact candidate commit on
   an independent host. Record the commit, package digest and command results.
   Keep model files, local settings and credentials outside the checkout.
2. On a native NVIDIA host, verify driver and container access. Run the
   Q4 PyTools test and record the model digest, active context length and
   VRAM allocation while the model is loaded. Confirm GPU activity during
   inference. Check the numeric result, Python call and cleanup.
3. Shut down fully, start the host and repeat the functional check.
   Record rebuild and independent replication separately from backup restore.
4. Track optional profiles separately. Gamma import tests used simulated
   inputs. A real GGUF import and end-to-end profile test remain open.
5. On a separate new host test optional LAN access with explicit
   `--apply`. Verify allowed and excluded clients before and after a cold
   start. Remove the managed listener, verify local and administrative
   access and confirm the former client can no longer connect directly.
6. Review licenses, distribution terms and the exact release contents
   before any public release.

## Earlier results and limitations

### Environment recovery · 11 December 2026

A separate CPU-only Ubuntu Server 26.04.1 virtual machine recovered
the services, persistent data, access controls and all three reference
model identities. The guest had 7.2 GiB of visible memory. Qwen4 failed
to load when Ollama requested a CPU buffer larger than the available
memory. The recovery result covers the application environment. It
provides no evidence of successful inference on that guest.

### Fresh installation · 12 December 2026

A CPU-only Ubuntu Server 26.04.1 guest with 12 virtual CPUs, 7.2 GiB
visible RAM and 4 GiB swap completed installation and Q4 acquisition.
The provider check required review and explicit preservation of the
existing configuration. The test reused the verified model on retry.

Routing and model identity checks passed. During inference the kernel
terminated the runner after the host exhausted memory. The test stopped
after 20.82 seconds, before it could evaluate numerical correctness,
Python execution or cleanup. The services and stored model survived
a reboot. This result establishes a limit of that configuration. The
later 48 GiB test above does not establish a universal RAM requirement.

### Interpreting results

A successful tool call alone cannot establish that the final answer
is correct. Preserve failures as well as successes. Follow the
[evidence checklist](REPRODUCIBILITY.md) for new tests and use the
[changelog](../CHANGELOG.md) to identify changes to model defaults.
