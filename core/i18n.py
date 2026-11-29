"""Poster languages: French, English and Arabic (city / peak names in Arabic script)."""
import re
import unicodedata

COUNTRY = {"fr": "Maroc", "en": "Morocco", "ar": "المغرب"}
LANGS = ["fr", "en", "ar_sub", "ar_title"]  # ar_sub: Latin title + Arabic line; ar_title: Arabic title

AR = {
    "casablanca": "الدار البيضاء", "rabat": "الرباط", "marrakech": "مراكش", "fes": "فاس", "tanger": "طنجة",
    "agadir": "أكادير", "essaouira": "الصويرة", "chefchaouen": "شفشاون", "meknes": "مكناس", "tetouan": "تطوان",
    "ouarzazate": "ورزازات", "oujda": "وجدة", "el jadida": "الجديدة", "asilah": "أصيلة", "dakhla": "الداخلة",
    "ifrane": "إفران", "kenitra": "القنيطرة", "safi": "آسفي", "taghazout": "تغازوت", "mohammedia": "المحمدية",
    "sale": "سلا", "al hoceima": "الحسيمة", "nador": "الناظور", "laayoune": "العيون", "errachidia": "الرشيدية",
    "beni mellal": "بني ملال", "larache": "العرائش", "azemmour": "أزمور", "tiznit": "تيزنيت", "taroudant": "تارودانت",
    "merzouga": "مرزوكة", "imlil": "إمليل", "tafraoute": "تافراوت", "midelt": "ميدلت", "zagora": "زاكورة",
    "toubkal": "توبقال", "ouanoukrim": "وانوكريم", "ighil m'goun": "إغيل مكون", "afella": "أفلا", "akioud": "أكيود",
    "aksoual": "أكسوال", "tignousti": "تيغنوستي", "jbel ayachi": "جبل العياشي", "azourki": "أزوركي",
    "anrhomer": "أنغومر", "bou naceur": "بوناصر", "bou iblane": "بويبلان", "jbel hebri": "جبل هبري",
    "michlifen": "ميشليفن", "tidirhine": "تيدغين", "jbel lakraa": "جبل لقرع", "jbel tisouka": "جبل تيسوكا",
    "jebel musa": "جبل موسى", "siroua": "سيروا", "amalou n'mansour": "أمالو نمنصور", "jbel el kest": "جبل الكest",
}
AR["jbel el kest"] = "جبل الكست"


def norm(s):
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower().strip()
    return re.sub(r"\s+", " ", s.replace("’", "'"))


def arabic(name):
    return AR.get(norm(name))


def has_arabic(s):
    return any("؀" <= ch <= "ۿ" for ch in s or "")


def resolve(lang, name):
    """Falls back to French when an Arabic name is unknown."""
    if lang.startswith("ar") and not arabic(name):
        return "fr"
    return lang
