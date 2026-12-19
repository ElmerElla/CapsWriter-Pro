from functools import lru_cache

from core.settings import rules


@lru_cache(maxsize=1)
def corrector(words, threshold):
    from ..hotword.hot_phoneme import PhonemeCorrector

    engine = PhonemeCorrector(threshold)
    engine.update_hotwords(words)
    return engine


@lru_cache(maxsize=1)
def converter(locale):
    from opencc import OpenCC

    return OpenCC(locale)


@lru_cache(maxsize=1)
def compiled_rules(text):
    return tuple(rules(text))


def warm_up(options):
    """Build the enabled dictionaries while the recognition worker starts."""
    try:
        if options.hot and options.words:
            corrector(options.words, options.hot_thresh)
        if options.traditional:
            converter(options.traditional)
    except Exception:
        # Optional optimization. Normal dictation still retries and reports errors.
        pass


def process(text, options):
    if not text:
        return ""
    if options.hot and options.words:
        text = corrector(options.words, options.hot_thresh).correct(text).text
    if options.hot_rule:
        for pattern, replacement in compiled_rules(options.replacements):
            text = pattern.sub(replacement, text, timeout=0.1)
            if len(text) > 100000:
                raise ValueError("replacement too long")
    if options.format_spell:
        from .format_tools import adjust_space

        text = adjust_space(text)
    if options.traditional:
        text = converter(options.traditional).convert(text)
    return text
