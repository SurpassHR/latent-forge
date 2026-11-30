"""Dataset schemes: the semantics that sit beside a training-base preset.

A base preset answers *how many pixels* (resolution and buckets). A scheme
answers *what the LoRA should learn*:

* which caption policy to use (identity omitted, style omitted, place omitted),
* whether a trigger word is meaningful,
* how many images make a useful set,
* how to scale steps, and what rank to start from,
* what preflight should warn about.

The vocabulary is intentionally close to LoRA Dataset Studio's
character/style/concept split, but adapted to this repository's kohya and
Fizgig pipeline. Anime and live-action characters are separate because their
captions protect different constants: a drawn character's medium, hair, eyes
and signature outfit versus a real person's face, hair, skin and body.

Link the docs cite: https://github.com/perfectgf/lora-dataset-studio
"""

from __future__ import annotations

import math
import re

from dataclasses import asdict, dataclass


@dataclass(frozen=True)
class DatasetScheme:
    id: str
    label: str
    english_label: str
    description: str
    trigger_policy: str  # required | optional | none
    trigger_hint: str
    images_min: int
    images_target: int
    images_max: int
    steps_mode: str  # linear | sqrt
    steps_per_image: float
    steps_min: int
    steps_max: int
    checkpoint_every: int
    rank: int
    alpha: int
    rank_hint: str
    caption_prompt: str
    caption_prompt_booru: str = ""

    def as_dict(self) -> dict:
        data = asdict(self)
        data.pop("caption_prompt", None)
        data.pop("caption_prompt_booru", None)
        data["uses_trigger"] = self.trigger_policy != "none"
        data["images"] = {
            "min": self.images_min,
            "target": self.images_target,
            "max": self.images_max,
        }
        data["steps"] = {
            "mode": self.steps_mode,
            "per_image": self.steps_per_image,
            "min": self.steps_min,
            "max": self.steps_max,
            "checkpoint_every": self.checkpoint_every,
        }
        data["training"] = {
            "rank": self.rank,
            "alpha": self.alpha,
            "hint": self.rank_hint,
        }
        return data


_CHARACTER_COMMON = (
    "Caption Type: Straightforward.\n\n"
    "This image belongs to a CHARACTER LoRA set. The character's identity is "
    "identified only by the trigger word and must NEVER appear in the caption. "
    "Do not name or describe the face, eyes, hair, skin, age, gender, body build, "
    "ethnicity, or any permanent distinguishing mark. Do not describe an outfit "
    "or accessory that clearly belongs to the character's signature look; describe "
    "clothing only when it is plainly a different outfit.\n\n"
    "Describe what changes from image to image: pose and body position, expression "
    "and gaze, camera angle, framing, setting, objects, and lighting. Never "
    "transcribe watermarks, URLs, signatures or burned-in text.\n\n"
    "Output ONE compact paragraph of natural-language prose. No preamble, no "
    "quotes, no lists, no commentary."
)

_ANIME_PROMPT = (
    _CHARACTER_COMMON
    + " The set is illustrated: do not call the image anime, manga, a drawing, "
      "an illustration, a render or any other medium; state only the visible "
      "content."
)

_REAL_PROMPT = (
    _CHARACTER_COMMON
    + " The set is photographic: do not describe the camera, lens, film stock, "
      "photographic style or post-processing; state only the visible content."
)

_STYLE_PROMPT = (
    "Caption Type: Straightforward.\n\n"
    "This image belongs to a STYLE LoRA set: every image shares the same artistic "
    "treatment, and that treatment must be learned by omission. NEVER describe the "
    "medium, technique, rendering, linework, brushwork, texture, film grain, "
    "overall palette or colour grading, lighting treatment, or art movement.\n\n"
    "Describe only the content, as if the image were a plain record of the scene: "
    "the subjects and their appearance, pose and expression, clothing and its "
    "colours, objects, the setting, framing, and time of day. Never transcribe "
    "watermarks, URLs, signatures or burned-in text.\n\n"
    "Output ONE compact paragraph of natural-language prose. No preamble, no "
    "quotes, no lists, no commentary."
)

_STYLE_BOORU = (
    "Caption Type: Booru tag list.\n\n"
    "This image belongs to a STYLE LoRA set. The shared artistic treatment must "
    "NEVER be tagged: no medium, technique, rendering, palette, linework, texture "
    "or art-movement tags. Tag only the visible content: subject count and type, "
    "appearance, pose, expression, clothing, objects, setting, framing.\n\n"
    "Output one line of comma-separated lowercase booru tags with underscores for "
    "spaces. No preamble, no commentary."
)

_SCENERY_PROMPT = (
    "Caption Type: Straightforward.\n\n"
    "This image belongs to a SCENE or PLACE LoRA set. The recurring place, "
    "landmark, landscape signature or fixed composition is identified by the "
    "trigger word and must NEVER appear in the caption: do not name the location, "
    "landmark, building, mountain or signature view.\n\n"
    "Describe what varies: weather, season, time of day, camera position and "
    "framing, foreground and background objects, people if present, and the "
    "direction and quality of light. Do not describe an art style or photographic "
    "treatment. Never transcribe watermarks, URLs or burned-in text.\n\n"
    "Output ONE compact paragraph of natural-language prose. No preamble, no "
    "quotes, no lists, no commentary."
)


SCHEMES: dict[str, DatasetScheme] = {
    "anime_character": DatasetScheme(
        id="anime_character",
        label="动漫角色",
        english_label="Anime character",
        description="把角色的脸、发型、眼睛与标志性造型绑定到触发词；背景、镜头和动作尽量变化。",
        trigger_policy="required",
        trigger_hint="必填；每条 caption 以触发词开头，画面里不重复描述固定身份。",
        images_min=12,
        images_target=25,
        images_max=50,
        steps_mode="linear",
        steps_per_image=120,
        steps_min=1500,
        steps_max=3500,
        checkpoint_every=250,
        rank=32,
        alpha=32,
        rank_hint="角色身份通常从 32/32 起步；只在身份难学且图足够多时升到 48–64。",
        caption_prompt=_ANIME_PROMPT,
    ),
    "real_person": DatasetScheme(
        id="real_person",
        label="真人角色",
        english_label="Real person",
        description="保护真人脸、发、肤与体型；caption 只描述会变化的表情、姿势、服装、场景和光线。",
        trigger_policy="required",
        trigger_hint="必填；只训练本人授权素材，每条 caption 不重复描述固定外貌。",
        images_min=15,
        images_target=30,
        images_max=60,
        steps_mode="linear",
        steps_per_image=120,
        steps_min=1500,
        steps_max=3500,
        checkpoint_every=250,
        rank=32,
        alpha=32,
        rank_hint="真人 LoRA 先保身份、再保灵活性；先看 250 步一档的早期 checkpoint。",
        caption_prompt=_REAL_PROMPT,
    ),
    "style": DatasetScheme(
        id="style",
        label="画风 / 风格",
        english_label="Style",
        description="训练常驻的画风、材质或渲染语言；caption 只写内容，绝不写媒介、笔触和调色。",
        trigger_policy="none",
        trigger_hint="不需要触发词；风格挂载后常驻，用 LoRA 权重控制浓淡。",
        images_min=20,
        images_target=50,
        images_max=120,
        steps_mode="linear",
        steps_per_image=50,
        steps_min=1500,
        steps_max=3000,
        checkpoint_every=250,
        rank=16,
        alpha=16,
        rank_hint="风格常从较小的 rank（16–32）起步；图少时高 rank 容易背图。",
        caption_prompt=_STYLE_PROMPT,
        caption_prompt_booru=_STYLE_BOORU,
    ),
    "scenery": DatasetScheme(
        id="scenery",
        label="景色 / 场景",
        english_label="Scenery",
        description="训练固定地点、地貌或场景语汇；caption 省略地点本身，只写天气、时间、机位与光线。",
        trigger_policy="required",
        trigger_hint="必填；用触发词代表地点或场景，caption 不重复地点名。",
        images_min=20,
        images_target=40,
        images_max=100,
        steps_mode="linear",
        steps_per_image=100,
        steps_min=1500,
        steps_max=3000,
        checkpoint_every=250,
        rank=24,
        alpha=24,
        rank_hint="场景比单张人像需要更多构图覆盖；先用 24/24，再看是否欠拟合。",
        caption_prompt=_SCENERY_PROMPT,
    ),
}

#: Existing datasets predate schemes. They should keep the old generic caption
#: prompt and trigger behaviour unless a scheme is explicitly recorded.
DEFAULT_SCHEME = "anime_character"

ALIASES = {
    "anime": "anime_character",
    "anime-character": "anime_character",
    "character": "anime_character",
    "real": "real_person",
    "real-person": "real_person",
    "person": "real_person",
    "landscape": "scenery",
    "scene": "scenery",
    "art_style": "style",
    "art-style": "style",
}


def _key(value: str | None) -> str:
    key = (value or "").strip().lower().replace(" ", "_")
    return ALIASES.get(key, key)


def get(scheme_id: str | None) -> DatasetScheme | None:
    """The scheme for an explicit, known id; None means legacy, no scheme."""
    return SCHEMES.get(_key(scheme_id))


def is_known(scheme_id: str | None) -> bool:
    return _key(scheme_id) in SCHEMES


def resolve(scheme_id: str | None) -> DatasetScheme:
    return SCHEMES.get(_key(scheme_id), SCHEMES[DEFAULT_SCHEME])


def normalize(scheme_id: str | None) -> str:
    """Canonical stored id. Blank stays blank so legacy data remains legacy."""
    key = _key(scheme_id)
    if not key:
        return ""
    return key if key in SCHEMES else DEFAULT_SCHEME


def scheme_list() -> list[dict]:
    return [scheme.as_dict() for scheme in SCHEMES.values()]


def uses_trigger(scheme_id: str | None) -> bool:
    scheme = get(scheme_id)
    return True if scheme is None else scheme.trigger_policy != "none"


def effective_trigger(scheme_id: str | None, trigger: str | None) -> str:
    """The trigger written into training captions for this scheme."""
    value = (trigger or "").strip()
    return value if uses_trigger(scheme_id) else ""


def caption_prompt_for(scheme_id: str | None, mode: str = "long") -> str:
    """Scheme-specific VLM prompt, or an empty string for legacy captioning."""
    scheme = get(scheme_id)
    if scheme is None:
        return ""
    if mode == "booru" and scheme.caption_prompt_booru:
        return scheme.caption_prompt_booru
    return scheme.caption_prompt


def recommended_steps(scheme_id: str | None, images: int) -> dict:
    """Scheme-aware step target and the arithmetic behind it."""
    scheme = resolve(scheme_id)
    n = max(0, int(images or 0))
    denominator = max(1, n)
    if scheme.steps_mode == "sqrt":
        raw = 475 * math.sqrt(denominator)
        rationale = f"{scheme.label}：475·√{n}"
    else:
        raw = n * scheme.steps_per_image
        rationale = f"{scheme.label}：{scheme.steps_per_image:g} 步/张 × {n} 张"
    steps = int(round(raw, -2))
    steps = max(scheme.steps_min, min(scheme.steps_max, steps))
    return {
        "steps": steps,
        "images": n,
        "per_image": None if scheme.steps_mode == "sqrt" else scheme.steps_per_image,
        "min": scheme.steps_min,
        "max": scheme.steps_max,
        "checkpoint_every": scheme.checkpoint_every,
        "rationale": f"{rationale}，夹到 {scheme.steps_min}–{scheme.steps_max} 步",
    }


_IDENTITY_TERMS = (
    "hair", "haired", "eyes", "eyed", "skin", "face", "facial", "nose",
    "lips", "mouth", "eyebrows", "eyebrow", "jawline", "freckles", "beard",
    "moustache", "mustache", "bald", "blonde", "brunette", "redhead",
    "长发", "短发", "金发", "银发", "头发", "眼睛", "瞳孔", "皮肤", "脸型",
    "眉毛", "鼻子", "嘴唇", "下巴", "雀斑", "胡须",
)

_STYLE_TERMS = (
    "anime", "manga", "illustration", "illustrated", "drawing", "draw",
    "painting", "painted", "watercolor", "watercolour", "oil on canvas",
    "sketch", "sketched", "lineart", "line art", "cel shading", "cel-shaded",
    "3d render", "3d-render", "cgi", "render", "rendered", "pixel art",
    "pixel-art", "photorealistic", "photoreal", "cartoon", "comic",
    "art style", "artwork", "brushwork", "brush strokes", "brushstrokes",
    "film grain", "color grading", "colour grading", "monochrome", "sepia",
    "动漫", "漫画", "插画", "绘画", "水彩", "油画", "素描", "线稿", "赛璐璐",
    "渲染", "画风", "笔触", "颗粒", "调色",
)


def _leaks(caption: str, terms: tuple[str, ...]) -> list[str]:
    low = (caption or "").casefold()
    hits = []
    for term in terms:
        needle = term.casefold()
        if any(ord(char) > 127 for char in needle):
            if needle in low:
                hits.append(term)
        elif re.search(rf"(?<![\w]){re.escape(needle)}(?![\w])", low):
            hits.append(term)
    return hits


def identity_leaks(caption: str) -> list[str]:
    """Fixed-appearance words that should not describe a character trigger."""
    return _leaks(caption, _IDENTITY_TERMS)


def style_leaks(caption: str) -> list[str]:
    """Medium/style words that should not describe an always-on style set."""
    return _leaks(caption, _STYLE_TERMS)


_MEDIUM_WORD = (r"(?:digital(?:ly)?(?:\s+created)?|digital art|cgi(?:-rendered)?|3d|"
                r"traditional|hand-drawn|painted|rendered|illustrated|"
                r"anime[- ]style|anime|semi-realistic|artistic)")
_STYLE_LEAD = re.compile(
    # "This is a digital anime-style illustration of …" / "This digital
    # drawing features …" / "Digital anime-style drawing of …" / "The image
    # is a CGI-rendered image depicting …". Integral to the sentence, so the
    # subject clause survives and only the medium preamble goes.
    r"^(?:(?:this|the|it)\s+)?(?:(?:image|picture)\s+)?"
    r"(?:is\s+|shows?\s+|depicts?\s+)?(?:(?:an?|the)\s+)?"
    rf"(?:{_MEDIUM_WORD}\s+){{0,4}}"
    r"(?:illustration|drawing|painting|artwork|render(?:ing)?|image|picture|"
    r"photo(?:graph)?|anime[- ]style|anime)\s+"
    # "… illustration in an anime style featuring …"
    r"(?:in\s+(?:an?|the)\s+(?:\S+\s+){0,2}style\s+)?"
    r"(?:of|showing|depicting|featuring|features|shows|depicts|presents)\s+",
    re.I,
)

_STYLE_DESCRIPTOR = re.compile(
    r"\b(?:anime-style|anime style|digital illustration|digital artwork|"
    r"illustration|artwork|lineart|line art|cel[- ]shad(?:ed|ing)|"
    r"photorealistic|photoreal|3d render|rendered|rendering)\b",
    re.I,
)

_STYLE_NOISE_SENTENCE = re.compile(
    r"\b(?:watermark|patreon|username|website|url|logo|interface|\bui\b|"
    r"icon|button|avatar|label|live indicator|webcam|stream|indicator|video chat|"
    r"time of day is not specified|signature"
    # trailing art commentary: "The overall style is clean …", "… typical of
    # modern digital anime art", "The image has a clean, modern aesthetic"
    r"|(?:the\s+)?(?:overall\s+|entire\s+|general\s+)?(?:art\s+|visual\s+)?"
    r"style\s+(?:is|are|feels|looks|is characterized|is reminiscent)"
    r"|typical\s+of\s+(?:modern\s+|contemporary\s+|traditional\s+)?"
    r"(?:japanese\s+)?(?:anime|manga|digital art|cgi)"
    r"|reminiscent\s+of\s+(?:modern\s+|traditional\s+)?(?:japanese\s+)?(?:anime|manga)"
    r"|(?:the\s+)?image\s+(?:has|features|conveys)\s+a\s+[^.]{0,40}?"
    r"(?:aesthetic|art style)\b"
    r"|(?:the\s+)?image\s+is\s+(?:an?\s+)?(?:cgi|3d|digital|rendered|painted|"
    r"drawn|illustrated)\b"
    # "The drawing uses soft shading and a limited palette, …"
    r"|^(?:the\s+)?(?:drawing|illustration|artwork|render|painting)\s+"
    r"(?:uses|employs|relies|features|has)\b"
    r")\b",
    re.I,
)

# A whole sentence that only names the medium ("This is a digital drawing in an
# anime style.") carries nothing for a style LoRA: drop it, then let the next
# sentence take over the description.
_MEDIUM_SENTENCE = re.compile(
    r"^(?:this is |it is |the image is )?(?:an? )?"
    r"(?:digital(?:ly created)?|hand-drawn|painted|rendered|traditional|cgi|3d|"
    r"anime[- ]style|anime)?\s*"
    r"(?:drawing|illustration|image|picture|artwork|render(?:ing)?|painting)"
    r"(?: in (?:an? |the )?(?:[\w-]+\s+){0,3}style)?[.!]?$",
    re.I,
)


def clean_style_caption(caption: str) -> str:
    """Keep style captions about content, not the medium/UI/watermark.

    JoyCaption often ignores negative style instructions and opens with
    "Digital illustration of an anime-style ...". Removing that lead-in and
    UI/watermark sentences is conservative: the subject, pose, clothing,
    setting, framing and lighting remain.
    """
    text = re.sub(r"\s+", " ", str(caption or "")).strip()
    if not text:
        return ""
    for _ in range(2):
        stripped = _STYLE_LEAD.sub("", text, count=1)
        if stripped == text:
            break
        text = stripped
    sentences = re.split(r"(?<=[.!?])\s+", text)
    text = " ".join(sentence for sentence in sentences
                    if sentence.strip()
                    and not _STYLE_NOISE_SENTENCE.search(sentence)
                    and not _MEDIUM_SENTENCE.match(sentence.strip()))
    text = _STYLE_DESCRIPTOR.sub(" ", text)
    text = re.sub(r"\s+", " ", text).strip()
    text = re.sub(r"\s+([,.;:])", r"\1", text)
    text = re.sub(r"\bof\s+of\b", "of", text, flags=re.I)
    # the medium sentence was dropped, leaving "It features a …" behind
    text = re.sub(r"^(?:it|this|the (?:image|picture|artwork))\s+"
                  r"(?:features|shows|depicts|presents|contains)\s+", "",
                  text, count=1, flags=re.I)
    text = text.strip(" ,;:-")
    match = re.match(r"^(a|an)\s+(\S+)", text, flags=re.I)
    if match:
        article, word = match.group(1), match.group(2)
        vowel = word[:1].lower() in "aeiou"
        wanted = "an" if vowel else "a"
        text = re.sub(rf"^{article}\s+", wanted + " ", text, count=1, flags=re.I)
    text = re.sub(r"^([a-z])", lambda match: match.group(1).upper(), text)
    return (text[:1].upper() + text[1:]) if text else ""


# ---- short, content-only captions for style sets -------------------------

# Style traits must be carried by the adapter, not by words the prompt can
# repeat: a caption that says "voluptuous ... glossy skin ... shading" teaches
# the model to answer those words instead of the LoRA. These rules strip the
# body, skin and lighting vocabulary and keep who/what/where.
_BODY_CLAUSE = re.compile(
    r",?\s*(?:showcasing|emphasizing|accentuating|highlighting|revealing)\s+"
    r"[^,.]*\b(?:breasts?|bust|chest|curves?|figure|midriff|physique)\b[^,.]*",
    re.I)
_BODY_LEAD = re.compile(
    r"\b(a|an|the)\s+(?:voluptuous|curvy|busty|hourglass|slim|slender),?\s+", re.I)
_BODY_MID = re.compile(r",?\s*\b(?:voluptuous|curvy|busty|hourglass)\b,?\s*", re.I)
_SIZE = re.compile(
    r"\b(large|huge|big|ample|heavy),?\s+(?:round\s+)?(breasts?|bust|chest)\b", re.I)
_SKIN_AND = re.compile(
    r"\s+and\s+(?:fair|pale|smooth|soft)\s+(?:skin|complexion)(?:\s+tone)?\b", re.I)
_SKIN_WITH = re.compile(
    r",?\s*with\s+(?:a\s+)?(?:fair|pale|smooth|soft)\s+(?:skin|complexion)(?:\s+tone)?\b",
    re.I)
_SKIN_HAS = re.compile(
    r"\b(she|he|they)\s+has\s+(?:a\s+)?(?:fair|pale|smooth|soft)\s+"
    r"(?:skin|complexion)(?:\s+tone)?\s+and\s+", re.I)
_SKINNED = re.compile(
    r"(?:,\s*)?\b(?:fair|pale|smooth|soft)[- ]skinned\b", re.I)
_SHORT_BROKEN = re.compile(
    r"\b(?:and|with|has|of|in)\s*[.,;:]|\b(?:and|with|has|of)\s*$|,\s*,", re.I)


def _tidier(text: str) -> str:
    text = re.sub(r"\b(a|an|the)\s*,", r"\1", text, flags=re.I)
    text = re.sub(r"\s*,\s*,+", ",", text)
    text = re.sub(r",\s+(?=(?:woman|girl|man|person|figure|female)\b)", " ", text,
                  flags=re.I)
    text = re.sub(r"\s+", " ", text)
    text = re.sub(r"\s+([,.;:])", r"\1", text)
    return text.strip(" ,;:-")


_SKIN_ONLY = re.compile(
    r"^(?:she|he|they|the\s+(?:woman|girl|man|person|figure))\s+has\s+(?:a\s+|an\s+)?"
    r"(?:fair|pale|smooth|soft)\s+(?:skin|complexion)(?:\s+tone)?[.!]?$", re.I)


def _scrub_sentence(sentence: str) -> str:
    if _SKIN_ONLY.match(sentence.strip()):
        return ""
    text = _BODY_CLAUSE.sub("", sentence)
    text = _SKIN_AND.sub("", text)
    text = _SKIN_WITH.sub("", text)

    def has_skin(match: re.Match) -> str:
        rest = match.string[match.end():match.end() + 12]
        if re.match(r"(is|are|was|were|wears|has|seems|looks|stands|sits)\b", rest):
            return match.group(1) + " "
        return match.group(1) + " has "

    text = _SKIN_HAS.sub(has_skin, text)
    text = _SKINNED.sub("", text)
    text = _BODY_LEAD.sub(lambda m: m.group(1) + " ", text)
    text = _BODY_MID.sub(" ", text)
    text = _SIZE.sub(lambda m: m.group(2), text)
    text = _tidier(text)
    if _SHORT_BROKEN.search(text) or len(text.split()) < 3:
        return sentence          # a broken stem is worse than the original
    return text


_PLACE_WORDS = (
    "background", "room", "bed", "indoors", "outdoors", "street", "beach", "wall",
    "window", "floor", "sofa", "couch", "curtain", "hall", "sky", "water", "forest",
    "garden", "bathroom", "kitchen", "office", "stage", "carpet", "doorway", "door",
)


def _mentions_place(text: str) -> bool:
    low = text.lower()
    return any(word in low for word in _PLACE_WORDS)


def short_style_caption(caption: str, max_words: int = 60,
                        max_sentences: int = 4,
                        background: str = "") -> str:
    """A 30-60 word caption about the picture, not about the rendering.

    A short caption is the point (the style must live in the adapter, not in
    words), but the place has to survive: drop it and a set dominated by
    white-background art teaches the LoRA that white is the style. When the
    kept sentences name no place, the first dropped place sentence is
    restored, and the background argument is used as a last resort.
    """
    text = clean_style_caption(caption)
    sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", text) if s.strip()]
    kept: list[str] = []
    words = 0
    for sentence in sentences[:max_sentences]:
        sentence = _scrub_sentence(sentence)
        if not sentence:
            continue
        if kept and words + len(sentence.split()) > max_words:
            break
        kept.append(sentence)
        words += len(sentence.split())
    out = _tidier(" ".join(kept))
    if not _mentions_place(out):
        spare = next((s for s in sentences[max_sentences:] if _mentions_place(s)), "")
        if spare:
            out = _tidier(f"{out} {_scrub_sentence(spare)}")
        elif background:
            out = _tidier(f"{out} {background}")
    if out and not out.endswith((".", "!", "?")):
        out += "."
    return (out[0].upper() + out[1:]) if out else ""

_VIEW_WORDS = re.compile(
    r"seen from|facing the viewer|looking back|from the side|from behind|in profile",
    re.I)


def style_caption_stats(captions: list[str]) -> dict:
    """Coverage numbers a style set needs before training.

    Place: without a background sentence the adapter learns the set's most
    common backdrop (usually plain white) as part of the style. View: without
    an orientation the adapter only knows "facing the camera".
    """
    total = len(captions)
    if not total:
        return {"total": 0, "with_place": 0.0, "with_view": 0.0, "over_70_words": 0}
    places = sum(1 for c in captions if _mentions_place(c))
    views = sum(1 for c in captions if _VIEW_WORDS.search(c))
    long_ones = sum(1 for c in captions if len(c.split()) > 70)
    return {
        "total": total,
        "with_place": round(places / total, 3),
        "with_view": round(views / total, 3),
        "over_70_words": long_ones,
    }
