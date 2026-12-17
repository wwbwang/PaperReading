"""Cross-edition search facets inferred from text, separate from published keywords."""
import re

from scripts.paper_keywords import keyword_search_text

# Each rule names a facet, its Chinese label and explicit phrase variants.
AREAS = {
    "video-restoration": ("视频复原", "video restoration", "视频修复"),
    "vsr": ("视频超分辨率", "video super resolution", "video superresolution", "video upscaling", "视频超分"),
    "vfi": ("视频插帧", "video frame interpolation", "frame interpolation", "视频帧插值"),
    "video-denoise": ("视频去噪", "video denoising", "视频降噪"),
    "video-deblur": ("视频去模糊", "video deblurring"),
    "video-enhance": ("视频压缩增强", "compressed video enhancement", "video compression artifact removal"),
    "temporal": ("时序一致性", "temporal consistency", "temporally consistent"),
    "image-restoration": ("图像复原", "image restoration", "图像修复"),
    "sr": ("图像超分辨率", "image super resolution", "image superresolution", "single image super resolution", "图像超分", "sisr"),
    "denoise": ("图像去噪", "image denoising", "图像降噪"),
    "deblur": ("图像去模糊", "image deblurring"),
    "degradation": ("真实世界退化", "real world degradation", "real world degradations", "realistic degradations"),
    "all-in-one": ("一体化图像复原", "all in one image restoration", "unified image restoration"),
    "generation": ("图像与视频生成", "image generation", "video generation", "text to image", "text to video", "图像生成", "视频生成"),
    "editing": ("图像与视频编辑", "image editing", "video editing", "图像编辑", "视频编辑"),
    "quality": ("视觉质量评估", "image quality assessment", "video quality assessment", "iqa"),
    "compression": ("图像与视频压缩", "image compression", "video compression", "video coding", "image coding"),
    "3d": ("三维视觉", "3d vision", "3d reconstruction", "novel view synthesis", "gaussian splatting", "neural radiance fields"),
}
METHODS = {
    "diffusion": ("扩散模型", "diffusion", "diffusion models", "扩散"),
    "flow": ("流匹配", "flow matching", "rectified flow"),
    "gan": ("生成对抗网络", "gan", "gans", "generative adversarial network", "generative adversarial networks"),
    "ar": ("自回归", "autoregressive", "auto regressive"),
    "rl": ("强化学习", "reinforcement learning", "rl"),
    "distill": ("蒸馏", "distillation", "知识蒸馏"),
    "tto": ("测试时优化", "test time optimization", "test time optimisation"),
    "mllm": ("多模态大模型", "multimodal large language model", "multimodal large language models", "mllm", "mllms"),
}
PRESENTATIONS = ("Oral", "Highlight", "Spotlight", "Poster")
RULES = {**AREAS, **METHODS}
OPTIONS = {group: {key: values[0] for key, values in rules.items()}
           for group, rules in (("area", AREAS), ("method", METHODS))}
# Use word boundaries to avoid matching acronyms inside ordinary words.
ALIASES = {alias: key for key, aliases in RULES.items() for alias in aliases}
PHRASES = re.compile(r"\b(?:" + "|".join(sorted(ALIASES, key=len, reverse=True)) + r")\b")
TRANSLATIONS = {alias: terms[1] for terms in RULES.values()
                for alias in terms if not alias.isascii() and "与" not in terms[0]}
TRANSLATIONS.update({"视频生成": "video generation", "图像生成": "image generation", "图像编辑": "image editing",
                     "视频编辑": "video editing", "视频压缩": "video compression", "图像压缩": "image compression",
                     "视频质量评估": "video quality assessment", "图像质量评估": "image quality assessment",
                     "超分辨率": "super resolution", "超分": "super resolution", "去噪": "denoising",
                     "去模糊": "deblurring", "去雨": "deraining", "去雾": "dehazing", "低光增强": "low light enhancement"})
CHINESE = re.compile("|".join(sorted(TRANSLATIONS, key=len, reverse=True)))


def normalized_query(text):
    translated = CHINESE.sub(lambda match: " " + TRANSLATIONS[match[0]] + " ", text)
    return keyword_search_text(translated).replace("superresolution", "super resolution")


def classify(fields, directions, labels):
    tags = {ALIASES[match[0]] for field in fields for match in PHRASES.finditer(field)}
    text = " " + " ".join(fields) + " "
    if " video " in text and " vsr " in text and " speech recognition " not in text:
        tags.add("vsr")
    if " video " in text and " vfi " in text:
        tags.add("vfi")
    for medium, direction in zip(("video", "image"), directions):
        if direction:
            tags.add(medium + "-restoration")
            if direction in ALIASES:
                tags.add(ALIASES[direction])
    if tags.intersection(("vsr", "vfi", "video-denoise", "video-deblur", "video-enhance")):
        tags.add("video-restoration")
    if tags.intersection(("sr", "denoise", "deblur", "all-in-one")):
        tags.add("image-restoration")
    return tags.union(label for label in labels if label in PRESENTATIONS)

AREA_GROUPS = {
    "视频复原": ("video-restoration", "vsr", "vfi", "video-denoise", "video-deblur", "video-enhance"),
    "图像复原": ("image-restoration", "sr", "denoise", "deblur", "all-in-one"),
    "生成与编辑": ("generation", "editing"),
    "成像与视觉": ("quality", "compression", "3d", "degradation", "temporal"),
}
DECISIONS = {
    "accepted": {"Published", "Accepted", "Poster", "Spotlight", "Highlight", "Oral", "Award Candidate"},
    "active": {"Active"}, "rejected": {"Reject", "Desk Reject"}, "withdrawn": {"Withdraw"},
    "findings": {"Findings"},
}


def publication_tags(status, labels):
    for key, values in DECISIONS.items():
        if status in values:
            yield key
    if "Oral (SIGGRAPH Asia)" in labels and "Oral" not in labels:
        yield "Oral"
    if any(label.endswith(("Finalist", "Candidate")) for label in labels):
        yield "finalist"
    if any(is_award(label) for label in labels):
        yield "award"


def is_award(label):
    return not label.endswith(("Finalist", "Candidate")) and (
        label.startswith(("Best ", "Outstanding ", "Distinguished Paper", "Challenge Winner",
                          "Challenge Third Place", "Most Popular Demo", "Doctoral Consortium Best Poster"))
        or label.endswith((" Award", "Runner-Up")) or "Honorable Mention" in label)
