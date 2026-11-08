import random

import pytest

torch = pytest.importorskip("torch")

from pamha_core.configs import ModelConfig
from pamha_core.model import PAMHACore
from pamha_core.training.checkpoint import load_checkpoint, save_checkpoint


def test_checkpoint_restores_state_and_rejects_identity_mismatch(tmp_path):
	config = ModelConfig(vocab_size=32, context_length=4, width=8, layers=1, heads=2)
	model = PAMHACore(config)
	optimizer = torch.optim.AdamW(model.parameters(), lr=1e-3)
	scaler = torch.cuda.amp.GradScaler(enabled=False)
	inputs = torch.randint(0, config.vocab_size, (1, config.context_length))
	_, loss = model(inputs, inputs)
	loss.backward()
	optimizer.step()
	path = tmp_path / "checkpoint.pt"
	save_checkpoint(path, model, optimizer, scaler, 5, "identity-a", {"sources": []}, 42)
	expected_python_random = random.random()
	expected_torch_random = torch.rand(3)
	with pytest.raises(ValueError, match="identity"):
		load_checkpoint(path, "identity-b", model, optimizer, scaler, torch.device("cpu"))
	assert load_checkpoint(path, "identity-a", model, optimizer, scaler, torch.device("cpu")) == 5
	assert random.random() == expected_python_random
	assert torch.equal(torch.rand(3), expected_torch_random)
	assert optimizer.state