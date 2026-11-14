# Training configuration

The existing `default.json` and `model-debug.json` training profiles remain at
the configuration root for compatibility. New training profiles belong here.

`hardware-qualification-500m.json` defines a 500,000,000-parameter,
single-accelerator candidate profile (BF16, microbatch 1, gradient
accumulation 8, activation checkpointing). It is a configuration for synthetic
hardware/path qualification, not evidence that the hardware is available or
that this model fits. Planning currently assumes a BF16-capable 48–80 GB GPU;
actual memory, throughput, and checkpoint behavior must be measured before
using an approved corpus. No real-corpus foundation-model pretraining has
begun.

On a provisioned CUDA host, the synthetic benchmark can be run with:

```powershell
python benchmark_training.py --config configs/training/hardware-qualification-500m.json --device cuda --batch-size 1 --accumulation 8 --warmup-steps 1 --steps 2 --repeats 1 --activation-checkpointing
```

This benchmark uses synthetic token sequences and does not create a training
checkpoint or establish model quality. Its current path benchmark runs FP32;
it does not measure the profile's BF16 performance. Do not run a corpus
training job until the data and hardware approval gates are satisfied.
