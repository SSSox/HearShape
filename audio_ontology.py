"""Hierarchical audio event ontology mapping AudioSet/YAMNet (521 classes), DSP detectors, and ambient tracks."""

from dataclasses import dataclass
import re


@dataclass(frozen=True)
class SoundGroup:
    id: str
    label: str                  # Clean user-facing label (RU)
    label_en: str               # English label for diagnostics/export
    category: str               # music | nature | ambient | speech | digital | transport | sfx
    icon: str                   # Inline SVG icon key in UI
    default_subtitle: str       # Default role subtitle before temporal persistence upgrades it
    priority: int = 50          # Sorting weight within accompanying layers (higher = shown first)


SOUND_GROUPS: dict[str, SoundGroup] = {
    "music": SoundGroup("music", "Музыка", "Music", "music", "music", "Основная дорожка", 100),
    "rain": SoundGroup("rain", "Дождь", "Rain", "nature", "rain", "Постоянный фон", 90),
    "ambient": SoundGroup("ambient", "Ambient", "Ambient", "ambient", "ambient", "Фоновый звуковой слой", 85),
    "vinyl": SoundGroup("vinyl", "Виниловый шум", "Vinyl Crackle", "ambient", "vinyl", "Периодический эффект", 82),
    "thunder": SoundGroup("thunder", "Гроза / Гром", "Thunder", "nature", "thunder", "Периодический эффект", 80),
    "wind": SoundGroup("wind", "Ветер", "Wind", "nature", "wind", "Фоновый звуковой слой", 76),
    "water": SoundGroup("water", "Океан / Вода", "Ocean / Water", "nature", "waves", "Постоянный фон", 74),
    "fire": SoundGroup("fire", "Камин / Огонь", "Fire / Crackle", "ambient", "fire", "Постоянный фон", 72),
    "nature_life": SoundGroup("nature_life", "Природа / Птицы", "Birds / Nature", "nature", "nature", "Природный фон", 70),
    "speech": SoundGroup("speech", "Человеческая речь", "Human Speech", "speech", "mic", "Голосовой поток", 88),
    "whisper": SoundGroup("whisper", "Шёпот / ASMR", "Whisper / ASMR", "speech", "mic", "Тихий голосовой слой", 65),
    "laughter": SoundGroup("laughter", "Смех / Реакция", "Laughter / Applause", "speech", "mic", "Кратковременное событие", 62),
    "singing": SoundGroup("singing", "Вокал / Пение", "Vocals / Singing", "music", "music", "Вокальная партия", 60),
    "notification": SoundGroup("notification", "Уведомление", "Notification / Chime", "digital", "bell", "Кратковременное событие", 58),
    "keyboard": SoundGroup("keyboard", "Клавиатура / Клики", "Keyboard / Clicks", "digital", "keyboard", "Периодический эффект", 54),
    "transport": SoundGroup("transport", "Транспорт / Город", "City / Traffic", "transport", "city", "Городской фон", 52),
    "sfx": SoundGroup("sfx", "Звуковой эффект", "Sound Effect (SFX)", "sfx", "spark", "Кратковременное событие", 50),
}

# Ordered keyword matchers covering AudioSet's 521 classes cleanly into semantic groups.
_AUDIOSET_RULES: tuple[tuple[str, re.Pattern], ...] = (
    ("music", re.compile(r"(?i)\bfrench horn\b")),  # before "horn" in transport
    ("rain", re.compile(r"(?i)\b(?:rain|raindrop|rain on surface|drizzle|rainfall|downpour)\b")),
    ("thunder", re.compile(r"(?i)\b(?:thunder|thunderstorm)\b")),
    ("wind", re.compile(r"(?i)\b(?:wind|rustling leaves|howl)\b")),
    ("water", re.compile(r"(?i)\b(?:ocean|waves|surf|waterfall|stream|brook|water|splash|trickle|gurgling|pour|fountain)\b")),
    ("fire", re.compile(r"(?i)\b(?:fire|crackle|campfire|fireplace)\b")),
    ("vinyl", re.compile(r"(?i)\b(?:vinyl|static|scratch|surface noise|white noise|pink noise|radio static)\b")),
    ("ambient", re.compile(r"(?i)\b(?:ambient|drone|soundscape|new-age|environmental noise|hum|humming noise|outside, rural|outside, urban|inside, large|reverberation|echo)\b")),
    ("nature_life", re.compile(r"(?i)\b(?:bird|chirp|tweet|cricket|cicada|insect|frog|owl|crow|pigeon|duck|dog|cat|animal|wildlife|forest|nature)\b")),
    ("whisper", re.compile(r"(?i)\b(?:whisper|breathing|sigh|asmr)\b")),
    ("laughter", re.compile(r"(?i)\b(?:laughter|giggle|chuckle|snicker|cackle|applause|cheering|clapping)\b")),
    ("speech", re.compile(r"(?i)\b(?:speech|conversation|narration|monologue|chatter|crowd|babbling|hubbub|talk|shout|yell|scream|crying|sob|cough|sneeze|snore)\b")),
    ("singing", re.compile(r"(?i)\b(?:singing|choir|chant|rapping|yodeling|humming|vocal)\b")),
    ("keyboard", re.compile(r"(?i)\b(?:typing|keyboard|typewriter|mouse|clicking|tick|tapping)\b")),
    ("notification", re.compile(r"(?i)\b(?:bell|chime|ding|ringtone|telephone|alarm|beep|bleep|ping|buzzer|jingle|doorbell|notification)\b")),
    ("transport", re.compile(r"(?i)\b(?:vehicle|car|traffic|train|rail|aircraft|airplane|helicopter|siren|ambulance|police|subway|metro|motorcycle|engine|bus|truck|horn|honk)\b")),
    ("sfx", re.compile(r"(?i)\b(?:explosion|gunshot|gunfire|boom|footstep|door|knock|slam|glass|shatter|smash|crash|whoosh|swoosh|laser|gun|punch|slap|whack|thump|thud|bang|pop)\b")),
    ("music", re.compile(r"(?i)\b(?:music|musical|instrument|piano|guitar|synth|synthesizer|drum|bass|violin|cello|flute|saxophone|trumpet|orchestra|beat|melody|soundtrack|techno|hip hop|jazz|rock|pop|classical|electronic|lullaby|disco|reggae|blues|funk|metal|trance|house|dubstep|lo-fi)\b")),
)


# "Pop music" or "Keyboard (musical)" are music, not a pop sound or typing.
# The same goes for "Tapping (guitar technique)" and "Wind chime".
_MUSICAL = re.compile(r"(?i)\b(?:music|musical|instrument|guitar|chime)\b")
_NOT_MUSICAL_GROUPS = ("wind", "keyboard", "sfx")


def map_audioset_label(label: str) -> SoundGroup | None:
    """Map an AudioSet / YAMNet class display name into a semantic SoundGroup."""
    text = (label or "").strip()
    if not text:
        return None
    musical = bool(_MUSICAL.search(text))
    for group_id, pattern in _AUDIOSET_RULES:
        if musical and group_id in _NOT_MUSICAL_GROUPS:
            continue
        if pattern.search(text):
            return SOUND_GROUPS[group_id]
    return None


def map_shazam_ambient_to_group(title: str, artist: str = "") -> SoundGroup:
    """Collapse Shazam rain/nature/noise titles (e.g. 'Summer Rain', 'Wooden Patio') into one semantic group."""
    combined = f"{title or ''} {artist or ''}"
    for group_id, pattern in _AUDIOSET_RULES:
        if group_id == "music":
            continue
        if pattern.search(combined):
            return SOUND_GROUPS[group_id]
    # Russian ambient hints
    low = combined.lower()
    if "дожд" in low:
        return SOUND_GROUPS["rain"]
    if "гроз" in low or "гром" in low:
        return SOUND_GROUPS["thunder"]
    if "ветер" in low or "ветр" in low:
        return SOUND_GROUPS["wind"]
    if "море" in low or "океан" in low or "вод" in low:
        return SOUND_GROUPS["water"]
    if "камин" in low or "костр" in low or "огн" in low:
        return SOUND_GROUPS["fire"]
    if "винил" in low:
        return SOUND_GROUPS["vinyl"]
    return SOUND_GROUPS["ambient"]
