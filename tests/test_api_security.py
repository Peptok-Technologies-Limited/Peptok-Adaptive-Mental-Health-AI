import pytest

from pamha_core.api_security import strict_json_loads


@pytest.mark.parametrize(
	"payload",
	[
		'{"scope":"read","scope":"admin"}',
		'{"value":NaN}',
		'{"value":Infinity}',
	],
)
def test_strict_json_rejects_duplicate_keys_and_nonstandard_numbers(payload):
	with pytest.raises(ValueError):
		strict_json_loads(payload)


def test_strict_json_accepts_standard_json():
	assert strict_json_loads('{"scope":"read","count":2}') == {
		"scope": "read",
		"count": 2,
	}
