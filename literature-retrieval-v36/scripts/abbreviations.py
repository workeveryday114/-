"""Find explicitly defined initialisms in retained scientific text."""

import re

from lexical_rank import TOKEN, lexical_terms


SHORT = re.compile(r"[A-Z][A-Z0-9]{1,7}")
PARENS = re.compile(r"\(([^()\n]{2,100})\)")
ROMAN = re.compile(r"[IVXLCDM]+")
CONNECTORS = {"and", "for", "in", "of", "on", "the", "to", "with"}


def is_short(value):
    return (SHORT.fullmatch(value) and not ROMAN.fullmatch(value)
            and sum(character.isalpha() for character in value) >= 2)


def matching_initials(tokens, short):
    """Check word initials, allowing connectors to be omitted."""
    at = 0
    for token in tokens:
        letter = token[0].upper()
        if at < len(short) and letter == short[at]:
            at += 1
        elif token.casefold() not in CONNECTORS:
            return False
    return at == len(short)


def definitions(text):
    """Yield the spelling, definition, and span of each explicit pairing."""
    for parens in PARENS.finditer(text):
        value = parens[1].strip()
        start_offset = max(0, parens.start() - 140)
        left = text[start_offset:parens.start()].rstrip()
        if is_short(value):
            # Stop before delimiters which usually end the current noun phrase.
            tail = re.search(r"[^.:;!?()\[\]\n]+$", left)
            if not tail:
                continue
            tokens = list(TOKEN.finditer(tail[0]))
            for first in range(len(tokens) - 1, max(-1, len(tokens) - len(value) - 4), -1):
                segment = tokens[first:]
                if len(segment) < 2 or segment[0][0].casefold() in CONNECTORS:
                    continue
                if matching_initials([token[0] for token in segment], value):
                    long_form = tail[0][segment[0].start():segment[-1].end()]
                    yield value, long_form, start_offset + tail.start() + segment[0].start(), parens.end()
                    break
        else:
            suffix = re.search(r"\b([A-Z][A-Z0-9]{1,7})$", left)
            terms = TOKEN.findall(value)
            if suffix and is_short(suffix[1]) and 2 <= len(terms) <= len(suffix[1]) + 3:
                if matching_initials(terms, suffix[1]):
                    yield suffix[1], value, start_offset + suffix.start(), parens.end()


def normalized_word(token):
    return next(lexical_terms(token), token.casefold())


def phrase_terms(text):
    return tuple(normalized_word(token) for token in TOKEN.findall(text))


def phrase_location(text, phrase):
    tokens = list(TOKEN.finditer(text))
    normalized = tuple(normalized_word(token[0]) for token in tokens)
    target = phrase_terms(phrase)
    for index in range(len(normalized) - len(target) + 1):
        if normalized[index:index + len(target)] == target:
            selected = tokens[index:index + len(target)]
            if all(re.fullmatch(r"[\s\-‐‑–]+", text[left.end():right.start()])
                   for left, right in zip(selected, selected[1:])):
                return selected[0].start(), selected[-1].end()
    return None


def contains_phrase(haystack, needle):
    return bool(needle) and any(haystack[index:index + len(needle)] == needle
                                for index in range(len(haystack) - len(needle) + 1))
