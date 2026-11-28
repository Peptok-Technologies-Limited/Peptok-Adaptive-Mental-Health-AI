from types import SimpleNamespace

import pytest

torch = pytest.importorskip("torch")

from pamha_core.configs import ModelConfig
from pamha_core.inference import GenerationController, GenerationOptions, generate
from pamha_core.model import PAMHACore
from pamha_core.tokenizer import ByteTokenizer


def test_local_generation_reads_training_checkpoint_with_restricted_loader(tmp_path):
	config = ModelConfig(
		vocab_size=259, context_length=8, width=16, layers=1, heads=2, dropout=0,
	)
	model = PAMHACore(config)
	torch.save(
		{"format_version": 1, "model": model.state_dict(), "config": config.__dict__},
		tmp_path / "checkpoint.pt",
	)
	ByteTokenizer().save(tmp_path)

	result = generate(
		tmp_path, "hello", max_new_tokens=1, temperature=1.0, device=torch.device("cpu"),
	)

	assert result.startswith("hello")


def test_seeded_generation_is_request_scoped_and_repeatable():
	class FixedLogitsModel(torch.nn.Module):
		def forward(self, tokens):
			logits = torch.zeros(
				(tokens.shape[0], tokens.shape[1], 259),
				device=tokens.device,
			)
			logits[..., 4:8] = torch.tensor(
				[0.1, 0.2, 0.3, 0.4],
				device=tokens.device,
			)
			return logits, None

	loaded = SimpleNamespace(
		model=FixedLogitsModel(),
		tokenizer=ByteTokenizer(),
		device=torch.device("cpu"),
		manifest={
			"model_id": "synthetic",
			"model_version": "test",
			"context_length": 16,
		},
	)
	controller = GenerationController()
	options = GenerationOptions(max_new_tokens=4, seed=23)
	torch.manual_seed(91)
	state_before = torch.random.get_rng_state().clone()

	first = controller._generate_from_loaded(loaded, "test", options)
	second = controller._generate_from_loaded(
		loaded,
		"test",
		GenerationOptions(max_new_tokens=4, seed=23),
	)

	assert first.generated_tokens == second.generated_tokens
	assert first.completion_text == ByteTokenizer().decode(first.generated_tokens)
	assert torch.equal(torch.random.get_rng_state(), state_before)
