# 엑셀의 시트와 행 구조를 보존해 검증 오류를 원본 위치로 연결한다.
from dataclasses import dataclass


@dataclass(frozen=True)
class Sheet:
    index: int
    name: str
    headers: tuple[str, ...]
    rows: tuple[tuple[str, ...], ...]


@dataclass(frozen=True)
class Workbook:
    sheets: tuple[Sheet, ...]
    encoding: str
