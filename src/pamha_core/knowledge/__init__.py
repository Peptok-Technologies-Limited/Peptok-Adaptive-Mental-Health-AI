"""Governed knowledge taxonomy contracts."""

from .embeddings import SentenceTransformerProvider
from .postgres_retrieval import (
	KnowledgeVectorCandidate,
	KnowledgeVectorIndexUnavailableError,
	PostgresKnowledgeVectorIndex,
)
from .rag import GroundedDraft, KnowledgeRAG, RAGResponse, SafetyAssessment
from .registry import TaxonomyRegistry
from .repository import (
	EmbeddingProvider,
	EmbeddingUnavailableError,
	IngestionResult,
	KnowledgeChunk,
	KnowledgePermissionError,
	KnowledgeRepository,
	KnowledgeRetrievalLimitError,
)
from .api import VoiceAudio, VoiceSynthesisProvider, VoiceTranscriptionProvider
from .voice import (
	BuiltInPyttsx3Synthesizer,
	BuiltInWhisperTranscriber,
	create_builtin_voice_providers,
)
from .external import (
	ExternalAnswerValidator,
	ExternalConsentProvider,
	ExternalGenerationProvider,
	ExternalJsonClient,
	ExternalProviderConfig,
	ExternalSafetyGate,
	create_external_converse_rag,
)

__all__ = [
	"EmbeddingProvider",
	"EmbeddingUnavailableError",
	"GroundedDraft",
	"IngestionResult",
	"KnowledgeChunk",
	"KnowledgePermissionError",
	"KnowledgeRAG",
	"KnowledgeRepository",
	"KnowledgeRetrievalLimitError",
	"KnowledgeVectorCandidate",
	"KnowledgeVectorIndexUnavailableError",
	"PostgresKnowledgeVectorIndex",
	"RAGResponse",
	"SafetyAssessment",
	"SentenceTransformerProvider",
	"TaxonomyRegistry",
	"VoiceAudio",
	"VoiceSynthesisProvider",
	"VoiceTranscriptionProvider",
	"BuiltInPyttsx3Synthesizer",
	"BuiltInWhisperTranscriber",
	"create_builtin_voice_providers",
	"ExternalAnswerValidator",
	"ExternalConsentProvider",
	"ExternalGenerationProvider",
	"ExternalJsonClient",
	"ExternalProviderConfig",
	"ExternalSafetyGate",
	"create_external_converse_rag",
]
