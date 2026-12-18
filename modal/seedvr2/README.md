# lora-seedvr2

Dedicated Modal L4/A10G worker for Studio's upscale stage. It runs a headless
ComfyUI server with only `ComfyUI-SeedVR2_VideoUpscaler`; Studio talks to the
ComfyUI REST API (`/system_stats`, `/upload/image`, `/prompt`, `/history`,
`/view`). No ComfyUI UI is exposed in Studio.

## Deploy

```bash
modal deploy modal/seedvr2/app.py
modal workspace proxy-tokens create --name lora-seedvr2
```

Save the deploy URL and proxy token in Studio's Upscale inspector. The app
scales to zero after 5 idle minutes. The first request after idle or a fresh
deploy triggers a cold start, typically about 1-3 minutes; initial image builds
and cold model-volume access can take longer. The startup timeout is 900
seconds.

## Resource profile

- Ordered GPU fallback `L4` (Ada, sm_89, 24GB) then `A10G` (Ampere, sm_86,
  24GB), one container, VAE tiling 1024/128.
- Pinned runtime: `torch==2.14.1+cu130` and `torchvision==0.29.1+cu130`
  from the official PyTorch `cu130` wheel index. A build-time constraints file
  blocks the ComfyUI and SeedVR2 node requirements from replacing that stack
  with a different PyTorch or CUDA build; the image build also asserts the
  final versions and CUDA major version.
- 3B FP8 DiT + FP16 VAE, models cached in `lora-seedvr2-models`.
- Default Studio short-edge cap 1280. 1536 is opt-in: 24GB gives more headroom
  than the old low-memory profile, but extreme aspect ratios or custom workflows
  can still OOM; drop to 1024/1280 or use a larger GPU if that happens.
- Billing covers the GPU time used by each request and the 5-minute idle window.
  Modal list pricing is roughly US$0.74/hour for L4 (preferred) and
  US$0.99/hour for A10G, before regional multipliers and CPU/RAM charges.
  Per-image cost depends on the measured runtime after deployment.

At startup the container logs `SeedVR2 runtime:` with the actual PyTorch
version, CUDA version, GPU name, and compute capability.
