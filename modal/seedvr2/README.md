# lora-seedvr2

Dedicated Modal T4 worker for Studio's upscale stage. It runs a headless
ComfyUI server with only `ComfyUI-SeedVR2_VideoUpscaler`; Studio talks to the
ComfyUI REST API (`/system_stats`, `/upload/image`, `/prompt`, `/history`,
`/view`). No ComfyUI UI is exposed in Studio.

## Deploy

```bash
modal deploy modal/seedvr2/app.py
modal workspace proxy-tokens create --name lora-seedvr2
```

Save the deploy URL and proxy token in Studio's Upscale inspector. The app
scales to zero after 5 idle minutes; the first request may take 1-3 minutes.

## Resource profile

- T4 16GB, one container, VAE tiling 1024/128
- 3B FP8 DiT + FP16 VAE, models cached in `lora-seedvr2-models`
- Default Studio short-edge cap 1280; 1536 is opt-in and may OOM
