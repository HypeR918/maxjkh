import inspect as _inspect
if not hasattr(_inspect, "getargspec"):
    _orig_getfullargspec = _inspect.getfullargspec
    def _getargspec_compat(func):
        spec = _orig_getfullargspec(func)
        return (spec.args, spec.varargs, spec.varkw, spec.defaults)
    _inspect.getargspec = _getargspec_compat

import logging
import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path

logger = logging.getLogger(__name__)

try:
    import pymorphy2
    _morph = pymorphy2.MorphAnalyzer()
    HAS_MORPH = True
except ImportError:
    _morph = None
    HAS_MORPH = False
    logger.warning("pymorphy2 не установлен. Морфологический анализ словоформ недоступен.")
except Exception as e:
    _morph = None
    HAS_MORPH = False
    logger.warning("Ошибка инициализации pymorphy2: %s", e)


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


def _generate_word_forms(word: str) -> set[str]:
    if not HAS_MORPH or len(word) < 3 or not word.isalpha():
        return set()

    forms = set()
    try:
        parsed = _morph.parse(word)
        if not parsed:
            return set()

        best = parsed[0]
        for form in best.lexeme:
            normal_form = form.normal_form
            forms.add(normal_form)
            for variant in form.forms:
                if hasattr(variant, "word"):
                    forms.add(variant.word)
    except Exception:
        logger.debug("Ошибка морфологического анализа слова: %s", word)

    return forms


class BadWordsDetector:
    def __init__(self, words: set[str] | None = None):
        self.words: set[str] = set()
        self.normalized_words: dict[str, str] = {}
        self.lemma_forms: dict[str, set[str]] = {}
        self.pattern_words: dict[str, str] = {}
        self.pattern = None
        self.reload(words or set())

    def reload(self, words: set[str]) -> None:
        self.words = {word.strip().casefold() for word in words if word.strip()}
        self.normalized_words = {
            word: normalize_compact(word)
            for word in self.words
            if normalize_compact(word)
        }
        self.lemma_forms = {}
        if HAS_MORPH:
            for word in self.words:
                forms = _generate_word_forms(word)
                if forms:
                    self.lemma_forms[word] = forms
            if self.lemma_forms:
                logger.info(
                    "Сгенерированы словоформы для %d из %d слов",
                    len(self.lemma_forms),
                    len(self.words),
                )
        self.pattern = self._build_pattern()

    def find(self, text: str | None) -> BadWordMatch | None:
        if not text or not self.words:
            return None

        normalized_text = normalize_text(text)
        if self.pattern:
            match = self.pattern.search(normalized_text)
            if match:
                variant = match.group(0)
                return BadWordMatch(word=self.pattern_words.get(variant, variant), source="word")

        compact_text = compact(normalized_text)
        for original, normalized_word in sorted(
            self.normalized_words.items(),
            key=lambda item: len(item[1]),
            reverse=True,
        ):
            if len(normalized_word) >= 3 and normalized_word in compact_text:
                return BadWordMatch(word=original, source="compact")

        if HAS_MORPH and self.lemma_forms:
            morph_match = self._check_morphology(text)
            if morph_match:
                return morph_match

        return None

    def _check_morphology(self, text: str) -> BadWordMatch | None:
        if not HAS_MORPH or not _morph:
            return None

        words_in_text = re.findall(r"[а-яёА-ЯЁa-zA-Z]{3,}", text)
        for token in words_in_text:
            try:
                parsed = _morph.parse(token.lower())
                if not parsed:
                    continue
                best = parsed[0]
                token_lemma = best.normal_form
                for bad_word, forms in self.lemma_forms.items():
                    if token_lemma in forms:
                        return BadWordMatch(word=bad_word, source="morphology")
            except Exception:
                continue
        return None

    def contains(self, text: str | None) -> bool:
        return self.find(text) is not None

    def _build_pattern(self):
        self.pattern_words = {}
        if not self.normalized_words:
            return None

        for original, normalized in sorted(self.normalized_words.items()):
            self.pattern_words.setdefault(normalized, original)
        if HAS_MORPH and self.lemma_forms:
            for original, forms in sorted(self.lemma_forms.items()):
                for form in forms:
                    normalized = normalize_compact(form)
                    if normalized:
                        self.pattern_words.setdefault(normalized, original)

        alternatives = sorted(
            (re.escape(word) for word in self.pattern_words if len(word) >= 3),
            key=len,
            reverse=True,
        )
        if not alternatives:
            return None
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
