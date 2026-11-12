"""Backward-compatible module alias for the pretraining implementation."""

import sys

from .pretraining import trainer as _trainer

sys.modules[__name__] = _trainer
