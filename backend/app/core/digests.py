"""구조화된 값의 결정론적 SHA-256을 공통 경계에서 계산합니다."""

import hashlib
import json


def digest(value: object) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
    ).hexdigest()


def value_digest(value: object) -> str:
    """기존 요청 지문과 호환되도록 자료형별 값을 정규화한다."""
    return digest(json.loads(json.dumps(value, default=str)))
