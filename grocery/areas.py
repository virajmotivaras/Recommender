"""Collection areas: one exact town, or every municipality in Stockholm County."""
import re
import unicodedata

STOCKHOLM_COUNTY = "Stockholms län"
COUNTY_ALIASES = {"stockholms län", "stockholm county", "stockholms-lan", "stockholm-county"}

# Three-digit postcode prefixes are municipality-aligned in Stockholm County. Stores with other
# prefixes (for example archipelago-only 130) are outside the area rather than guessed.
MUNICIPALITY_PREFIXES = {
    "Stockholm": [*range(100, 130), *range(161, 169)],
    "Nacka": [131, 132, 133, 138], "Värmdö": [134, 139], "Tyresö": [135], "Haninge": [136, 137],
    "Huddinge": [141, 142, 143], "Salem": [144], "Botkyrka": [145, 146, 147], "Nynäshamn": [148, 149],
    "Södertälje": [151, 152, 153], "Nykvarn": [155], "Solna": [169, 170, 171], "Sundbyberg": [172, 174],
    "Järfälla": [175, 176, 177], "Ekerö": [178, 179], "Lidingö": [181], "Danderyd": [182],
    "Täby": [183, 187], "Österåker": [184], "Vaxholm": [185], "Vallentuna": [186],
    "Sigtuna": [190, 193, 195], "Sollentuna": [191, 192], "Upplands Väsby": [194],
    "Upplands-Bro": [196, 197], "Norrtälje": [760, 761, 762, 763, 764],
}
PREFIX_MUNICIPALITY = {prefix: name for name, prefixes in MUNICIPALITY_PREFIXES.items() for prefix in prefixes}

# Lidl's directory lists towns before store pages reveal postcodes; this only limits which
# town pages are opened, and each store is still kept or dropped by its postcode.
COUNTY_TOWNS = {
    "Bandhagen", "Barkarby", "Brandbergen", "Bro", "Bromma", "Dalarö", "Danderyd", "Djursholm", "Ekerö",
    "Enebyberg", "Enskede", "Enskede Gård", "Enskededalen", "Farsta", "Flemingsberg", "Grödinge", "Gustavsberg",
    "Hallstavik", "Hallunda", "Handen", "Haninge", "Huddinge", "Hägersten", "Hässelby", "Hölö", "Jakobsberg",
    "Johanneshov", "Jordbro", "Järfälla", "Järna", "Kallhäll", "Kista", "Kungens Kurva", "Kungsängen", "Lidingö",
    "Märsta", "Mölnbo", "Nacka", "Norrtälje", "Norsborg", "Nykvarn", "Nynäshamn", "Orminge", "Rimbo",
    "Rosersberg", "Rönninge", "Salem", "Saltsjö-Boo", "Saltsjöbaden", "Segeltorp", "Sigtuna", "Skarpnäck",
    "Skogås", "Skärholmen", "Sköndal", "Sollentuna", "Solna", "Sorunda", "Spånga", "Stenhamra", "Stockholm",
    "Stockholm-Arlanda", "Stockholm-Globen", "Stocksund", "Stuvsta", "Sundbyberg", "Södertälje", "Trångsund",
    "Tullinge", "Tumba", "Tyresö", "Täby", "Upplands Väsby", "Vallentuna", "Vaxholm", "Vällingby", "Värmdö",
    "Vårby", "Västerhaninge", "Åkersberga", "Älta", "Älvsjö", "Årsta", "Ösmo",
}


def normalize(text):
    return unicodedata.normalize("NFC", text or "").strip().casefold()


def postal_code(*texts):
    """First Swedish postcode (NNN NN) in the given values, as five digits."""
    for text in texts:
        match = re.search(r"(?<!\d)(\d{3}) ?(\d{2})(?!\d)", text if isinstance(text, str) else "")
        if match:
            return match[1] + match[2]
    return None


def county_municipality(postal):
    return PREFIX_MUNICIPALITY.get(int(postal[:3])) if postal and postal.isdigit() and len(postal) == 5 else None


def municipality(town, postal):
    """Stockholm County municipality by postcode; otherwise the store's own town."""
    return county_municipality(postal) or (town.strip() if isinstance(town, str) and town.strip() else None)


class Area:
    def __init__(self, name):
        self.name = name.strip()
        self.county = normalize(name) in COUNTY_ALIASES
        self.towns = {normalize(t) for t in COUNTY_TOWNS} if self.county else {normalize(name)}

    def matches(self, town, postal):
        if self.county:
            return county_municipality(postal) is not None
        return normalize(town) == normalize(self.name)

    def may_include_town(self, town):
        return normalize(town) in self.towns

    def __str__(self):
        return self.name


def area(value):
    return value if isinstance(value, Area) else Area(value)


def reject(skipped, store, message):
    """Skip one unusable directory entry when collecting an area, or fail without a skip list."""
    if skipped is None:
        raise ValueError(message)
    skipped.append({"store": str(store), "error": message})
