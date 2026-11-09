import pytest

torch = pytest.importorskip("torch")

from pamha_core.configs import ModelConfig
from pamha_core.inference import generate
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
