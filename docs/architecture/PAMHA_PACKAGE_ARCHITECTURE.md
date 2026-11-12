# PAMHA Package Architecture

The source tree now has physical package boundaries for the six-layer model
development architecture. Existing `pamha_core.*` import paths and root
configuration paths are retained where they were already public; several
paths now resolve to packages rather than single-module files.

## Repository structure

```text
src/pamha_core/
├── model/
│   ├── architecture/       # ModelConfig and architecture-level contracts
│   ├── attention/          # Attention component exports
│   ├── embeddings/         # Token/position embedding factories
│   └── transformer/        # Decoder Transformer implementation
├── tokenizer/
├── data/
│   ├── acquisition/        # Source acquisition
│   ├── governance/         # Privacy and approval controls
│   ├── registry/           # Dataset registry
│   └── preparation/        # Dataset preparation and verification
├── training/
│   ├── pretraining/        # Current general-language trainer
│   ├── domain_adaptation/  # DAPT extension point; not implemented
│   ├── fine_tuning/        # SFT extension point; not implemented
│   └── checkpoint/         # Checkpoint and recovery implementation
├── evaluation/
│   ├── language/           # Current language-model evaluation
│   ├── mental_health/      # Evaluation extension point
│   ├── safety/             # Evaluation extension point
│   └── benchmarking/       # Evaluation benchmark extension point
├── alignment/              # Post-training alignment extension point
├── inference/
└── safety/                 # Model safety extension point

configs/{model,tokenizer,datasets,training,evaluation,safety}/
data/
checkpoints/
experiments/
docs/architecture/
tests/
```

The package boundaries are not claims that all six layers are complete.
Domain-adaptive training, fine-tuning, alignment, dedicated mental-health and
safety evaluation suites, and model safety behavior remain unimplemented.
The directories provide clear ownership for future work without suggesting
that these capabilities already exist.

## Layer ownership and current evidence

| Layer / concern | Current owner | Status |
| --- | --- | --- |
| Foundation architecture, configuration, attention, embeddings, initialization | `pamha_core.model`, `pamha_core.configs` | Decoder-only baseline implemented; no trained PAMHA weights are established. |
| Tokenizer and general-language objective | `pamha_core.tokenizer`, `pamha_core.training.pretraining` | Tokenizer tooling and generic causal training exist. |
| Mental-health specialization | `pamha_core.training.domain_adaptation`, `pamha_core.data` | DAPT package is an extension point; no distinct DAPT lifecycle or approved corpus exists. |
| Post-training and alignment | `pamha_core.training.fine_tuning`, `pamha_core.alignment` | Extension points only; no SFT or preference optimization pipeline exists. |
| Safety and evaluation | `pamha_core.safety`, `pamha_core.evaluation` | Language evaluation exists; dedicated mental-health and safety suites are not established. |
| Data and knowledge infrastructure | `pamha_core.data`, `pamha_core.knowledge` | Registry, governance, preparation, and experimental retrieval components exist. |
| Research, compute, inference, and integration | `pamha_core.training`, `pamha_core.inference`, platform packages | Single-machine training and checkpoint recovery exist; distributed training is deferred. |

The six layers are defined in the
[system architecture](PAMHA_SYSTEM_ARCHITECTURE.md). Training-data use remains
subject to the documented governance and approval gates.

## Compatibility

The package root remains `src` in [`pyproject.toml`](../../pyproject.toml).
Import paths such as `pamha_core.model.transformer`,
`pamha_core.data.registry`, `pamha_core.data.preparation`,
`pamha_core.training.trainer`, and `pamha_core.training.checkpoint` continue
to work. The training module path aliases the pretraining implementation so
existing monkeypatching and callers operate on the same module globals.

Root configuration files remain available because scripts, tests, and source
acquisition defaults depend on those paths. The categorized `configs/`
directories establish ownership for new configurations; migrating existing
files requires a later compatibility-aware config-loading change.

The root `data/`, `checkpoints/`, `tests/`, and new `experiments/` directories
remain separate from Python package code. Do not place private source data,
credentials, or checkpoints in version control.
