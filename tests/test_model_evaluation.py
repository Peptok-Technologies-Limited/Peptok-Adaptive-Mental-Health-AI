import pytest

torch = pytest.importorskip("torch")

from pamha_core.configs import ModelConfig
from pamha_core.evaluation import evaluate
from pamha_core.model import PAMHACore


def test_model_forward_and_evaluation_uses_model_context_and_batch_size():
	config = ModelConfig(vocab_size=259, context_length=8, width=16, layers=1, heads=2, dropout=0)
	model = PAMHACore(config)
	tokens = torch.randint(0, config.vocab_size, (64,))
	inputs = torch.randint(0, config.vocab_size, (2, config.context_length))
	logits, loss = model(inputs, inputs)
	assert logits.shape == (2, config.context_length, config.vocab_size)
	assert loss is not None and torch.isfinite(loss)
	model.train()
	result = evaluate(model, tokens, batch_size=3, device=torch.device("cpu"), batches=2)
	assert result > 0
	assert model.training


def test_model_rejects_context_overflow():
	config = ModelConfig(vocab_size=259, context_length=4, width=8, layers=1, heads=2)
	with pytest.raises(ValueError, match="context_length"):
		PAMHACore(config)(torch.ones((1, 5), dtype=torch.long))