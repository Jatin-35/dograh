"""Vartaloop voices, with the language and gender each one speaks in.

From https://docs.vartaloop.ai/voices/ and /voices-expressive/ on 2026-12-01.
The regular voices are grouped by language as the docs list them; Marathi is
alpha. The 319 English (US) Expressive voices (161 female, 158 male) keep the
page's order, starting with the 23 "Signature" voices; x_becca and x_stanley
are Vartaloop's female and male defaults. Expressive voices read mood and sound
tags such as ``<warm> ... </warm>`` and ``<laughs>``; their ids start with ``x_``
so they never clash with the regular voices.
"""

# (language, gender, voice ids), in the order the voice dropdown lists them.
VARTALOOP_VOICE_GROUPS = (
    ("Hinglish", "Female", (
        "saanvi", "charu", "bela", "meera", "mahi", "mitali", "manasi", "madhavi",
        "mohini", "malvika", "mansi", "mukta",
    )),
    ("Hinglish", "Male", (
        "sahil", "barun", "manav", "mohan", "mihir", "madhav", "mayank", "manish", "mukul",
        "mohit", "milan", "mahesh",
    )),
    ("English (IN)", "Female", (
        "ananya", "aditi", "anika", "avni",
    )),
    ("English (IN)", "Male", (
        "aditya", "arjun", "aarav", "ayaan",
    )),
    ("Marathi", "Female", (
        "anagha", "gauri", "rutuja", "mrunal", "ketaki", "pallavi", "sayali", "tejashri",
        "ashwini", "sharvari",
    )),
    ("Marathi", "Male", (
        "sanket", "tushar", "ajinkya", "prathamesh", "omkar", "sagar", "ninad",
        "hrishikesh", "chinmay", "swapnil",
    )),
    ("English (US)", "Female", (
        "kiara", "kenna", "kate", "kyra", "kelsey", "kristen", "kaia", "kimberly", "kira",
    )),
    ("English (US)", "Male", (
        "kevin", "kyle", "kieran", "kenneth", "kurt", "kai", "keith", "kelvin", "kristof",
    )),
)

VARTALOOP_VOICES = [voice for _, _, voices in VARTALOOP_VOICE_GROUPS for voice in voices]

VARTALOOP_EXPRESSIVE_VOICES = [
    "x_becca", "x_stanley", "x_kiara", "x_kenna", "x_kate", "x_kyra", "x_kelsey",
    "x_kristen", "x_kaia", "x_kimberly", "x_kira", "x_kevin", "x_kyle", "x_kieran",
    "x_kenneth", "x_kurt", "x_kai", "x_keith", "x_kelvin", "x_kristof", "x_kora", "x_knox",
    "x_kellan", "x_ally", "x_megan", "x_laurel", "x_faith", "x_amber", "x_luna", "x_ava",
    "x_rhea", "x_talia", "x_fiona", "x_una", "x_jade", "x_thea", "x_ella", "x_elsie",
    "x_sylvie", "x_tara", "x_faye", "x_delia", "x_chloe", "x_callie", "x_stella",
    "x_bianca", "x_sadie", "x_frances", "x_romy", "x_rosalind", "x_vida", "x_marla",
    "x_willa", "x_tamsin", "x_whitney", "x_dolores", "x_iris", "x_lexi", "x_bea",
    "x_louisa", "x_zara", "x_isla", "x_phoebe", "x_lara", "x_edie", "x_hannah", "x_irene",
    "x_dara", "x_mira", "x_gloria", "x_josie", "x_ingrid", "x_yara", "x_tilly", "x_rachel",
    "x_marian", "x_jenna", "x_abby", "x_val", "x_reese", "x_daisy", "x_gia", "x_juno",
    "x_wilma", "x_winnie", "x_eliza", "x_emmy", "x_ivy", "x_wynne", "x_rosa", "x_pauline",
    "x_honor", "x_blythe", "x_molly", "x_quinn", "x_harriet", "x_tessa", "x_mia",
    "x_celia", "x_carys", "x_flora", "x_violet", "x_nina", "x_sasha", "x_lily", "x_vanya",
    "x_naomi", "x_penny", "x_grace", "x_clara", "x_joy", "x_imogen", "x_janet", "x_helen",
    "x_esme", "x_leona", "x_paige", "x_vivian", "x_teresa", "x_selma", "x_tori", "x_lena",
    "x_rina", "x_gwen", "x_noelle", "x_zelda", "x_bonnie", "x_dana", "x_uma", "x_lucia",
    "x_norah", "x_freya", "x_julia", "x_vera", "x_olive", "x_fern", "x_yvette", "x_xena",
    "x_pearl", "x_sage", "x_nora", "x_lydia", "x_simone", "x_nikki", "x_alma", "x_corinne",
    "x_estelle", "x_holly", "x_nadine", "x_cleo", "x_joanna", "x_ruby", "x_susanna",
    "x_indie", "x_orla", "x_odette", "x_greta", "x_ada", "x_wren", "x_renee", "x_petra",
    "x_opal", "x_hattie", "x_marcy", "x_carmen", "x_erin", "x_elena", "x_sophie",
    "x_hazel", "x_zoe", "x_ines", "x_bridget", "x_cora", "x_jasper", "x_walt", "x_xander",
    "x_alan", "x_winston", "x_eli", "x_miles", "x_norman", "x_milo", "x_isaac", "x_andre",
    "x_asher", "x_howard", "x_jude", "x_victor", "x_ollie", "x_niles", "x_damon", "x_lyle",
    "x_clay", "x_oscar", "x_ezra", "x_beau", "x_noah", "x_wes", "x_lou", "x_clark",
    "x_omar", "x_thatcher", "x_vance", "x_pete", "x_leon", "x_jarvis", "x_fred", "x_edgar",
    "x_sam", "x_neil", "x_seth", "x_frank", "x_zeke", "x_adam", "x_spencer", "x_irving",
    "x_ray", "x_lance", "x_blake", "x_caleb", "x_otis", "x_roland", "x_stellan",
    "x_lowell", "x_joel", "x_luke", "x_forrest", "x_theo", "x_nolan", "x_marc", "x_ansel",
    "x_garrett", "x_lawrence", "x_mason", "x_ugo", "x_hugo", "x_paul", "x_stan", "x_glen",
    "x_hal", "x_will", "x_simon", "x_todd", "x_tate", "x_boyd", "x_cole", "x_gideon",
    "x_duncan", "x_phil", "x_brett", "x_julian", "x_dean", "x_vern", "x_heath",
    "x_tristan", "x_jay", "x_ambrose", "x_bram", "x_drew", "x_gabe", "x_liam", "x_jerome",
    "x_jonah", "x_dorian", "x_ford", "x_ian", "x_grant", "x_zane", "x_york", "x_desmond",
    "x_barry", "x_lachlan", "x_wyatt", "x_everett", "x_troy", "x_franklin", "x_marshall",
    "x_evan", "x_mack", "x_leo", "x_nate", "x_russell", "x_preston", "x_earl", "x_ned",
    "x_emmett", "x_floyd", "x_orson", "x_abel", "x_wade", "x_eric", "x_warren", "x_hank",
    "x_vic", "x_percy", "x_elliot", "x_silas", "x_harvey", "x_fletcher", "x_ivan",
    "x_holden", "x_nigel", "x_dale", "x_tobias", "x_vince", "x_malcolm", "x_cyrus",
    "x_gus", "x_gregory", "x_owen", "x_finn", "x_max", "x_maxwell", "x_sean", "x_ira",
    "x_conrad", "x_felix", "x_raymond", "x_rhett",
]

# Every Expressive voice not listed here is female.
_EXPRESSIVE_MALE = frozenset((
    "x_stanley", "x_kevin", "x_kyle", "x_kieran", "x_kenneth", "x_kurt", "x_kai",
    "x_keith", "x_kelvin", "x_kristof", "x_knox", "x_kellan", "x_jasper", "x_walt",
    "x_xander", "x_alan", "x_winston", "x_eli", "x_miles", "x_norman", "x_milo", "x_isaac",
    "x_andre", "x_asher", "x_howard", "x_jude", "x_victor", "x_ollie", "x_niles",
    "x_damon", "x_lyle", "x_clay", "x_oscar", "x_ezra", "x_beau", "x_noah", "x_wes",
    "x_lou", "x_clark", "x_omar", "x_thatcher", "x_vance", "x_pete", "x_leon", "x_jarvis",
    "x_fred", "x_edgar", "x_sam", "x_neil", "x_seth", "x_frank", "x_zeke", "x_adam",
    "x_spencer", "x_irving", "x_ray", "x_lance", "x_blake", "x_caleb", "x_otis",
    "x_roland", "x_stellan", "x_lowell", "x_joel", "x_luke", "x_forrest", "x_theo",
    "x_nolan", "x_marc", "x_ansel", "x_garrett", "x_lawrence", "x_mason", "x_ugo",
    "x_hugo", "x_paul", "x_stan", "x_glen", "x_hal", "x_will", "x_simon", "x_todd",
    "x_tate", "x_boyd", "x_cole", "x_gideon", "x_duncan", "x_phil", "x_brett", "x_julian",
    "x_dean", "x_vern", "x_heath", "x_tristan", "x_jay", "x_ambrose", "x_bram", "x_drew",
    "x_gabe", "x_liam", "x_jerome", "x_jonah", "x_dorian", "x_ford", "x_ian", "x_grant",
    "x_zane", "x_york", "x_desmond", "x_barry", "x_lachlan", "x_wyatt", "x_everett",
    "x_troy", "x_franklin", "x_marshall", "x_evan", "x_mack", "x_leo", "x_nate",
    "x_russell", "x_preston", "x_earl", "x_ned", "x_emmett", "x_floyd", "x_orson",
    "x_abel", "x_wade", "x_eric", "x_warren", "x_hank", "x_vic", "x_percy", "x_elliot",
    "x_silas", "x_harvey", "x_fletcher", "x_ivan", "x_holden", "x_nigel", "x_dale",
    "x_tobias", "x_vince", "x_malcolm", "x_cyrus", "x_gus", "x_gregory", "x_owen",
    "x_finn", "x_max", "x_maxwell", "x_sean", "x_ira", "x_conrad", "x_felix", "x_raymond",
    "x_rhett",
))


def _label(voice: str, language: str, gender: str) -> str:
    name = voice[2:] if voice.startswith("x_") else voice
    return f"{name.capitalize()} · {language} · {gender}"


# Dropdown label per voice id, e.g. "Saanvi · Hinglish · Female".
VARTALOOP_VOICE_LABELS = {
    **{
        voice: _label(voice, language, gender)
        for language, gender, voices in VARTALOOP_VOICE_GROUPS
        for voice in voices
    },
    **{
        voice: _label(
            voice,
            "English (US) Expressive",
            "Male" if voice in _EXPRESSIVE_MALE else "Female",
        )
        for voice in VARTALOOP_EXPRESSIVE_VOICES
    },
}
