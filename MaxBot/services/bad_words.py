import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path


SUBSTITUTIONS = str.maketrans({
    "a": "а",
    "b": "б",
    "c": "с",
    "e": "е",
    "h": "н",
    "k": "к",
    "m": "м",
    "o": "о",
    "p": "р",
    "t": "т",
    "x": "х",
    "y": "у",
    "ё": "е",
    "0": "о",
    "1": "и",
    "3": "з",
    "4": "ч",
    "5": "с",
    "6": "б",
    "7": "т",
    "8": "в",
    "@": "а",
    "$": "с",
})


@dataclass(frozen=True)
class BadWordMatch:
    word: str
    source: str


class BadWordsDetector:
    def __init__(self, words: set[str] | None = None):
        self.words: set[str] = set()
        self.normalized_words: dict[str, str] = {}
        self.pattern = None
        self.reload(words or set())

    def reload(self, words: set[str]) -> None:
        self.words = {word.strip().casefold() for word in words if word.strip()}
        self.normalized_words = {
            word: normalize_compact(word)
            for word in self.words
            if normalize_compact(word)
        }
        self.pattern = self._build_pattern()

    def find(self, text: str | None) -> BadWordMatch | None:
        if not text or not self.words:
            return None

        normalized_text = normalize_text(text)
        if self.pattern:
            match = self.pattern.search(normalized_text)
            if match:
                return BadWordMatch(word=match.group(0), source="word")

        compact_text = compact(normalized_text)
        for original, normalized_word in sorted(
            self.normalized_words.items(),
            key=lambda item: len(item[1]),
            reverse=True,
        ):
            if len(normalized_word) >= 3 and normalized_word in compact_text:
                return BadWordMatch(word=original, source="compact")

        return None

    def contains(self, text: str | None) -> bool:
        return self.find(text) is not None

    def _build_pattern(self):
        if not self.normalized_words:
            return None

        alternatives = sorted(
            {re.escape(word) for word in self.normalized_words.values()},
            key=len,
            reverse=True,
        )
        return re.compile(
            rf"(?<![0-9a-zа-яе])(?:{'|'.join(alternatives)})(?![0-9a-zа-яе])",
            re.IGNORECASE,
        )


def load_bad_words(file_path: Path) -> set[str]:
    try:
        with open(file_path, "r", encoding="utf-8") as f:
            return {word.strip().casefold() for word in f if word.strip()}
    except FileNotFoundError:
        file_path.write_text("", encoding="utf-8")
        return set()


def save_bad_words(bad_words: set[str], file_path: Path) -> None:
    file_path.write_text(
        "\n".join(sorted(bad_words)) + ("\n" if bad_words else ""),
        encoding="utf-8",
    )


def normalize_text(text: str) -> str:
    normalized = unicodedata.normalize("NFKC", text).casefold()
    normalized = "".join(
        char for char in normalized
        if unicodedata.category(char) != "Mn"
    )
    return normalized.translate(SUBSTITUTIONS)


def compact(text: str) -> str:
    return "".join(char for char in text if char.isalnum())


def normalize_compact(text: str) -> str:
    return compact(normalize_text(text))
