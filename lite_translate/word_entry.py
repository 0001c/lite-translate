"""Underlying word/dictionary translation data model, detection, prompt protocol, and parser."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any

from .lang import detect_language, lang_label

# Canonical POS normalization map (English full/abbr + Chinese names -> concise standard abbr)
_POS_CANONICAL: dict[str, str] = {
    "n": "n.",
    "n.": "n.",
    "noun": "n.",
    "名词": "n.",
    "v": "v.",
    "v.": "v.",
    "verb": "v.",
    "动词": "v.",
    "vt": "vt.",
    "vt.": "vt.",
    "transitive verb": "vt.",
    "及物动词": "vt.",
    "vi": "vi.",
    "vi.": "vi.",
    "intransitive verb": "vi.",
    "不及物动词": "vi.",
    "adj": "adj.",
    "adj.": "adj.",
    "adjective": "adj.",
    "形容词": "adj.",
    "adv": "adv.",
    "adv.": "adv.",
    "adverb": "adv.",
    "副词": "adv.",
    "pron": "pron.",
    "pron.": "pron.",
    "pronoun": "pron.",
    "代词": "pron.",
    "prep": "prep.",
    "prep.": "prep.",
    "preposition": "prep.",
    "介词": "prep.",
    "conj": "conj.",
    "conj.": "conj.",
    "conjunction": "conj.",
    "连词": "conj.",
    "interj": "interj.",
    "interj.": "interj.",
    "int": "interj.",
    "int.": "interj.",
    "interjection": "interj.",
    "感叹词": "interj.",
    "叹词": "interj.",
    "art": "art.",
    "art.": "art.",
    "article": "art.",
    "冠词": "art.",
    "num": "num.",
    "num.": "num.",
    "numeral": "num.",
    "数词": "num.",
    "aux": "aux.",
    "aux.": "aux.",
    "auxiliary": "aux.",
    "助动词": "aux.",
    "det": "det.",
    "det.": "det.",
    "determiner": "det.",
    "限定词": "det.",
    "phr": "phr.",
    "phr.": "phr.",
    "phrase": "phr.",
    "短语": "phr.",
    "词组": "phr.",
    "idiom": "idiom",
    "成语": "idiom",
    "习语": "idiom",
    "abbr": "abbr.",
    "abbr.": "abbr.",
    "abbreviation": "abbr.",
    "缩写": "abbr.",
    "形": "adj.",
    "名": "n.",
    "动": "v.",
    "副": "adv.",
}

_POS_TOKEN_PATTERN = (
    r"(?:transitive\s+verb|intransitive\s+verb|interjection|preposition|conjunction|"
    r"determiner|abbreviation|adjective|auxiliary|adverb|pronoun|article|numeral|"
    r"phrase|idiom|noun|verb|interj\.?|prep\.?|conj\.?|pron\.?|abbr\.?|adj\.?|"
    r"adv\.?|art\.?|num\.?|aux\.?|det\.?|phr\.?|vt\.?|vi\.?|int\.?|n\.|v\.|"
    r"及物动词|不及物动词|形容词|感叹词|限定词|助动词|名词|动词|副词|代词|介词|连词|叹词|冠词|数词|短语|词组|成语|习语|缩写)"
)

_RE_BRACKET_POS = re.compile(
    rf"^[\-\*•·\s]*[\[\(（【]\s*({_POS_TOKEN_PATTERN})\s*[\]\)）】]\s*(.+)$",
    re.IGNORECASE,
)
_RE_PREFIX_POS = re.compile(
    rf"^[\-\*•·\s]*(?:\*\*)?({_POS_TOKEN_PATTERN})(?:\*\*)?(?:[\s:：]+|(?<=[\.])\s*)(.+)$",
    re.IGNORECASE,
)
_RE_SUFFIX_POS = re.compile(
    rf"^(.+?)\s*[\(\[（【]\s*({_POS_TOKEN_PATTERN})\s*[\)\]）】]\s*$",
    re.IGNORECASE,
)
_RE_INLINE_PAREN_POS = re.compile(
    rf"\s*[\(\[（【]\s*{_POS_TOKEN_PATTERN}\s*[\)\]）】]",
    re.IGNORECASE,
)
_RE_PHONETIC = re.compile(r"^\s*(/[^/\n]{1,48}/|\[[^\]\n]{1,48}\])\s*$")
_RE_INLINE_PHONETIC = re.compile(r"\s*/[^/\n]{1,48}/\s*")

_RE_MEANING_HEADER = re.compile(
    r"^(?:#+\s*)?(?:\*\*)?(?:词义|释义|词性与释义|译文|翻译|Meanings?|Definitions?)(?:\*\*)?\s*[:：]?\s*$",
    re.IGNORECASE,
)
_RE_EXAMPLE_HEADER = re.compile(
    r"^(?:#+\s*)?(?:\*\*)?(?:例句|双语例句|使用例句|示例|Examples?|Example\s+Sentences?)(?:\*\*)?\s*[:：]?\s*$",
    re.IGNORECASE,
)
_RE_NUMBERED_LINE = re.compile(r"^(?:[-*•]\s*)?(?:\d{1,2}\s*[\.、\)）]|[\(（]\d{1,2}[\)）])\s*(.+)$")
_RE_TRANS_PREFIX = re.compile(
    r"^(?:[-*•\s]*)(?:\*\*)?(?:译文|翻译|中文|释义|Translation|Meaning|=>|->|→)(?:\*\*)?\s*[:：]?\s*(.+)$",
    re.IGNORECASE,
)

# Word / lexical-term detection regexes
_RE_URL_OR_PATH = re.compile(r"(?:https?://|ftp://|www\.|[A-Za-z]:\\|/\S+/)", re.IGNORECASE)
_RE_LATIN_WORD = re.compile(r"^[A-Za-zÀ-ÖØ-öø-ÿ\u0400-\u04ff]+(?:['’\-][A-Za-zÀ-ÖØ-öø-ÿ\u0400-\u04ff]+)*$")
_RE_CJK_WORD = re.compile(r"^[\u4e00-\u9fff\u3400-\u4dbf]{1,4}$")
_RE_JA_WORD = re.compile(r"^[\u3040-\u30ff\u31f0-\u31ff\u4e00-\u9fffー]{1,6}$")
_RE_KO_WORD = re.compile(r"^[\uac00-\ud7af]{1,6}$")


def normalize_pos(raw: str) -> str:
    """Normalize a POS label to a concise standard abbreviation (e.g. 'adjective' -> 'adj.')."""
    key = " ".join((raw or "").strip().lower().split())
    if not key:
        return ""
    if key in _POS_CANONICAL:
        return _POS_CANONICAL[key]
    key_no_dot = key.rstrip(".")
    if key_no_dot in _POS_CANONICAL:
        return _POS_CANONICAL[key_no_dot]
    return raw.strip()


def _clean_markdown(text: str) -> str:
    t = (text or "").strip()
    t = re.sub(r"\*\*(.+?)\*\*", r"\1", t)
    t = re.sub(r"__(.+?)__", r"\1", t)
    t = re.sub(r"`(.+?)`", r"\1", t)
    return t.strip()


def strip_pos_for_tts(text: str) -> str:
    """Remove part-of-speech labels and phonetic annotations so TTS reads only the translation."""
    cleaned = _clean_markdown(text)
    if not cleaned:
        return ""
    cleaned = _RE_INLINE_PHONETIC.sub(" ", cleaned)
    cleaned = _RE_INLINE_PAREN_POS.sub("", cleaned)

    parts = re.split(r"[;；\n]+", cleaned)
    out: list[str] = []
    seen: set[str] = set()
    for part in parts:
        p = part.strip(" -•*·\t")
        if not p:
            continue
        m = _RE_BRACKET_POS.match(p)
        if m:
            p = m.group(2).strip()
        else:
            m2 = _RE_PREFIX_POS.match(p)
            if m2 and normalize_pos(m2.group(1)):
                p = m2.group(2).strip()
        p = _RE_INLINE_PAREN_POS.sub("", p).strip(" ,;，；/、")
        if not p:
            continue
        dedup_key = p.lower()
        if dedup_key not in seen:
            seen.add(dedup_key)
            out.append(p)
    if not out:
        return cleaned.strip()
    joined = ", ".join(out)
    if detect_language(joined) in ("zh-Hans", "ja"):
        return "，".join(out)
    return joined


def is_single_word_or_term(text: str) -> bool:
    """Return True if *text* looks like a single word or short lexical term."""
    t = (text or "").strip()
    if not t or len(t) > 40 or "\n" in t or "\r" in t:
        return False
    if _RE_URL_OR_PATH.search(t):
        return False
    if any(ch.isspace() for ch in t):
        return False
    if _RE_LATIN_WORD.match(t):
        return True
    if _RE_CJK_WORD.match(t):
        return True
    if _RE_JA_WORD.match(t):
        return True
    if _RE_KO_WORD.match(t):
        return True
    return False


def build_word_system_prompt(base_prompt: str, source_lang: str, target_lang: str) -> str:
    """Append a concise structured dictionary protocol to *base_prompt* for single-word queries."""
    target_name = lang_label(target_lang)
    src_resolved = source_lang if (source_lang and source_lang != "auto") else ""
    src_name = lang_label(src_resolved) if src_resolved else "源语言"

    # Decide which language the example sentence itself should be written in:
    # For zh <-> foreign lookups, the learning/foreign language is the example sentence,
    # and Chinese is its translation.
    if target_lang == "zh-Hans" and src_resolved and src_resolved != "zh-Hans":
        ex_src_name = src_name
        ex_tgt_name = "简体中文"
    else:
        ex_src_name = target_name
        ex_tgt_name = src_name if (src_resolved and src_resolved != target_lang) else "简体中文"

    protocol = (
        "\n\n【单词词典输出规范（必须严格遵守）】\n"
        "当前输入是一个单词/词语。请直接按以下格式输出，不要添加任何开场白、解释或 Markdown 代码块：\n"
        "词义：\n"
        f"- [词性缩写] {target_name}简洁译文\n"
        "（按词性分行列出 1~4 条；词性统一使用标准缩写如 n. / v. / adj. / adv. / prep. / conj. / phr.；"
        "译文只写词义本身，多个近义词用分号分隔，不要在译文中重复括号词性）\n"
        "例句：\n"
        f"1. {{{ex_src_name}例句}}\n"
        f"译文：{{{ex_tgt_name}译文}}\n"
        "（提供 3 句简洁实用的双语例句，每条严格两行：编号原句 + 译文行）"
    )
    return base_prompt.rstrip() + protocol


@dataclass
class WordMeaning:
    text: str
    pos: str = ""

    def to_dict(self) -> dict[str, str]:
        return {"text": self.text, "pos": self.pos}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> WordMeaning:
        return cls(
            text=str(data.get("text", "") or "").strip(),
            pos=normalize_pos(str(data.get("pos", "") or "")),
        )


@dataclass
class ExampleSentence:
    sentence: str
    translation: str = ""
    sentence_lang: str = ""
    translation_lang: str = ""

    def __post_init__(self) -> None:
        self.sentence = (self.sentence or "").strip()
        self.translation = (self.translation or "").strip()
        if not self.sentence_lang and self.sentence:
            self.sentence_lang = detect_language(self.sentence)
        if not self.translation_lang and self.translation:
            self.translation_lang = detect_language(self.translation)

    def to_dict(self) -> dict[str, str]:
        return {
            "sentence": self.sentence,
            "translation": self.translation,
            "sentence_lang": self.sentence_lang,
            "translation_lang": self.translation_lang,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ExampleSentence:
        return cls(
            sentence=str(data.get("sentence", "") or ""),
            translation=str(data.get("translation", "") or ""),
            sentence_lang=str(data.get("sentence_lang", "") or ""),
            translation_lang=str(data.get("translation_lang", "") or ""),
        )


@dataclass
class WordTranslation:
    meanings: list[WordMeaning] = field(default_factory=list)
    examples: list[ExampleSentence] = field(default_factory=list)
    phonetic: str = ""
    raw_text: str = ""

    def grouped_meanings(self) -> list[tuple[str, list[str]]]:
        """Group clean terms by normalized POS while preserving order and deduplicating."""
        groups: dict[str, list[str]] = {}
        order: list[str] = []
        for m in self.meanings:
            pos = normalize_pos(m.pos)
            clean = strip_pos_for_tts(m.text)
            if not clean:
                continue
            if pos not in groups:
                groups[pos] = []
                order.append(pos)
            terms = [x.strip() for x in re.split(r"[;；,/、]+", clean) if x.strip()]
            existing_lower = {x.lower() for x in groups[pos]}
            for term in terms:
                if term.lower() not in existing_lower:
                    groups[pos].append(term)
                    existing_lower.add(term.lower())
        return [(pos, groups[pos]) for pos in order if groups[pos]]

    @property
    def speak_text(self) -> str:
        """Pure translated word(s) ONLY — zero POS labels, zero phonetics, zero examples."""
        terms: list[str] = []
        seen: set[str] = set()
        for _pos, group_terms in self.grouped_meanings():
            for term in group_terms:
                k = term.lower()
                if k not in seen:
                    seen.add(k)
                    terms.append(term)
        if not terms:
            return strip_pos_for_tts(self.raw_text.splitlines()[0] if self.raw_text else "")
        sample = " ".join(terms)
        sep = "，" if detect_language(sample) in ("zh-Hans", "ja") else ", "
        return sep.join(terms)

    @property
    def copy_text(self) -> str:
        """Clean word translation text for one-click copy."""
        terms: list[str] = []
        seen: set[str] = set()
        for _pos, group_terms in self.grouped_meanings():
            for term in group_terms:
                k = term.lower()
                if k not in seen:
                    seen.add(k)
                    terms.append(term)
        if not terms:
            return self.raw_text
        sample = " ".join(terms)
        sep = "；" if detect_language(sample) in ("zh-Hans", "ja") else "; "
        return sep.join(terms)

    def to_dict(self) -> dict[str, Any]:
        return {
            "phonetic": self.phonetic,
            "meanings": [m.to_dict() for m in self.meanings],
            "examples": [ex.to_dict() for ex in self.examples],
        }

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), ensure_ascii=False)

    @classmethod
    def from_dict(cls, data: dict[str, Any], raw_text: str = "") -> WordTranslation | None:
        if not isinstance(data, dict):
            return None
        meanings = [
            WordMeaning.from_dict(m)
            for m in (data.get("meanings") or [])
            if isinstance(m, dict) and str(m.get("text", "")).strip()
        ]
        examples = [
            ExampleSentence.from_dict(ex)
            for ex in (data.get("examples") or [])
            if isinstance(ex, dict) and str(ex.get("sentence", "")).strip()
        ]
        phonetic = str(data.get("phonetic", "") or "").strip()
        if not meanings and not examples:
            return None
        return cls(meanings=meanings, examples=examples, phonetic=phonetic, raw_text=raw_text)

    @classmethod
    def from_json(cls, payload: str, raw_text: str = "") -> WordTranslation | None:
        if not payload or not payload.strip():
            return None
        try:
            data = json.loads(payload)
        except Exception:
            return None
        return cls.from_dict(data, raw_text=raw_text)


def _parse_meaning_line(line: str) -> list[WordMeaning]:
    """Parse one meaning line into one or more WordMeaning objects.

    Handles:
      - `- [adj.] local; partial`
      - `adj. local; partial`
      - `local (adjective); partial (adjective); part (noun)`
      - `local (adj.) / partial (adj.)`
    """
    text = _clean_markdown(line).strip()
    if not text:
        return []

    # 1. Leading bracketed POS: `- [adj.] local; partial`
    m = _RE_BRACKET_POS.match(text)
    if m:
        pos = normalize_pos(m.group(1))
        body = _RE_INLINE_PAREN_POS.sub("", m.group(2)).strip(" ;；,，")
        if body:
            return [WordMeaning(text=body, pos=pos)]

    # 2. Leading prefix POS: `adj. local; partial` or `名词：局部`
    m = _RE_PREFIX_POS.match(text)
    if m:
        pos = normalize_pos(m.group(1))
        body = _RE_INLINE_PAREN_POS.sub("", m.group(2)).strip(" ;；,，")
        if body and pos:
            return [WordMeaning(text=body, pos=pos)]

    # 3. Semicolon/slash-separated items with inline suffix POS:
    #    `local (adjective); partial (adjective); part (noun)`
    segments = [seg.strip() for seg in re.split(r"[;；]+", text) if seg.strip()]
    parsed_items: list[WordMeaning] = []
    has_any_pos = False
    for seg in segments:
        seg_clean = seg.lstrip("-*•· ").strip()
        ms = _RE_SUFFIX_POS.match(seg_clean)
        if ms:
            word_part = ms.group(1).strip(" ;；,，")
            pos_part = normalize_pos(ms.group(2))
            if word_part:
                parsed_items.append(WordMeaning(text=word_part, pos=pos_part))
                has_any_pos = True
                continue
        mb = _RE_BRACKET_POS.match(seg_clean)
        if mb:
            pos_part = normalize_pos(mb.group(1))
            word_part = mb.group(2).strip(" ;；,，")
            if word_part:
                parsed_items.append(WordMeaning(text=word_part, pos=pos_part))
                has_any_pos = True
                continue
        mp = _RE_PREFIX_POS.match(seg_clean)
        if mp:
            pos_part = normalize_pos(mp.group(1))
            word_part = mp.group(2).strip(" ;；,，")
            if word_part and pos_part:
                parsed_items.append(WordMeaning(text=word_part, pos=pos_part))
                has_any_pos = True
                continue
        if seg_clean:
            parsed_items.append(WordMeaning(text=seg_clean, pos=""))

    if has_any_pos:
        return parsed_items

    # Plain meaning without POS (only used when examples are also present)
    return [WordMeaning(text=text.lstrip("-*•· ").strip(), pos="")]


def _split_inline_example(text: str) -> tuple[str, str]:
    """Split single-line bilingual example like `Sentence. — 译文。` or `Sentence. => 译文。`."""
    for sep in (" => ", " -> ", " → ", " — ", " —— ", " | "):
        if sep in text:
            left, right = text.split(sep, 1)
            left, right = left.strip(), right.strip()
            if left and right:
                return left, right
    return text.strip(), ""


def parse_word_translation(
    raw_text: str,
    source_text: str = "",
    detected_lang: str = "auto",
    target_lang: str = "auto",
) -> WordTranslation | None:
    """Parse structured or semi-structured word translation output into a WordTranslation.

    Returns None for normal sentence/paragraph translations that have neither POS-annotated
    meanings nor example sentences.
    """
    if not raw_text or not raw_text.strip():
        return None
    # If caller provided a long multi-word source sentence, do not misclassify numbered lists as a word entry
    if source_text and not is_single_word_or_term(source_text):
        return None

    lines = [ln.strip() for ln in raw_text.replace("\r\n", "\n").replace("\r", "\n").split("\n")]

    meanings: list[WordMeaning] = []
    examples: list[ExampleSentence] = []
    phonetic = ""
    section = "auto"  # auto | meanings | examples
    pending_sentence: str | None = None

    def _flush_pending() -> None:
        nonlocal pending_sentence
        if pending_sentence:
            examples.append(ExampleSentence(sentence=pending_sentence, translation=""))
            pending_sentence = None

    for raw_line in lines:
        line = _clean_markdown(raw_line)
        if not line:
            continue

        # Skip horizontal rules
        if re.fullmatch(r"[-_=*·•]{3,}", line):
            continue

        # Section headers
        if _RE_MEANING_HEADER.match(line):
            _flush_pending()
            section = "meanings"
            continue
        if _RE_EXAMPLE_HEADER.match(line):
            _flush_pending()
            section = "examples"
            continue

        # Standalone phonetic line
        if section != "examples" and not phonetic:
            mp = _RE_PHONETIC.match(line)
            if mp:
                phonetic = mp.group(1).strip()
                continue

        # Detect transition into examples via numbered line
        m_num = _RE_NUMBERED_LINE.match(line)
        if m_num:
            body = m_num.group(1).strip()
            # Numbered meaning inside explicit 词义 section (e.g. "1. [adj.] local")
            if section == "meanings" and (
                _RE_BRACKET_POS.match(body)
                or _RE_PREFIX_POS.match(body)
                or _RE_SUFFIX_POS.match(body)
            ):
                meanings.extend(_parse_meaning_line(body))
                continue
            _flush_pending()
            section = "examples"
            sent, trans = _split_inline_example(body)
            if trans:
                examples.append(ExampleSentence(sentence=sent, translation=trans))
            else:
                pending_sentence = sent
            continue

        # Explicit translation prefix line (`译文：...` / `=> ...`)
        m_tr = _RE_TRANS_PREFIX.match(line)
        if m_tr and (section == "examples" or pending_sentence is not None):
            trans_text = m_tr.group(1).strip()
            if pending_sentence is not None:
                examples.append(ExampleSentence(sentence=pending_sentence, translation=trans_text))
                pending_sentence = None
            elif examples and not examples[-1].translation:
                ex = examples[-1]
                examples[-1] = ExampleSentence(sentence=ex.sentence, translation=trans_text)
            continue

        if section == "examples":
            if pending_sentence is not None:
                # Line immediately following a numbered sentence is its translation
                # unless it looks like the same language and another sentence
                examples.append(ExampleSentence(sentence=pending_sentence, translation=line))
                pending_sentence = None
            else:
                # Unnumbered example pair inside explicit `例句：` section
                sent, trans = _split_inline_example(line.lstrip("-*•· ").strip())
                if trans:
                    examples.append(ExampleSentence(sentence=sent, translation=trans))
                else:
                    pending_sentence = sent
            continue

        # Otherwise parse as meaning line
        meanings.extend(_parse_meaning_line(line))

    _flush_pending()

    has_pos = any(bool(m.pos) for m in meanings)
    if not has_pos and not examples:
        return None
    # Filter empty meanings
    meanings = [m for m in meanings if m.text.strip()]
    if not meanings and not examples:
        return None

    return WordTranslation(
        meanings=meanings,
        examples=examples,
        phonetic=phonetic,
        raw_text=raw_text.strip(),
    )
