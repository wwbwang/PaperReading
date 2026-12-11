"""Optional, explicit child directions for restoration searches in the chosen fields."""
import json
import re
from pathlib import Path

from scripts.paper_keywords import keyword_search_text

PARENTS = json.loads((Path(__file__).resolve().parents[1] /
                      "web/src/content/dashboard/restoration-topics.json").read_text())
CHILDREN = (
    ("超分辨率", ("super resolution", "superresolution", "upscaling", "upscale", "upscaler", "upscalers"), ("超分辨率", "超分")),
    ("去噪", ("denoising", "noise removal"), ("去噪", "降噪")),
    ("去模糊", ("deblurring", "debluring", "blur removal"), ("去模糊",)),
    ("去压缩伪影", ("deblocking", "compression artifact removal", "compression artifact reduction",
                  "decompression artifact reduction"), ("去压缩伪影", "去块效应")),
    ("去雨", ("deraining", "rain removal"), ("去雨",)),
    ("去雾", ("dehazing", "haze removal"), ("去雾",)),
    ("低光增强", ("low light enhancement", "low light restoration"), ("低光增强", "低照度增强")),
    ("补全", ("inpainting", "hole filling"), ("补全",)),
)
ENGLISH_TASKS = tuple(task for _, english, _ in CHILDREN for task in english)
CHINESE_TASKS = tuple(task for _, _, chinese in CHILDREN for task in chinese)


def direction_pattern(parent):
    medium, cn = parent["medium"], parent["chinese"]
    task_modifier = r"(?:(?:motion|blind|real world|spatial|temporal|frames?) ){0,2}"
    media_modifier = (r"(?:(?:real world|(?:extreme )?low (?:light|quality|resolution)|"
                      r"(?:ultra )?hd|4k|compressed|blurry|noisy|stereo|single|natural) ){0,3}")
    other_task = r"(?! (?:generation|synthesis|diffusion|tracking|recognition|anomaly detection)\b)"
    joint_task = r"(?:enhancement(?: (?:and )?frame interpolation)?|frame interpolation) and "
    expressions = []
    for i, (label, english, chinese) in enumerate(CHILDREN):
        task = "|".join(map(re.escape, english))
        translation = "|".join(map(re.escape, chinese))
        phrases = (rf"\b{medium}s? (?:{task_modifier}|{joint_task})(?:{task})\b",
                   rf"\b(?:{task}) (?:of |for |on )?(?:an? |the )?{media_modifier}{medium}s?\b{other_task}",
                   rf"{cn}(?:{translation})")
        if label == "去压缩伪影":
            phrases += (
                rf"\bcompressed {medium}s? (?:quality )?enhancement\b{other_task}",
                rf"\b(?:removal|reduction|suppression) of {medium}s? compression artifacts?\b",
            )
        if label == "低光增强":
            phrases += (rf"\blow (?:light|illumination) {medium}s? (?:enhancement|restoration)\b",
                        rf"\benhancement of (?:an? |the )?low (?:light|illumination) {medium}s?\b{other_task}")
        expressions.append(f"(?P<c{i}>" + "|".join(phrases) + ")")
    return re.compile("|".join(expressions))


PATTERNS = {p["medium"]: direction_pattern(p) for p in PARENTS}
TASK_STARTS = sorted({task.split()[0] for task in ENGLISH_TASKS} |
                     {"compressed", "enhancement", "low", "reduction", "removal", "suppression"})
STARTS = {p["medium"]: re.compile(r"\b(?:" + p["medium"] + r"s?|" + "|".join(TASK_STARTS)
                                + r")\b|" + p["chinese"]) for p in PARENTS}


def expand_parent(query):
    tokens = set(keyword_search_text(query).split())
    for parent in PARENTS:
        for alias in parent["parents"]:
            words = set(alias.split())
            if words <= tokens:
                return parent, sorted(tokens - words)
    return None, []


def expansion_candidates(parent):
    """Return substrings that cover literal aliases and all recognized child phrases."""
    prefix = parent["chinese"]
    chinese_aliases = {alias[:3] for alias in parent["parents"] if alias.startswith(prefix)}
    chinese_directions = {prefix + task[0] for task in CHINESE_TASKS}
    return (parent["medium"], *sorted(chinese_aliases | chinese_directions))


def matches_parent(parent, fields):
    return any(all(any(word in field for field in fields) for word in alias.split())
               for alias in parent["parents"])


def matched_direction(parent, fields, *, include_phrase=False):
    medium, chinese = parent["medium"], parent["chinese"]
    pattern = PATTERNS[medium]
    for field in fields:
        if not ((medium in field and (any(task in field for task in ENGLISH_TASKS)
                                     or "low light" in field or "low illumination" in field
                                     or "compressed" in field or "compression artifact" in field))
                or (chinese in field and any(task in field for task in CHINESE_TASKS))):
            continue
        # The full pattern only starts at a medium or the first word of a task.
        # Trying those positions avoids backtracking at every word in a long abstract.
        for start in STARTS[medium].finditer(field):
            match = pattern.match(field, start.start())
            if match:
                label = chinese + CHILDREN[int(match.lastgroup[1:])][0]
                return (label, match.group()) if include_phrase else label
    return None
