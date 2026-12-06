"""Dubbed audio: the translated transcript spoken by a local text-to-speech voice (Piper).

Made on request, once per video and language, by the worker (worker/dub.py), and saved as
<media>/<video id>/dub-<lang>.m4a for every member after. Nothing leaves the server: the voices
run locally, so no service sees or keeps the text.

The page plays the dub alongside the video, with the video's own sound turned down (and back up
while a song plays: sung lines are not dubbed).
"""

from datetime import timedelta

# One Piper voice per language (https://huggingface.co/rhasspy/piper-voices). Languages missing
# here have no Piper voice (yet): Croatian, Malay, Tagalog, Chinese (traditional). Chinese,
# Japanese and Thai need extra packages, so they are left out for now.
VOICES = {
    "af": "af_ZA-google-medium", "ar": "ar_JO-kareem-medium", "bn": "bn_BD-google-medium",
    "bg": "bg_BG-dimitar-medium", "cs": "cs_CZ-jirka-medium", "da": "da_DK-talesyntese-medium",
    "nl": "nl_NL-pim-medium", "en": "en_US-lessac-medium", "fi": "fi_FI-harri-medium",
    "fr": "fr_FR-siwis-medium", "de": "de_DE-thorsten-medium", "el": "el_GR-rapunzelina-medium",
    "he": "he_IL-saspeech-medium", "hi": "hi_IN-pratham-medium", "hu": "hu_HU-anna-medium",
    "id": "id_ID-news_tts-medium", "it": "it_IT-paola-medium", "ko": "ko_KR-kss-medium",
    "no": "no_NO-talesyntese-medium", "fa": "fa_IR-amir-medium", "pl": "pl_PL-darkman-medium",
    "pt": "pt_BR-faber-medium", "ro": "ro_RO-mihai-medium", "ru": "ru_RU-irina-medium",
    "sr": "sr_RS-serbski_institut-medium", "es": "es_ES-davefx-medium", "sw": "sw_CD-lanfrica-medium",
    "sv": "sv_SE-nst-medium", "tr": "tr_TR-dfki-medium", "uk": "uk_UA-ukrainian_tts-medium",
    "ur": "ur_PK-fasih-medium", "vi": "vi_VN-vais1000-medium",
}

# A "working" dub not updated for this long was cut off (worker restart): it may start again.
STALE_AFTER = timedelta(minutes=30)


def file_name(lang: str) -> str:
    return f"dub-{lang}.m4a"
