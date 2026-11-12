import json

import pytest

torch = pytest.importorskip("torch")

from pamha_core.configs import ModelConfig
from pamha_core.model import (
	PAMHACore,
	initialization_report,
	initialize_model,
	save_initialized_model,
)


@pytest.mark.parametrize(
	("normalization", "positional_encoding", "activation"),
	[
		("layernorm", "learned", "gelu"),
		("rmsnorm", "rotary", "silu"),
		("rmsnorm", "learned", "relu"),
	],
)
def test_configurable_decoder_forward_causal_mask_and_gradients(
	normalization, positional_encoding, activation,
):
	config = ModelConfig(
		vocab_size=31,
		context_length=8,
		width=16,
		layers=2,
		heads=4,
		dropout=0,
		feed_forward_dim=32,
		activation=activation,
		normalization=normalization,
		positional_encoding=positional_encoding,
	)
	model = initialize_model(config, seed=17, device="cpu").eval()
	tokens = torch.tensor([[2, 4, 6, 8]])
	logits, loss = model(tokens, tokens)
	assert logits.shape == (1, 4, config.vocab_size)
	assert loss is not None and torch.isfinite(loss)
	loss.backward()
	assert all(parameter.grad is not None for parameter in model.parameters())

	changed_future = tokens.clone()
	changed_future[0, 3] = 9
	changed_logits, _ = model(changed_future)
	assert torch.allclose(logits[:, :3], changed_logits[:, :3], atol=1e-6, rtol=1e-6)
	assert model.lm_head.weight is model.token_embedding.weight


def test_seeded_random_initialization_is_reproducible_and_verified():
	config = ModelConfig(vocab_size=19, context_length=4, width=8, layers=1, heads=2)
	first = initialize_model(config, seed=99)
	second = initialize_model(config, seed=99)
	assert first.token_embedding.weight is first.lm_head.weight
	assert all(
		torch.equal(first.state_dict()[key], second.state_dict()[key])
		for key in first.state_dict()
	)
	report = initialization_report(first, seed=99)
	assert report["pretrained_weights_used"] is False
	assert report["weights_finite"] is True
	assert report["weight_tensors_have_random_variation"] is True
	assert report["input_output_embeddings_tied"] is True
	assert report["parameter_count"] == sum(parameter.numel() for parameter in first.parameters())


def test_initialization_artifact_saves_loadable_model_and_report(tmp_path):
	config = ModelConfig(vocab_size=23, context_length=6, width=12, layers=1, heads=3)
	output = tmp_path / "initial-model"
	report = save_initialized_model(output, config, seed=5)
	model = PAMHACore(config)
	model.load_state_dict(torch.load(output / "model.pt", map_location="cpu", weights_only=True))
	assert model(torch.tensor([[1, 2]]))[0].shape == (1, 2, config.vocab_size)
	assert json.loads((output / "model_config.json").read_text()) == config.__dict__
	assert json.loads((output / "initialization_report.json").read_text()) == report


def test_model_config_rejects_invalid_architecture_options():
	with pytest.raises(ValueError, match="feed_forward_dim"):
		ModelConfig(width=8, heads=2, feed_forward_dim=0)
	with pytest.raises(ValueError, match="activation"):
		ModelConfig(activation="unknown")
	with pytest.raises(ValueError, match="normalization"):
		ModelConfig(normalization="unknown")
	with pytest.raises(ValueError, match="even attention head dimension"):
		ModelConfig(width=6, heads=2, positional_encoding="rotary")


def test_model_rejects_sequence_beyond_configured_context():
	model = PAMHACore(ModelConfig(vocab_size=13, context_length=3, width=8, layers=1, heads=2))
	with pytest.raises(ValueError, match="context_length"):
		model(torch.ones((1, 4), dtype=torch.long))


def test_activation_checkpointing_preserves_outputs_and_gradients():
	config = ModelConfig(
		vocab_size=19, context_length=4, width=8, layers=2, heads=2, dropout=0,
	)
	regular = PAMHACore(config).train()
	checkpointed = PAMHACore(config).train()
	checkpointed.load_state_dict(regular.state_dict())
	checkpointed.activation_checkpointing = True
	tokens = torch.tensor([[1, 2, 3, 4]])
	regular_logits, regular_loss = regular(tokens, tokens)
	checkpointed_logits, checkpointed_loss = checkpointed(tokens, tokens)
	regular_loss.backward()
	checkpointed_loss.backward()

	assert torch.allclose(regular_logits, checkpointed_logits)
	assert torch.allclose(regular_loss, checkpointed_loss)
	for regular_parameter, checkpointed_parameter in zip(
		regular.parameters(), checkpointed.parameters(), strict=True,
	):
		assert torch.allclose(regular_parameter.grad, checkpointed_parameter.grad)
