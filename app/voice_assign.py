"""Automatic casting of a voice actor's voices onto the characters of the script.

Two steps:

1. The LLM reads every character (a few of its lines and the narration around
   them) and says its sex, its age group, whether it is the first-person
   narrator, and whether the name is only another way of calling a character
   already in the list ("UNCLE J." = "JOSEPH"). Answers are cached in
   ``voice_assign_cache.json`` so a second run only asks about new names.

2. Plain code hands out the voices, so the result is predictable:
   - NARRATOR (and the first-person narrator, whose lines must sound like
     the narration) get the actor's Narrator voice;
   - in each pool (female, male, girl, boy: see languages.voice_category for
     the folder names) characters are ranked by number of lines: the first
     gets voice 1, the second voice 2, and so on;
   - once every voice of a pool is taken, each further character shares the
     voice whose holders appear least often in the same scenes as it, and
     among those the voice whose holders speak least (so a minor character
     rarely ends up sounding like a protagonist).
"""

import json
import os
import re
from collections import defaultdict

import languages
from utils import atomic_json_write, loads_llm_json, msg

NARRATOR_LABELS = frozenset({"NARRATOR", "NARRATORE", "NARRATION", "NARRATIVE", "NARRATEUR",
                             "NARRADOR", "ERZÄHLER"})
CACHE_NAME = "voice_assign_cache.json"

# Two characters "share a scene" when their lines are this close in the script.
SCENE_WINDOW = 25
LLM_BATCH = 8

_SEX_VALUES = {"F", "M", "X"}
_AGE_VALUES = {"child", "teen", "adult", "elderly"}
# Answers cached by older versions used Italian values and keys.
_LEGACY_AGES = {"bambino": "child", "ragazzo": "teen", "adulto": "adult", "anziano": "elderly"}

# Pools a character can draw from, best first (child voices fall back to
# female voices, as dubbing usually does).
_POOL_ORDER = {
    ("F", "child"): ["girl", "boy", "female", "male"],
    ("M", "child"): ["boy", "girl", "female", "male"],
    ("X", "child"): ["girl", "boy", "female", "male"],
    "F": ["female", "male"],
    "M": ["male", "female"],
    "X": ["male", "female"],
}

SYSTEM_PROMPT = (
    "You are an experienced dubbing director. You analyze the characters of a novel "
    "to give each one a voice. Answer only with valid JSON, with no other text."
)

USER_PROMPT = """The book is written in {language}. List of all the characters in the book, only to recognize nicknames and abbreviations (do NOT analyze them all):
{all_names}

Analyze ONLY these {count} characters: {batch_names}

{blocks}

For each of these {count} characters decide:
- "sex": "F", "M", or "X" for a group, a crowd, a sexless creature, or when it cannot be told
- "age": "child" (up to about 12), "teen", "adult" or "elderly"
- "same_as": the EXACT name of another character in the list if this name refers to the same person (nickname, abbreviation, title, translated name: "UNCLE J." and "JOSEPH", "LIZ" and "ELIZABETH"); otherwise null
- "reason": 3 to 10 words on what tells you

The safest clues are in the narration: grammatical agreement (gendered adjectives, participles and pronouns, in languages that have them), titles (aunt, madam, father, reverend), pronouns referring to the character.

Answer with a JSON object, one row per character, in the same order:
{{"characters": [
{{"name": "NAME", "sex": "F", "age": "adult", "same_as": null, "reason": "..."}}
]}}"""

NARRATOR_PROMPT = """Here are some passages of the book (written in {language}). NARRATOR lines are the narration, the others are dialogue lines with the name of the speaker.

{excerpts}

Main characters (name: lines): {top_names}

Is the narration in the first person ("I", "me", "my")? If so, which of these characters is the narrator who says "I"? Look at how the other characters address him or her in the nearby dialogue.
Answer only with JSON: {{"first_person": true, "narrator": "EXACT NAME from the list, or null", "reason": "a few words"}}"""


# ── script statistics ─────────────────────────────────────────────

def _speaker(entry):
    return (entry.get("speaker") or entry.get("type") or "").strip()


def _clip(text, limit):
    text = re.sub(r"\s+", " ", (text or "").strip())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def script_stats(script):
    """Lines, words and positions of every non-narrator speaker."""
    stats = {}
    for i, entry in enumerate(script):
        name = _speaker(entry)
        if not name:
            continue
        s = stats.setdefault(name, {"lines": 0, "words": 0, "indices": []})
        s["lines"] += 1
        s["words"] += len((entry.get("text") or "").split())
        s["indices"].append(i)
    return stats


def scene_overlap(script, window=SCENE_WINDOW):
    """overlap[a][b]: how many lines of a or b have the other one within `window` entries."""
    speakers = [_speaker(e) for e in script]
    overlap = defaultdict(lambda: defaultdict(int))
    for i, a in enumerate(speakers):
        if not a or a.upper() in NARRATOR_LABELS:
            continue
        near = set(speakers[max(0, i - window): i + window + 1])
        for b in near:
            if b and b != a and b.upper() not in NARRATOR_LABELS:
                overlap[a][b] += 1
                overlap[b][a] += 1
    return overlap


def _name_tokens(name):
    """Words of a speaker name worth looking for in the narration ("UNCLE JOHN SMITH" -> john, smith)."""
    return [w for w in re.findall(r"[^\W\d_]+", name.lower())
            if len(w) >= 3 and w not in languages.NAME_STOPWORDS]


def _character_block(script, name, info):
    """Prompt block: a few lines of the character and the narration around them.

    Narration lines that name the character come first: they carry the
    grammatical gender (Italian "disse Anna, irritata") the LLM needs most.
    """
    indices = info["indices"]
    own = []
    picks = indices[:2] + sorted(indices, key=lambda i: -len(script[i].get("text") or ""))[:3]
    for i in picks:
        text = _clip(script[i].get("text"), 160)
        if text and text not in own:
            own.append(text)
    tokens = _name_tokens(name)
    named, plain = [], []
    for i in indices[:60]:
        for j in range(i - 2, i + 3):
            if j == i or not (0 <= j < len(script)) or _speaker(script[j]).upper() not in NARRATOR_LABELS:
                continue
            text = _clip(script[j].get("text"), 220)
            low = text.lower()
            if not text or text in named or text in plain:
                continue
            (named if tokens and any(re.search(r"\b" + re.escape(t) + r"\b", low) for t in tokens) else plain).append(text)
        if len(named) >= 4:
            break
    narration = (named + plain)[:5]
    lines = [f"### {name} ({info['lines']} lines)"]
    lines += [f"- says: \"{t}\"" for t in own[:4]]
    lines += [f"- nearby narration: \"{t}\"" for t in narration]
    return "\n".join(lines)


# ── LLM analysis ──────────────────────────────────────────────────

def _extract_json(text):
    if not text:
        return None
    text = re.sub(r"^```(?:json)?|```$", "", text.strip(), flags=re.M).strip()
    start = text.find("{")
    end = text.rfind("}")
    if start == -1 or end <= start:
        return None
    try:
        return loads_llm_json(text[start: end + 1])
    except (json.JSONDecodeError, ValueError):
        return None


def _extract_items(text):
    """Every flat {...} object of the reply, even when the whole reply is cut short."""
    data = _extract_json(text)
    for key in ("characters", "personaggi"):
        if isinstance(data, dict) and isinstance(data.get(key), list):
            return [i for i in data[key] if isinstance(i, dict)]
    items = []
    for m in re.finditer(r"\{[^{}]*\}", text or ""):
        try:
            obj = loads_llm_json(m.group(0))
        except (json.JSONDecodeError, ValueError):
            continue
        if isinstance(obj, dict) and (obj.get("name") or obj.get("nome")):
            items.append(obj)
    return items


def _name_key(name):
    return re.sub(r"[^A-Z0-9]", "", (name or "").upper())


def _guess_without_llm(name):
    """Fallback when the LLM gives no usable answer: titles in the name, else unknown."""
    up = name.upper() + " "
    if any(w in up for w in languages.FEMALE_TITLES):
        return "F", msg("female title in the name")
    if any(w in up for w in languages.MALE_TITLES):
        return "M", msg("male title in the name")
    return "X", msg("the LLM did not answer: sex unknown")


def normalize_age(value):
    """English age group, also for answers cached by older (Italian) versions."""
    age = str(value or "").strip().lower()
    age = _LEGACY_AGES.get(age, age)
    return age if age in _AGE_VALUES else "adult"


def _normalize_answer(raw, allowed_names):
    sex = str(raw.get("sex") or raw.get("sesso") or "").strip().upper()[:1]
    sex = sex if sex in _SEX_VALUES else "X"
    age = normalize_age(raw.get("age") or raw.get("eta") or raw.get("età"))
    same = raw.get("same_as") or raw.get("stessa_persona_di")
    same_name = None
    if isinstance(same, str) and same.strip():
        by_key = {_name_key(n): n for n in allowed_names}
        same_name = by_key.get(_name_key(same))
    return {
        "sex": sex,
        "age": age,
        "narrator_self": False,
        "same_as": same_name,
        "llm_reason": _clip(str(raw.get("reason") or raw.get("motivo") or ""), 120),
        "source": "llm",
    }


def analyze_characters(script, stats, names, client, model_name, log, cancel=lambda: False, language=None):
    """Ask the LLM about `names` in small batches. Returns name -> analysis."""
    all_names = ", ".join(
        f"{n}: {stats[n]['lines']}" for n in sorted(stats, key=lambda n: -stats[n]["lines"])
        if n.upper() not in NARRATOR_LABELS)
    allowed = [n for n in stats if n.upper() not in NARRATOR_LABELS]
    results = {}
    batches = [names[i: i + LLM_BATCH] for i in range(0, len(names), LLM_BATCH)]
    for b, batch in enumerate(batches, 1):
        if cancel():
            break
        log(f"LLM: analyzing characters {b}/{len(batches)} ({', '.join(batch)})")
        blocks = "\n\n".join(_character_block(script, n, stats[n]) for n in batch)
        prompt = USER_PROMPT.format(all_names=all_names, blocks=blocks, count=len(batch),
                                    batch_names=", ".join(batch),
                                    language=languages.language_name(language))
        answers = {}
        for attempt in range(2):
            try:
                response = client.chat.completions.create(
                    model=model_name,
                    messages=[{"role": "system", "content": SYSTEM_PROMPT},
                              {"role": "user", "content": prompt}],
                    temperature=0.2,
                    max_tokens=400 + 120 * len(batch),
                )
                items = _extract_items(response.choices[0].message.content or "")
            except Exception as e:  # network / server errors: retry once, then fall back
                log(f"  LLM error: {e}")
                items = []
            by_key = {_name_key(n): n for n in batch}
            for item in items:
                key = _name_key(item.get("name") or item.get("nome"))
                if key in by_key:
                    answers[by_key[key]] = _normalize_answer(item, allowed)
            if len(answers) == len(batch):
                break
            if attempt == 0:
                log(f"  incomplete answer ({len(answers)}/{len(batch)}), retrying")
        for n in batch:
            if n in answers:
                a = answers[n]
                if a["same_as"] == n:
                    a["same_as"] = None
                results[n] = a
            else:
                sex, why = _guess_without_llm(n)
                results[n] = {"sex": sex, "age": "adult", "narrator_self": False, "same_as": None,
                              "llm_reason": why, "source": "fallback"}
                log(f"  {n}: no answer from the LLM, using: {why['msg']}")
    return results


def _first_person_re(language):
    words = languages.first_person_words(language)
    pattern = r"\b(?i:" + "|".join(re.escape(w) for w in words if w != "i") + r")\b"
    if "i" in words:
        # English "I" only in upper case: lower-case "i" is an article in Italian.
        pattern += r"|\bI\b"
    return re.compile(pattern)


def _narration_excerpts(script, count=3, size=24, language=None):
    """Stretches of script where first-person narration sits next to dialogue."""
    first_person = _first_person_re(language)
    scores = []
    for i in range(0, max(1, len(script) - size), size // 2):
        part = script[i: i + size]
        nar = [e for e in part if _speaker(e).upper() in NARRATOR_LABELS]
        talk = {_speaker(e) for e in part if _speaker(e).upper() not in NARRATOR_LABELS}
        fp = sum(len(first_person.findall(e.get("text") or "")) for e in nar)
        if nar and len(talk) >= 2:
            scores.append((fp, i))
    picks = []
    for _, i in sorted(scores, reverse=True):
        if all(abs(i - j) >= size * 4 for j in picks):
            picks.append(i)
        if len(picks) == count:
            break
    blocks = []
    for i in sorted(picks):
        blocks.append("\n".join(f"{_speaker(e)}: {_clip(e.get('text'), 200)}" for e in script[i: i + size]))
    return blocks


def find_first_person_narrator(script, stats, client, model_name, log, language=None):
    """Ask the LLM which character says "I" in the narration. Returns a name or None."""
    top = [n for n in sorted(stats, key=lambda n: -stats[n]["lines"]) if n.upper() not in NARRATOR_LABELS][:12]
    excerpts = _narration_excerpts(script, language=language)
    if not excerpts or not top:
        return None
    prompt = NARRATOR_PROMPT.format(excerpts="\n\n---\n\n".join(excerpts),
                                    top_names=", ".join(f"{n}: {stats[n]['lines']}" for n in top),
                                    language=languages.language_name(language))
    log("LLM: who tells the story?")
    try:
        response = client.chat.completions.create(
            model=model_name,
            messages=[{"role": "system", "content": SYSTEM_PROMPT}, {"role": "user", "content": prompt}],
            temperature=0.1, max_tokens=200)
        data = _extract_json(response.choices[0].message.content or "") or {}
    except Exception as e:
        log(f"  LLM error: {e}")
        return None
    by_key = {_name_key(n): n for n in top}
    name = by_key.get(_name_key(str(data.get("narrator") or data.get("narratore") or "")))
    first_person = data.get("first_person", data.get("prima_persona"))
    if first_person and name:
        reason = _clip(str(data.get("reason") or data.get("motivo") or ""), 80)
        log(f"  first-person narration: told by {name} ({reason})")
        return name
    log("  narration not in the first person (or narrator not recognized)")
    return None


def load_cache(root):
    path = os.path.join(root, CACHE_NAME)
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            return data if isinstance(data, dict) else {}
        except (json.JSONDecodeError, ValueError, OSError):
            return {}
    return {}


def save_cache(root, cache):
    atomic_json_write(cache, os.path.join(root, CACHE_NAME))


# ── assignment ────────────────────────────────────────────────────

def _voice_sort_key(name):
    m = re.search(r"(\d+)\s*$", name)
    return (int(m.group(1)) if m else 0, name.lower())


# Longest titles first, so "SIGNORA" is not cut as "SIGNOR" + "A".
_TITLE_PREFIX = re.compile(
    r"^(" + "|".join(sorted(languages.TITLE_PREFIXES, key=len, reverse=True)) + r")\s+")


def _alias_groups(stats, analysis, user_aliases):
    """canonical name for every speaker: the user's alias_of first, then the LLM's."""
    names = [n for n in stats if n.upper() not in NARRATOR_LABELS]
    by_bare = {_name_key(n): n for n in names}
    parent = {}
    for n in names:
        target = user_aliases.get(n)
        bare = _TITLE_PREFIX.sub("", n.upper()).strip()
        if target in stats and target != n and target.upper() not in NARRATOR_LABELS:
            parent[n] = target
        elif analysis.get(n, {}).get("same_as") in stats:
            parent[n] = analysis[n]["same_as"]
        elif bare and bare != n.upper() and by_bare.get(_name_key(bare)) not in (None, n):
            # "UNCLE JOE" and "JOE": same person with a title in front.
            parent[n] = by_bare[_name_key(bare)]

    def root(n):
        seen = set()
        while n in parent and n not in seen:
            seen.add(n)
            n = parent[n]
        return n

    groups = defaultdict(list)
    for n in names:
        groups[root(n)].append(n)
    # The member who speaks most names the group (aliases point at it).
    canonical = {}
    for members in groups.values():
        head = max(members, key=lambda m: (stats[m]["lines"], stats[m]["words"]))
        for m in members:
            canonical[m] = head
    return canonical


def plan_voices(stats, analysis, overlap, actor_voices, user_aliases):
    """Return {speaker: {...proposal...}} for every speaker of the script."""
    pools = defaultdict(list)
    for v in actor_voices:
        if v.get("ref_audio"):
            pools[v["category"]].append(v["name"])
    for cat in pools:
        pools[cat].sort(key=_voice_sort_key)

    canonical = _alias_groups(stats, analysis, user_aliases)
    groups = defaultdict(list)
    for member, head in canonical.items():
        groups[head].append(member)

    def group_lines(head):
        return sum(stats[m]["lines"] for m in groups[head])

    def group_words(head):
        return sum(stats[m]["words"] for m in groups[head])

    def group_info(head):
        # The head's answer, unless it is the fallback and a member got a real one.
        infos = [analysis.get(m) for m in [head] + groups[head] if analysis.get(m)]
        real = [i for i in infos if i.get("source") == "llm"]
        return (real or infos or [{"sex": "X", "age": "adult", "narrator_self": False}])[0]

    heads = sorted(groups, key=lambda h: (-group_lines(h), -group_words(h), h))
    plan = {}

    # Narrator and first-person narrator.
    narrator_voice = pools.get("narrator", [None])[0]
    self_narrator = next((h for h in heads if any(analysis.get(m, {}).get("narrator_self") for m in groups[h])), None)
    for name in stats:
        if name.upper() in NARRATOR_LABELS:
            plan[name] = {"voice": narrator_voice, "pool": "narrator",
                          "reason": msg("narrator voice") if narrator_voice
                          else msg("the voice actor has no Narrator voice")}

    assigned = {}  # head -> voice
    holders = defaultdict(list)  # voice -> heads
    if self_narrator and narrator_voice:
        assigned[self_narrator] = narrator_voice
        holders[narrator_voice].append(self_narrator)

    # Rank each pool by lines.
    by_pool = defaultdict(list)
    pool_of = {}
    for h in heads:
        if h in assigned:
            continue
        info = group_info(h)
        sex = info.get("sex", "X")
        order = _POOL_ORDER.get((sex, "child")) if normalize_age(info.get("age")) == "child" else None
        order = order or _POOL_ORDER.get(sex, _POOL_ORDER["X"])
        pool = next((p for p in order if pools.get(p)), None)
        if pool is None:
            pool = "narrator" if pools.get("narrator") else None
        pool_of[h] = pool
        if pool:
            by_pool[pool].append(h)

    reasons = {}
    for pool, members in by_pool.items():
        voices = pools[pool]
        for rank, h in enumerate(members):
            if rank < len(voices):
                v = voices[rank]
                reasons[h] = msg("#{rank} {pool} character by lines ({lines}): own voice",
                                 rank=rank + 1, pool=pool, lines=group_lines(h))
            else:
                def cost(v):
                    clash = sum(overlap.get(m, {}).get(o, 0) for o in holders[v] for m in groups[h])
                    weight = sum(group_lines(o) for o in holders[v])
                    return (clash, weight, _voice_sort_key(v))
                v = min(voices, key=cost)
                clash = cost(v)[0]
                others = ", ".join(holders[v][:3]) + ("…" if len(holders[v]) > 3 else "")
                if clash == 0:
                    reasons[h] = msg("minor ({lines} lines): shares with {others}, never in the same scenes",
                                     lines=group_lines(h), others=others)
                else:
                    reasons[h] = msg("minor ({lines} lines): shares with {others}, close only {clash} times, "
                                     "the fewest possible", lines=group_lines(h), others=others, clash=clash)
            assigned[h] = v
            holders[v].append(h)

    for h in heads:
        info = group_info(h)
        if h == self_narrator and h in assigned:
            reason = msg("tells the story in the first person: same voice as the narrator")
        elif h in reasons:
            reason = reasons[h]
        else:
            reason = msg("no suitable voice for this voice actor")
        for m in groups[h]:
            entry = {
                "voice": assigned.get(h),
                "pool": pool_of.get(h, "narrator" if h == self_narrator else None),
                "reason": reason if m == h else msg("same person as {name}", name=h),
                "alias_of": None if m == h else h,
            }
            plan[m] = entry
    return plan


def build_proposal(script, analysis, actor, actor_voices, user_aliases, current_config):
    stats = script_stats(script)
    overlap = scene_overlap(script)
    plan = plan_voices(stats, analysis, overlap, actor_voices, user_aliases)
    rows = []
    for name, s in stats.items():
        p = plan.get(name, {})
        info = analysis.get(name, {})
        cur = current_config.get(name) or {}
        current = None
        if cur.get("actor") and cur.get("actor_voice"):
            current = f"{cur['actor']} / {cur['actor_voice']}"
        elif cur.get("type"):
            current = cur.get("type")
        rows.append({
            "name": name,
            "lines": s["lines"],
            "words": s["words"],
            "narrator": name.upper() in NARRATOR_LABELS,
            "sex": info.get("sex"),
            "age": normalize_age(info.get("age")) if info.get("age") else None,
            "narrator_self": bool(info.get("narrator_self")),
            "llm_reason": info.get("llm_reason", ""),
            "llm_source": info.get("source"),
            "voice": p.get("voice"),
            "alias_of": p.get("alias_of"),
            "reason": p.get("reason", ""),
            "current": current,
            "current_alias": cur.get("alias_of"),
        })
    rows.sort(key=lambda r: (not r["narrator"], -r["lines"], r["name"]))
    return {"actor": actor, "rows": rows,
            "voices": [v["name"] for v in actor_voices if v.get("ref_audio")]}
