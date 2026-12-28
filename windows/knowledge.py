"""Local text knowledge base for ScreenQA (Windows).

This module is a standard-library Python port of the Android implementation
``app/src/main/java/com/dsh/screenqa/LocalKnowledge.java``.  Ranking, parsing
and chunking follow the Java code as closely as possible, including its
quirks (see "Java parity notes" below).

What it does
------------
* Reads ``*.txt`` / ``*.md`` / ``*.text`` files in the knowledge-base
  directory.  **Only top-level files are read (non-recursive)**, the extension
  check is case-insensitive, and files are processed in sorted-name order.
  (``.text`` is a Windows-port extension requested for this module; Java only
  accepts ``.txt`` and ``.md``.)
* Lines of the form ``question<delimiter>answer`` (delimiters: ``\\t``, ``|``,
  ``｜``, ``=>``, ``->``, ``答案：``, ``答案:``) or two-line ``Q: ...`` /
  ``A: ...`` (also ``问:`` / ``答:``, full-width colon) are parsed into a
  question bank.  Every line is additionally used as reference text for
  retrieval.
* Each file is chunked separately into ~500-character chunks with 80 characters
  of overlap (step 420). A match in one file cannot include its neighbour.
* ``match()`` returns a question-bank answer on high bigram-Jaccard similarity
  (>= 0.72, exact containment scored as at least 0.8, normalized question
  shorter than 5 characters never matches).
* ``retrieve()`` scores chunks by bigram overlap, gates them on the share of
  the query's bigrams found in the chunk (>= 40%), and returns the best
  ``max_chunks`` chunks joined by ``"\\n---\\n"``.

Java parity notes / deliberate limits
-------------------------------------
* Per-file cap ``MAX_FILE_BYTES = 2_000_000`` bytes (larger files are skipped,
  same as Java's ``file.length() > 2_000_000L``) and a total cap of
  ``MAX_TOTAL_CHARS = 5_000_000`` characters of accumulated line text (reading
  stops once the total exceeds the cap, at line granularity, same as Java).
  Both guard against OOM on oversized input.
* Encoding is UTF-8 with ``errors="replace"`` (malformed bytes become U+FFFD,
  like Java's UTF-8 ``InputStreamReader``).
* ``split_qa`` keeps Java's ``index > 5`` rule: for one-line pairs the
  delimiter must sit at index >= 6, i.e. the question needs at least 6
  characters *before* trimming (so a 5-character question cannot use the
  one-line form; the two-line ``Q:`` / ``A:`` form accepts 5).  The trimmed
  question must still be at least 5 characters and the trimmed answer
  non-empty.
* ``chunk_text`` normalizes tabs/spaces (``[\\t ]+`` -> one space), collapses
  3+ newlines to two, and trims only characters <= U+0020 like Java's
  ``String.trim()``.  Unlike Java's ``\\s``, Python's ``normalize`` ``\\s``
  also removes Unicode whitespace such as U+3000 (as requested for this port).
* ``retrieve`` appends chunks until ``used >= max_chars`` and checks the limit
  *after* appending, exactly like Java: the chunk that crosses ``max_chars``
  is still included in full (so the result may exceed ``max_chars`` by up to
  one chunk).  With ``max_chunks <= 0`` the result is ``""``.
* ``match`` uses the *first* question-bank entry on equal scores (the score
  comparison is strict ``>``), and the comparison order is sorted file name,
  then line order within the file.
* Directory signature is ``name:size:mtime_ns;`` for each top-level text file
  (nanoseconds instead of Java's milliseconds, so edits within the same
  millisecond are still noticed).
* Files are visited in sorted-name order so ties are deterministic.
* Empty-directory quirk (same as Java): the initial signature is ``""`` and
  an existing empty directory also has signature ``""``, so no load happens
  until a text file appears or ``reload()`` is called; ``status`` therefore
  reads ``"未加载"`` in that case.  A *missing* directory is created on load.
* A missing kb directory is created on load (``mkdir -p``), like Java.
* Character counts are Python code points; Java counts UTF-16 code units.  The
  two only differ for characters outside the BMP (rare emoji etc.).
* ``file_list()`` lists the currently present top-level supported files
  (sorted by name) and does not trigger a load; files skipped for exceeding
  ``MAX_FILE_BYTES`` are still listed.  Sizes are byte sizes.

Thread safety: a re-entrant lock guards loading and the in-memory state, like
Java's ``synchronized (LOCK)``.
"""

from __future__ import annotations

import logging
import math
import re
import string
import threading
from pathlib import Path

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Constants (public so callers/tests can inspect or override them)
# ---------------------------------------------------------------------------

#: File extensions treated as knowledge-base text (case-insensitive).  Java
#: only accepts ``.txt``/``.md``; ``.text`` is an explicit Windows-port
#: addition.
TEXT_EXTENSIONS: tuple[str, ...] = (".txt", ".md", ".text")

#: Files larger than this many bytes are ignored while loading.
MAX_FILE_BYTES = 2_000_000
#: Reading stops once the accumulated line text (len(line) + 1 per line)
#: exceeds this many characters.
MAX_TOTAL_CHARS = 5_000_000

#: Minimum number of characters (after trimming) for a parsed QA question and
#: for the normalized question passed to ``match()``.
MIN_QUESTION_LEN = 5
MIN_TARGET_LEN = 5

#: ``match()`` returns an answer when the best similarity is >= this value.
MATCH_THRESHOLD = 0.72
#: Similarity floor used when one normalized text contains the other.
EXACT_SIMILARITY = 0.8

#: Chunking: window size and overlap, in characters.
CHUNK_SIZE = 500
CHUNK_OVERLAP = 80
#: Separator inserted between retrieved chunks.
CHUNK_SEPARATOR = "\n---\n"

#: ``retrieve()`` drops chunks covering less than this share of query bigrams.
MIN_COVER = 0.40
#: Exact containment only counts when the normalized question is at least
#: this long.
EXACT_MIN_LEN = 6
#: Coverage floor applied on exact containment.
EXACT_COVER = 0.99
#: Score bonus added on exact containment.
EXACT_BONUS = 10.0

#: One-line QA delimiters, tried in this order (first match wins).
QA_DELIMITERS: tuple[str, ...] = ("\t", "|", "｜", "=>", "->")
#: Fallback one-line answer markers, tried in this order.
ANSWER_MARKERS: tuple[str, ...] = ("答案：", "答案:")
#: Two-line QA question/answer prefixes (case-sensitive, like Java).
QUESTION_PREFIXES: tuple[str, ...] = ("Q:", "Q：", "问:", "问：")
ANSWER_PREFIXES: tuple[str, ...] = ("A:", "A：", "答:", "答：")

#: Punctuation removed by ``normalize()``: ASCII punctuation (Java ``\p{Punct}``)
#: plus the explicitly listed Chinese punctuation.
_CHINESE_PUNCT = "，。！？；：、“”‘’（）《》【】…—·"
_REMOVE_CHARS = string.punctuation + _CHINESE_PUNCT
_NORMALIZE_RE = re.compile(r"[\s" + re.escape(_REMOVE_CHARS) + r"]+")

#: Characters trimmed like Java ``String.trim()`` (everything <= U+0020).
_JAVA_TRIM_CHARS = "".join(chr(code) for code in range(0x21))

_SPACE_RUN_RE = re.compile(r"[\t ]+")
_BLANK_LINES_RE = re.compile(r"\n{3,}")
_MATH_TRANSLATION = str.maketrans(
    "０１２３４５６７８９＋－−×＊÷／＝＜＞％＾（）．",
    "0123456789+--**//=<>%^().",
)
_NUMERIC_RUN = re.compile(r"[0-9.()+*/^=<>%-]+")
_OPERATORS = re.compile(r"[+*/^=<>%-]")
_DIGIT = re.compile(r"[0-9]")


# ---------------------------------------------------------------------------
# Pure helpers (exposed for reuse and direct testing)
# ---------------------------------------------------------------------------


def _trim(text: str) -> str:
    """Trim like Java ``String.trim()``: strips chars <= U+0020 only."""
    return text.strip(_JAVA_TRIM_CHARS)


def normalize(text: str | None) -> str:
    """Lowercase and strip whitespace/ASCII punctuation/listed Chinese punct.

    Java: ``text.toLowerCase().replaceAll("[\\s\\p{Punct}，。！？；：、“”‘’（）《》【】…—·]", "")``.
    Python's ``\\s`` also covers Unicode whitespace (e.g. U+3000), as requested
    for this port.
    """
    if text is None:
        return ""
    return _NORMALIZE_RE.sub("", text.lower())


def _grams_from_normalized(value: str) -> set[str]:
    """Adjacent bigram set of an already-normalized string.

    If the string is a single character, the set contains that character
    (Java's ``set.isEmpty() && !value.isEmpty()`` fallback); otherwise empty.
    """
    result: set[str] = set()
    for index in range(len(value) - 1):
        result.add(value[index:index + 2])
    if not result and value:
        result.add(value)
    return result


def grams(text: str | None) -> set[str]:
    """Return the set of adjacent bigrams of ``normalize(text)``."""
    return _grams_from_normalized(normalize(text))


def _numeric_expressions(text: str) -> tuple[str, ...]:
    """Keep operators and grouping that the fuzzy text score would discard."""
    return tuple(part for part in _NUMERIC_RUN.findall("".join(text.split()))
                 if _DIGIT.search(part) and _OPERATORS.search(part))


def after_colon(value: str) -> str:
    """Strip the first prefix only, keeping e.g. the colon inside a time."""
    match = re.search("[:：]", value)
    return _trim(value[match.end():]) if match else value


def split_qa(line: str) -> tuple[str, str] | None:
    """Try to parse one trimmed line as a ``question<delimiter>answer`` pair.

    Mirrors Java ``splitQa``: for each delimiter in ``QA_DELIMITERS`` (and the
    ``答案：`` / ``答案:`` fallback), the *first* occurrence must be at index
    > 5; the trimmed question must be at least 5 characters and the trimmed
    answer non-empty.  The first delimiter that yields a valid pair wins.
    """
    for delimiter in QA_DELIMITERS:
        index = line.find(delimiter)
        if index > 5:
            question = _trim(line[:index])
            answer = _trim(line[index + len(delimiter):])
            if len(question) >= MIN_QUESTION_LEN and answer:
                return question, answer
    answer_index = line.find(ANSWER_MARKERS[0])
    if answer_index < 0:
        answer_index = line.find(ANSWER_MARKERS[1])
    if answer_index > 5:
        question = _trim(line[:answer_index])
        answer = _trim(line[answer_index + 3:])
        if len(question) >= MIN_QUESTION_LEN and answer:
            return question, answer
    return None


def chunk_text(text: str) -> list[str]:
    """Split reference text into ~500-char chunks with 80-char overlap.

    Normalizes ``[\\t ]+`` to a single space, collapses 3+ newlines to two,
    trims (Java trim), then slices with window ``CHUNK_SIZE`` and step
    ``CHUNK_SIZE - CHUNK_OVERLAP``.  Empty/whitespace-only text yields ``[]``.
    """
    normalized = _SPACE_RUN_RE.sub(" ", text)
    normalized = _BLANK_LINES_RE.sub("\n\n", normalized)
    normalized = _trim(normalized)
    chunks: list[str] = []
    step = CHUNK_SIZE - CHUNK_OVERLAP
    for start in range(0, len(normalized), step):
        end = min(len(normalized), start + CHUNK_SIZE)
        chunks.append(normalized[start:end])
        if end == len(normalized):
            break
    return chunks


def similarity(a: str, b: str) -> float:
    """Bigram Jaccard similarity with Java's containment floor.

    ``|grams(a) & grams(b)| / |grams(a) | grams(b)|``; if either gram set is
    empty the score is 0.  If ``a`` contains ``b`` or ``b`` contains ``a``
    (on the raw arguments, as in Java), the score is at least 0.8.
    """
    return _similarity(a, b, grams(a), grams(b))


def _similarity(a: str, b: str, grams_a: set[str], grams_b: set[str]) -> float:
    if not grams_a or not grams_b:
        return 0.0
    intersection = len(grams_a & grams_b)
    score = intersection / (len(grams_a) + len(grams_b) - intersection)
    if b in a or a in b:
        score = max(score, EXACT_SIMILARITY)
    return score


# ---------------------------------------------------------------------------
# Knowledge base
# ---------------------------------------------------------------------------


class KnowledgeBase:
    """In-memory view of a ``kb`` directory (see module docstring).

    Usage::

        kb = KnowledgeBase(r"%USERPROFILE%\\.screenqa\\kb")
        hit = kb.match(question)          # (question, answer) | None
        ref = kb.retrieve(question)       # "" when nothing is relevant

    Both ``match`` and ``retrieve`` check the directory signature first and
    reload automatically when files were added/removed/edited.
    """

    def __init__(self, kb_dir: str | Path) -> None:
        #: Directory that holds the knowledge-base text files.
        self.dir: Path = Path(kb_dir)
        self._lock = threading.RLock()
        self._qas: list[tuple[str, str]] = []
        self._chunks: list[str] = []
        # Java initializes the signature to "" and status to "未加载"; see the
        # empty-directory note in the module docstring.
        self._signature = ""
        self._status = "未加载"

    # -- loading ----------------------------------------------------------

    @staticmethod
    def _is_text_file(path: Path) -> bool:
        try:
            return not path.is_symlink() and path.is_file() and path.name.lower().endswith(TEXT_EXTENSIONS)
        except OSError:
            return False

    def _text_files(self) -> list[Path]:
        """Top-level supported text files, sorted by file name."""
        try:
            files = [path for path in self.dir.iterdir() if self._is_text_file(path)]
        except OSError:
            return []
        files.sort(key=lambda path: path.name)
        return files

    def _current_signature(self) -> str:
        """Signature over top-level text files: ``name:size:mtime_ns;``."""
        if not self.dir.is_dir():
            return "none"
        parts: list[str] = []
        for path in self._text_files():
            try:
                stat = path.stat()
            except OSError:
                continue
            parts.append(f"{path.name}:{stat.st_size}:{stat.st_mtime_ns};")
        return "".join(parts)

    def _ensure(self) -> None:
        """Reload if the directory signature changed since the last load."""
        current = self._current_signature()
        with self._lock:
            if current == self._signature:
                return
            self._load_locked()

    def reload(self) -> None:
        """Force a re-read of the kb directory (even if the signature matches)."""
        with self._lock:
            self._load_locked()

    def _load_locked(self) -> None:
        """Read files, parse questbank entries and build chunks.

        Caller must hold ``self._lock``.
        """
        qas: list[tuple[str, str]] = []
        try:
            self.dir.mkdir(parents=True, exist_ok=True)
        except OSError:
            logger.warning("cannot create kb directory")

        # Do not mark new or edited files as loaded if they changed mid-read.
        before_read = self._current_signature()
        chunks: list[str] = []
        total = 0
        stop = False
        for path in self._text_files():
            if stop:
                break
            try:
                size = path.stat().st_size
            except OSError:
                continue
            if size > MAX_FILE_BYTES:
                continue
            try:
                # newline=None gives universal newlines: \r\n, \r and \n all
                # end a line and come back as "\n", matching BufferedReader.
                parts: list[str] = []
                with open(path, "r", encoding="utf-8-sig", errors="replace", newline=None) as handle:
                    pending_question: str | None = None
                    for raw_line in handle:
                        if total > MAX_TOTAL_CHARS:
                            stop = True
                            break
                        line = raw_line[:-1] if raw_line.endswith("\n") else raw_line
                        parts.append(line)
                        parts.append("\n")
                        total += len(line) + 1
                        value = _trim(line)
                        if not value:
                            continue
                        pair = split_qa(value)
                        if pair is not None:
                            qas.append(pair)
                            pending_question = None
                            continue
                        if value.startswith(QUESTION_PREFIXES):
                            pending_question = after_colon(value)
                        elif pending_question is not None and value.startswith(ANSWER_PREFIXES):
                            answer = after_colon(value)
                            if len(pending_question) >= MIN_QUESTION_LEN and answer:
                                qas.append((pending_question, answer))
                            pending_question = None
                chunks.extend(chunk_text("".join(parts)))
            except OSError:
                logger.warning("read kb file failed")

        self._qas = qas
        self._chunks = chunks
        self._signature = before_read
        self._status = f"{len(qas)} 题 / {len(chunks)} 段"

    # -- inspection -------------------------------------------------------

    def has_content(self) -> bool:
        """True when at least one QA pair or reference chunk is loaded."""
        self._ensure()
        with self._lock:
            return bool(self._qas or self._chunks)

    @property
    def status(self) -> str:
        """Short status string like ``"12 题 / 3 段"`` (``"未加载"`` before load)."""
        self._ensure()
        with self._lock:
            return self._status

    def file_list(self) -> list[dict[str, object]]:
        """List supported text files currently present in the kb directory.

        Non-recursive (top-level only), sorted by name.  Each entry is
        ``{"name": str, "size": int}`` where ``size`` is the file size in
        bytes.  Does not trigger a load and does not create the directory.
        """
        result: list[dict[str, object]] = []
        for path in self._text_files():
            try:
                size = path.stat().st_size
            except OSError:
                continue
            result.append({"name": path.name, "size": int(size)})
        return result

    def qas(self) -> list[tuple[str, str]]:
        """Snapshot of parsed ``(question, answer)`` pairs (after ensure)."""
        self._ensure()
        with self._lock:
            return list(self._qas)

    def chunks(self) -> list[str]:
        """Snapshot of reference chunks (after ensure)."""
        self._ensure()
        with self._lock:
            return list(self._chunks)

    # -- querying ---------------------------------------------------------

    def match(self, question: str) -> tuple[str, str] | None:
        """Return ``(question, answer)`` from the question bank, or ``None``.

        * Normalized question shorter than 5 characters never matches.
        * Each QA question is compared with ``similarity()``; the first entry
          with the strictly highest score wins (ties keep file/line order).
        * A hit requires the best score to be >= 0.72; a hit returns the
          original (trimmed) question and answer, not normalized text.
        """
        self._ensure()
        query = (question or "").translate(_MATH_TRANSLATION)
        target = normalize(query)
        if len(target) < MIN_TARGET_LEN:
            return None
        target_grams = _grams_from_normalized(target)
        expressions = _numeric_expressions(query)
        with self._lock:
            qas = list(self._qas)
        best: tuple[str, str] | None = None
        best_score = 0.0
        for qa in qas:
            source = qa[0].translate(_MATH_TRANSLATION)
            candidate = normalize(source)
            if len(candidate) < MIN_TARGET_LEN:
                continue
            score = _similarity(target, candidate, target_grams, _grams_from_normalized(candidate))
            if score > best_score and score >= MATCH_THRESHOLD and _numeric_expressions(source) == expressions:
                best_score = score
                best = qa
                if score == 1.0:
                    break
        return best

    def retrieve(
        self,
        question: str,
        max_chunks: int = 4,
        max_chars: int = 2500,
    ) -> str:
        """Return the reference chunks most relevant to ``question``.

        For each chunk:

        * ``cover = |query_grams & chunk_grams| / |query_grams|``; chunks with
          ``cover < 0.40`` are dropped (exactly 0.40 passes).
        * Exact containment of the normalized question (length >= 6) in the
          normalized chunk sets ``cover = max(cover, 0.99)`` and adds 10 to
          the score.
        * ``score = intersection / sqrt(|chunk_grams| + 1)`` (+ 10 if exact).

        Chunks are sorted by score descending (ties keep chunk order), then up
        to ``max_chunks`` chunks are appended separated by ``"\\n---\\n"``.
        Accumulated chunk length is checked *after* each append (Java
        behaviour): the chunk that reaches/exceeds ``max_chars`` is included
        in full and ends the loop.  Returns ``""`` when nothing matches.
        """
        self._ensure()
        with self._lock:
            chunks = list(self._chunks)
        if not chunks:
            return ""

        normalized_question = normalize(question)
        query_grams = _grams_from_normalized(normalized_question)
        if not query_grams:
            return ""
        query_size = len(query_grams)
        scored: list[tuple[str, float]] = []
        for chunk in chunks:
            chunk_normalized = normalize(chunk)
            chunk_grams = _grams_from_normalized(chunk_normalized)
            intersection = len(query_grams & chunk_grams)
            cover = intersection / query_size
            exact = (
                len(normalized_question) >= EXACT_MIN_LEN
                and normalized_question in chunk_normalized
            )
            if exact:
                cover = max(cover, EXACT_COVER)
            if cover < MIN_COVER:
                continue
            score = intersection / math.sqrt(len(chunk_grams) + 1.0)
            if exact:
                score += EXACT_BONUS
            if score > 0:
                scored.append((chunk, score))

        scored.sort(key=lambda item: item[1], reverse=True)

        parts: list[str] = []
        used = 0
        for index in range(min(len(scored), max_chunks)):
            chunk = scored[index][0]
            if parts:  # builder.length() > 0 in Java
                parts.append(CHUNK_SEPARATOR)
            parts.append(chunk)
            used += len(chunk)
            if used >= max_chars:
                break
        return "".join(parts)


__all__ = [
    "KnowledgeBase",
    "normalize",
    "grams",
    "similarity",
    "split_qa",
    "after_colon",
    "chunk_text",
    "TEXT_EXTENSIONS",
    "MAX_FILE_BYTES",
    "MAX_TOTAL_CHARS",
    "MIN_QUESTION_LEN",
    "MIN_TARGET_LEN",
    "MATCH_THRESHOLD",
    "EXACT_SIMILARITY",
    "CHUNK_SIZE",
    "CHUNK_OVERLAP",
    "CHUNK_SEPARATOR",
    "MIN_COVER",
    "EXACT_MIN_LEN",
    "EXACT_COVER",
    "EXACT_BONUS",
]
