"""Book languages: names, LLM-facing labels and language-specific word lists.

The language of the book is the TTS language chosen in Setup
(``config["tts"]["language"]``, e.g. "Italian"). It decides:

* which prompt set is used for script generation, review and personas
  (``app/prompts/<code>/``, see prompt_library.py);
* the short labels the scripts add around the book text in the user prompt
  (they must be in the same language as the prompt they are inserted into);
* the word lists used by heuristics (first-person pronouns, titles,
  chapter headings, voice-actor folder names).

To add a language: add an entry to LANGUAGES, then a folder app/prompts/<code>/
with at least default_prompts.txt (missing files fall back to app/prompts/en/).
"""

DEFAULT_CODE = "en"

LANGUAGES = {
    "en": {
        "name": "English",
        "context": {
            "start": "(Start of the text)",
            "end": "(End of the text)",
            "part": "(Part {n} of {total})",
            "characters": "Characters in this book: {names}",
            "previous": "\nThe previous section ended with:",
        },
        "review": {
            "intro": "Contextual review.",
            "target": "The 'SCRIPT ENTRIES TO REVIEW' below are your TARGET BATCH.",
            "only_target": ("Use the PREVIOUS and NEXT entries only as context: do NOT include them "
                            "in your answer. Return only the corrected TARGET BATCH."),
            "before": "\n--- PREVIOUS ENTRIES (context only) ---",
            "after": "\n--- NEXT ENTRIES (context only) ---",
            "batch": "Batch {n} of {total}.",
            "previous_tail": "\nThe previous batch ended with:",
            "extra": "\nADDITIONAL REVIEW CONTEXT:\n{context}",
        },
        "first_person": ["i", "me", "my", "mine", "myself"],
    },
    "it": {
        "name": "Italian",
        "context": {
            "start": "(Inizio del testo)",
            "end": "(Fine del testo)",
            "part": "(Parte {n} di {total})",
            "characters": "Personaggi di questo libro: {names}",
            "previous": "\nLa sezione precedente terminava con:",
        },
        "review": {
            "intro": "Revisione con contesto.",
            "target": "Le 'BATTUTE DEL COPIONE DA REVISIONARE' qui sotto sono il tuo GRUPPO DA CORREGGERE.",
            "only_target": ("Usa le battute PRECEDENTI e SUCCESSIVE solo come contesto: NON includerle "
                            "nella risposta. Restituisci solo il GRUPPO DA CORREGGERE corretto."),
            "before": "\n--- BATTUTE PRECEDENTI (solo contesto) ---",
            "after": "\n--- BATTUTE SUCCESSIVE (solo contesto) ---",
            "batch": "Gruppo {n} di {total}.",
            "previous_tail": "\nIl gruppo precedente terminava con:",
            "extra": "\nCONTESTO AGGIUNTIVO PER LA REVISIONE:\n{context}",
        },
        "first_person": ["io", "mi", "mio", "mia", "miei", "mie", "ho", "sono", "ero", "avevo"],
    },
    "fr": {
        "name": "French",
        "context": {
            "start": "(Début du texte)",
            "end": "(Fin du texte)",
            "part": "(Partie {n} sur {total})",
            "characters": "Personnages de ce livre : {names}",
            "previous": "\nLa section précédente se terminait par :",
        },
        "first_person": ["je", "j", "me", "m", "moi", "mon", "ma", "mes", "suis", "étais", "avais"],
    },
    "es": {
        "name": "Spanish",
        "context": {
            "start": "(Inicio del texto)",
            "end": "(Fin del texto)",
            "part": "(Parte {n} de {total})",
            "characters": "Personajes de este libro: {names}",
            "previous": "\nLa sección anterior terminaba con:",
        },
        "first_person": ["yo", "me", "mí", "mi", "mis", "mío", "mía", "soy", "era", "estaba", "tenía"],
    },
    "de": {
        "name": "German",
        "context": {
            "start": "(Anfang des Textes)",
            "end": "(Ende des Textes)",
            "part": "(Teil {n} von {total})",
            "characters": "Figuren in diesem Buch: {names}",
            "previous": "\nDer vorherige Abschnitt endete mit:",
        },
        "first_person": ["ich", "mich", "mir", "mein", "meine", "meinen", "meinem", "meiner", "bin", "war", "hatte"],
    },
}

# TTS language names (Setup > Language) that have no entry above use the
# English prompts with the language name filled in.
_TTS_NAMES = {
    "english": "en", "italian": "it", "french": "fr", "spanish": "es", "german": "de",
}


def code_for(language):
    """Language code for a TTS language name ("Italian") or a code ("it")."""
    key = (language or "").strip().lower()
    if key in LANGUAGES:
        return key
    return _TTS_NAMES.get(key, DEFAULT_CODE)


def language_name(language):
    """English name of the book language, used inside the English prompts.

    "Auto" (or an empty value) becomes a neutral phrase, so the prompts still
    read naturally when the language is not known.
    """
    key = (language or "").strip()
    if not key or key.lower() == "auto":
        return "the same language as the source text"
    code = code_for(key)
    if code != DEFAULT_CODE or key.lower() in ("english", "en"):
        return LANGUAGES[code]["name"]
    return key  # a TTS language without its own prompts, e.g. "Japanese"


def book_language(config):
    """Book language name from the app config ("" when not set)."""
    return ((config or {}).get("tts") or {}).get("language") or ""


def labels(language, group):
    """LLM-facing labels of ``group`` ("context", "review") for a language.

    Languages without their own labels use the English ones, which match the
    English prompts they fall back to.
    """
    entry = LANGUAGES.get(code_for(language), {})
    return entry.get(group) or LANGUAGES[DEFAULT_CODE][group]


def first_person_words(language):
    """First-person pronouns and verbs of a language (all languages if unknown)."""
    code = code_for(language)
    if (language or "").strip() and code in LANGUAGES:
        return LANGUAGES[code]["first_person"]
    return sorted({w for entry in LANGUAGES.values() for w in entry["first_person"]})


# ── Word lists shared by every language ──────────────────────────────────────

# Voice-actor folders start with a category word: Narrator, Woman1, Man2,
# Girl1, Boy1 (or the same words in another supported language).
VOICE_CATEGORY_PREFIXES = (
    ("narrat", "narrator"), ("erzähl", "narrator"), ("erzahl", "narrator"),
    ("sprecher", "narrator"), ("locut", "narrator"),
    ("woman", "female"), ("female", "female"), ("donna", "female"), ("ragazza", "female"),
    ("femme", "female"), ("mujer", "female"), ("frau", "female"),
    ("man", "male"), ("male", "male"), ("uomo", "male"), ("ragazzo", "male"),
    ("homme", "male"), ("hombre", "male"), ("mann", "male"),
    ("girl", "girl"), ("bambina", "girl"), ("fille", "girl"), ("niña", "girl"), ("nina", "girl"),
    ("mädchen", "girl"), ("madchen", "girl"),
    ("boy", "boy"), ("bambino", "boy"), ("garçon", "boy"), ("garcon", "boy"), ("niño", "boy"),
    ("nino", "boy"), ("junge", "boy"),
)


def voice_category(folder_name):
    """Category of a voice-actor folder: narrator, female, male, girl, boy or other."""
    low = folder_name.lower()
    # Longest prefix first, so "female" is not read as "male" and "mann" not as "man".
    for prefix, category in sorted(VOICE_CATEGORY_PREFIXES, key=lambda p: -len(p[0])):
        if low.startswith(prefix):
            return category
    return "other"


# Titles that tell the sex of a character from the speaker label alone
# (used when the LLM gives no answer). Upper case, trailing space = whole word.
FEMALE_TITLES = (
    "MRS", "MS ", "MISS", "LADY", "AUNT", "MOTHER", "MOM", "GRANDMA", "QUEEN", "PRINCESS", "SISTER", "GIRL",
    "WOMAN", "NURSE",
    "SIGNORA", "SIG.RA", "SIGRA", "ZIA ", "MADRE", "MAMMA", "NONNA", "INFERMIERA", "PROFESSORESSA",
    "RAGAZZA", "DONNA", "SUORA", "REGINA", "PRINCIPESSA", "BAMBINA",
    "MADAME", "MME", "MADEMOISELLE", "MLLE", "TANTE", "MÈRE", "GRAND-MÈRE", "REINE", "FEMME", "FILLE",
    "SEÑORA", "SRA", "SEÑORITA", "SRTA", "DOÑA", "TÍA", "MAMÁ", "ABUELA", "REINA", "MUJER", "NIÑA",
    "FRAU ", "FRÄULEIN", "MUTTER", "MAMA ", "OMA ", "KÖNIGIN", "MÄDCHEN",
)
MALE_TITLES = (
    "MR ", "MR.", "SIR ", "LORD ", "UNCLE", "FATHER", "DAD", "GRANDPA", "KING ", "PRINCE ", "BROTHER", "BOY",
    "MAN ", "HUSBAND", "REVEREND",
    "SIGNOR ", "SIG. ", "ZIO ", "PADRE", "PAPÀ", "NONNO", "REVERENDO", "PROFESSORE", "RAGAZZO", "UOMO",
    "RE ", "PRINCIPE", "BAMBINO", "MARITO",
    "MONSIEUR", "M. ", "ONCLE", "PÈRE", "GRAND-PÈRE", "ROI ", "HOMME", "GARÇON",
    "SEÑOR ", "SR. ", "DON ", "TÍO", "PAPÁ", "ABUELO", "REY ", "HOMBRE", "NIÑO",
    "HERR ", "ONKEL", "VATER", "PAPA ", "OPA ", "KÖNIG", "JUNGE",
)

# Titles in front of a name: "UNCLE JOE" and "JOE" are the same person.
TITLE_PREFIXES = (
    "UNCLE", "AUNT", "GRANDPA", "GRANDMA", "MISTER", "MISSUS", "MR\\.?", "MRS\\.?", "MS\\.?", "MISS",
    "DR\\.?", "DOCTOR", "PROFESSOR", "PROF\\.?", "REVEREND", "FATHER", "MOTHER", "SIR", "LADY", "LORD",
    "ZIO", "ZIA", "NONNO", "NONNA", "SIGNORA", "SIGNORINA", "SIGNOR", "SIG\\.?RA", "SIG\\.?NA", "SIG\\.?",
    "DOTTOR", "DOTT\\.?", "PROFESSORESSA", "REVERENDO", "PADRE", "MADRE", "ZIETTA",
    "MONSIEUR", "MADAME", "MADEMOISELLE", "M\\.", "MME", "MLLE", "ONCLE", "TANTE", "DOCTEUR",
    "SEÑOR", "SEÑORA", "SEÑORITA", "SR\\.?", "SRA\\.?", "DON", "DOÑA", "TÍO", "TÍA", "DOCTORA",
    "HERR", "FRAU", "FRÄULEIN", "ONKEL", "TANTE",
)

# Small words skipped when looking for a character's name in the narration.
NAME_STOPWORDS = frozenset({
    "the", "of", "mr", "mrs", "miss", "uncle", "aunt", "sir", "lady",
    "il", "la", "lo", "le", "di", "del", "della", "zio", "zia", "sig", "ra", "signora", "signor",
    "de", "du", "des", "les", "monsieur", "madame", "oncle", "tante",
    "el", "los", "las", "señor", "señora", "don", "doña", "tío", "tía",
    "der", "die", "das", "von", "herr", "frau", "onkel",
})

# Generic labels an LLM sometimes writes instead of a character's name.
PLACEHOLDER_SPEAKERS = (
    "CHARACTER", "PROTAGONIST", "VOICE", "SPEAKER", "THE PROTAGONIST",
    "PERSONAGGIO", "PROTAGONISTA", "VOCE", "IL PROTAGONISTA",
    "PERSONNAGE", "PROTAGONISTE", "VOIX",
    "PERSONAJE", "VOZ", "EL PROTAGONISTA",
    "FIGUR", "PROTAGONIST", "STIMME", "SPRECHER",
)

# First words of chapter and section headings (for M4B chapter markers).
HEADING_WORDS = (
    "chapter", "part", "book", "volume", "prologue", "epilogue", "introduction", "conclusion", "act",
    "section", "preface", "foreword", "afterword", "interlude",
    "capitolo", "parte", "libro", "prologo", "epilogo", "introduzione", "conclusione", "atto",
    "sezione", "premessa", "prefazione", "postfazione",
    "chapitre", "partie", "livre", "prologue", "épilogue", "acte", "préface", "avant-propos",
    "capítulo", "prólogo", "epílogo", "introducción", "conclusión", "acto", "sección", "prefacio",
    "kapitel", "teil", "buch", "band", "prolog", "epilog", "einleitung", "schluss", "akt",
    "abschnitt", "vorwort", "nachwort",
)
