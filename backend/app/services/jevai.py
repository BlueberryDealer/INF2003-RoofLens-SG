"""JevAI: turns a buyer's sentence into the filters of /api/search/rank, using Jev.

    "4-room under 600k in Tampines or Bedok, near MRT, I work at one-north"
      -> flat_type 4 ROOM, budget_max 600000, towns [TAMPINES, BEDOK],
         w_mrt 3, hub one-north (w_commute 3)

Jev (TypeSafe AI) is a "System One" model: it does not write text, it answers typed
questions about a piece of text (the "state") with a choice from a fixed list, a
score, or a yes/no probability ("noul"). It is built for fast decisions like this one,
instead of a chat model (Claude, GPT) that writes a reply token by token.

AI as supporting infrastructure only: Jev reads the sentence and fills in the same
fields as the search form. It never sees the data, never ranks, never writes SQL.
The ranking is still gold.rank_blocks() in PostgreSQL.

ONE request asks all the questions at once (Jev answers them in parallel):
  flat_type     choice: ALL, 1 ROOM ... MULTI GENERATION   (the database's own list)
  workplace     choice: none, or one of the hubs in silver.employment_hub
  town_<n>      noul per town: "the buyer wants to live in <town>"
  pri_<name>    noul per priority: "the buyer wants to be near an MRT station", ...
  amount_<n>    choice per amount found in the text: max / min / other
  lease_<n>     noul per "N years" found: "is the minimum lease wanted"
Jev cannot return free numbers, so amounts are found by a regex first and Jev only
decides what each one MEANS (TypeSafe's "pre-parsed value extraction" pattern): the
number itself is copied from the text, so it cannot be misread.

Two readers, same output:
  jev     needs TYPESAFE_API_KEY in .env (never committed)
  rules   keyword and number patterns; used when there is no key, or when the call
          fails or times out (5 s), so JevAI keeps working without a key, offline,
          and during an outage.

Whatever reader is used, its output is validated here (unknown values dropped,
budgets and lease clamped) before it reaches the database, and the sentence shown
back to the user ("Looking for ...") is written from the VALIDATED filters.
"""

from __future__ import annotations

import os
import re

import httpx

API_URL = os.getenv("TYPESAFE_BASE_URL", "https://api.typesafe.ai").rstrip("/") + "/v1/systemone"
MODEL = os.getenv("JEV_MODEL", "jev-latest")
TIMEOUT_S = 5.0
NO_MAX = 20_000_000                         # same "no maximum" ceiling as the website

PRIORITIES = {                              # JevAI name -> rank_blocks weight parameter
    "value": "w_affordability", "mrt": "w_mrt", "schools": "w_schools",
    "food": "w_food", "green": "w_green", "lease": "w_lease",
    "clinic": "w_clinic", "preschool": "w_preschool", "supermarket": "w_supermarket",
}
PRIORITY_WORDS = {"value": "good value", "mrt": "near MRT", "schools": "near primary schools",
                  "food": "near hawker food", "green": "near parks", "lease": "more lease left",
                  "clinic": "near a clinic", "preschool": "near pre-schools", "supermarket": "near a supermarket"}


# ---------------------------------------------------------------- More filters (migration 029)

FLOOR_BAND_LABELS = {1: "1st-5th", 2: "6th-10th", 3: "11th-15th", 4: "16th-20th", 5: "21st-25th",
                     6: "26th-30th", 7: "above 30th"}
FLOOR_WORDS = {"low": [1], "mid": [2, 3], "high": [3, 4, 5, 6, 7], "very high": [5, 6, 7]}
AREA = r"(\d{2,3}(?:\.\d)?)\s*(?:sqm|sq\.?\s?m|m2|m²|square met(?:er|re)s?)\b"
FOR_SALE = r"\bfor sale\b|\bon (?:the )?market\b|\blisted\b|\bavailable (?:now|flats?|units?)\b"


def band_of(storey: int) -> int:
    return min(7, (storey - 1) // 5 + 1)


def _school_core(name: str) -> str:
    """'NANYANG PRIMARY SCHOOL' -> 'nanyang'; used to spot a school in a sentence."""
    return re.sub(r"\s+(primary school|school)$", "", name.strip().lower())


def find_school(q: str, schools: dict[str, str]) -> str | None:
    """The primary school named in q ('near Nanyang Primary', 'within 1km of rosyth'), longest name first."""
    for sid, name in sorted(schools.items(), key=lambda kv: -len(kv[1])):
        core = re.escape(_school_core(name))
        if re.search(rf"\b{core}\s+(?:primary|pri|ps)\b", q) or re.search(rf"\b{re.escape(name.lower())}\b", q):
            return sid
    return None


def _school_km(q: str) -> int:
    return 2 if re.search(r"\b2\s*km\b|two kilomet", q) else 1


# ---------------------------------------------------------------- shared vocabulary (both readers)

# Short forms Singaporeans write for towns. "Bt"/"Bkt" for Bukit are added below.
# Not included on purpose: "PR" (Pasir Ris), which in a housing search usually means
# permanent resident, and bare "BT".
TOWN_ALIASES = {
    "amk": "ANG MO KIO", "bb": "BUKIT BATOK", "bp": "BUKIT PANJANG", "bm": "BUKIT MERAH",
    "cck": "CHOA CHU KANG", "je": "JURONG EAST", "jw": "JURONG WEST", "mp": "MARINE PARADE",
    "pgl": "PUNGGOL", "sk": "SENGKANG", "skg": "SENGKANG", "sbw": "SEMBAWANG", "sgn": "SERANGOON",
    "srg": "SERANGOON", "tpy": "TOA PAYOH", "tp": "TOA PAYOH", "tamp": "TAMPINES", "tpn": "TAMPINES",
    "wdl": "WOODLANDS", "ys": "YISHUN", "hg": "HOUGANG", "qt": "QUEENSTOWN", "qtn": "QUEENSTOWN",
    "kallang": "KALLANG/WHAMPOA", "whampoa": "KALLANG/WHAMPOA", "kw": "KALLANG/WHAMPOA",
    "central": "CENTRAL AREA", "city area": "CENTRAL AREA",
}
for _t in ("BATOK", "PANJANG", "MERAH", "TIMAH"):
    TOWN_ALIASES[f"bt {_t.lower()}"] = TOWN_ALIASES[f"bkt {_t.lower()}"] = f"BUKIT {_t}"


def town_aliases(town: str) -> list[str]:
    """['AMK'] for ANG MO KIO: shown to Jev so it knows the short forms too."""
    return [a.upper() for a, t in TOWN_ALIASES.items() if t == town and " " not in a]


# Workplaces. Those that share a name with a town only count as a workplace after
# a word like "work", "office" or "commute" ("live in Woodlands, work in Jurong East").
HUB_ALIASES = {"Raffles Place": ["raffles place", "raffles", "cbd", "downtown core", "marina bay"],
               "one-north": ["one-north", "one north", "onenorth", "biopolis", "fusionopolis"],
               "Jurong East": ["jurong east", "jurong lake district", "jld", "je"],
               "Changi Business Park": ["changi business park", "cbp", "expo"],
               "Paya Lebar": ["paya lebar"],
               "Woodlands": ["woodlands", "wdl"]}
HUB_WORDS = {a for aliases in HUB_ALIASES.values() for a in aliases}
WORK = r"(?:work|working|office|job|commut\w*|travel\w*|go(?:ing)? to)\b[^.;,]{0,25}?"
MONEY = r"\$?\s*(\d+(?:[.,]\d+)*)\s*(k|thousand|m|mil|million)?\b"
# Station names that are also ordinary English words are not read as places.
NOT_PLACES = {"PENDING", "OASIS", "COVE", "MERIDIAN", "PHOENIX", "STADIUM", "DOWNTOWN", "PROMENADE",
              "PIONEER", "BAYFRONT", "ESPLANADE", "EXPO", "CITY HALL", "SOUTH VIEW", "BRIGHT HILL"}


def _places_in(q: str, places: dict[str, str]) -> list[tuple[str, str]]:
    """(place, town) for each neighbourhood / station name written in q, longest names first."""
    found, text = [], q
    for place in sorted(places, key=len, reverse=True):
        m = re.search(r"\b" + re.escape(place.lower()) + r"\b", text)
        if m:
            found.append((place, places[place]))
            text = text[:m.start()] + " " * (m.end() - m.start()) + text[m.end():]
    return found


def _amount(num: str, unit: str | None) -> int | None:
    n = float(num.replace(",", ""))
    unit = (unit or "").lower()
    if unit in ("k", "thousand"):
        n *= 1_000
    elif unit in ("m", "mil", "million"):
        n *= 1_000_000
    return int(n) if 10_000 <= n <= NO_MAX else None          # "4 room", "60 years" are not prices


# ---------------------------------------------------------------- reader 1: Jev

PRIORITY_STATEMENTS = {
    "value": "a cheap flat, a good deal or value for money",
    "mrt": "being near an MRT station or the train",
    "schools": "being near schools",
    "food": "being near hawker centres or food",
    "green": "being near parks or greenery",
    "lease": "a newer flat or more lease left",
    "clinic": "being near a clinic or doctor",
    "preschool": "being near a pre-school, childcare or kindergarten",
    "supermarket": "being near a supermarket or grocery shop",
}
FLAT_TYPE_HINTS = {"EXECUTIVE": "executive flat (EA / EM)", "MULTI GENERATION": "multi-generation flat"}
YES_TOWN = 0.6          # noul thresholds. A town needs a clear yes;
YES_PRIORITY = 0.85     # a priority needs a very clear one, since a bare "yishun" says nothing about MRT or food


def _candidates(query: str) -> tuple[list[tuple[str, int]], list[tuple[str, int]]]:
    """Amounts and 'N years' spans found in the text, as (span, value), in order, no repeats."""
    amounts, years, seen = [], [], set()
    for m in re.finditer(MONEY, query, flags=re.I):
        v = _amount(m.group(1), m.group(2))
        span = m.group(0).strip()
        if v is not None and span not in seen and not re.match(r"\s*(?:years?|yrs?)", query[m.end():], re.I):
            seen.add(span)
            amounts.append((span, v))
    for m in re.finditer(r"(\d{2})\s*\+?\s*(?:years?|yrs?)", query, flags=re.I):
        if 1 <= int(m.group(1)) <= 99:
            years.append((m.group(0), int(m.group(1))))
    return amounts[:6], years[:3]


def read_with_jev(query: str, towns: list[str], flat_types: list[str], hubs: list[str],
                  places: dict[str, str] | None = None) -> dict:
    """One System One request; returns the same shape as read_with_rules(). Raises on any problem.
    places: neighbourhood / station name -> its town (from the database), used as hints."""
    key = os.getenv("TYPESAFE_API_KEY")
    if not key:
        raise RuntimeError("no TYPESAFE_API_KEY")
    amounts, years = _candidates(query)
    # Places named in the request ("Khatib") are told to Jev with their town ("in Yishun"),
    # since a neighbourhood is not one of the 26 town names it is asked about.
    named = _places_in(" " + query.lower() + " ", places or {})
    state = query if not named else {
        "request": query, "places_mentioned": {p.title(): f"a place in {t.title()} town" for p, t in named}}
    questions: dict = {
        "flat_type": {"type": "choice", "instructions": "Which HDB flat type does the buyer ask for?",
                      "criteria": {"ALL": "no flat type, or more than one", **{
                          ft: FLAT_TYPE_HINTS.get(ft, ft.lower().replace(" room", "-room flat")) for ft in flat_types}}},
        "workplace": {"type": "choice", "instructions": "Where does the buyer work or commute to?",
                      "criteria": {"none": "no workplace or commute is mentioned",
                                   **{h: f"works or commutes to {', '.join(HUB_ALIASES.get(h, [h]))}" for h in hubs}}},
    }
    for i, t in enumerate(towns):
        questions[f"town_{i}"] = {
            "type": "noul", "instructions": f"Does the buyer want to live in {t.title()}?",
            "criteria": {"true": f"the request names {t.title()}"
                                 + (f" (also written {', '.join(town_aliases(t))})" if town_aliases(t) else "")
                                 + f", or a place in {t.title()}, as where to live",
                         "false": f"{t.title()} is not mentioned, or only as a workplace"}}
    for p, wish in PRIORITY_STATEMENTS.items():
        questions[f"pri_{p}"] = {
            "type": "noul", "instructions": f"Does the buyer ask for {wish}?",
            "criteria": {"true": f"the request explicitly asks for {wish}",
                         "false": "the request does not mention it"}}
    for i, (span, _) in enumerate(amounts):
        questions[f"amount_{i}"] = {"type": "choice", "instructions": f'What does "{span}" mean in the request?',
                                    "criteria": {"max": "the most the buyer will pay: a budget or upper price limit",
                                                 "min": "the least the price should be: a lower price limit",
                                                 "other": "not a price limit"}}
    for i, (span, _) in enumerate(years):
        questions[f"lease_{i}"] = {"type": "noul",
                                   "instructions": f'"{span}" is the least remaining lease the buyer wants.'}
    questions["floor"] = {"type": "choice", "instructions": "Which floor level does the buyer ask for?",
                          "criteria": {"any": "no floor level is mentioned",
                                       "low": "a low floor (1st to 5th)", "mid": "a middle floor (6th to 15th)",
                                       "high": "a high floor (11th and above)",
                                       "very high": "a very high floor (21st and above)"}}
    questions["for_sale"] = {"type": "noul", "instructions": "Does the buyer want only flats that are for sale now?",
                             "criteria": {"true": "the request asks for flats on the market or listed for sale now",
                                          "false": "the request does not mention it"}}
    areas = [(m.group(0), float(m.group(1))) for m in re.finditer(AREA, query, flags=re.I)][:3]
    for i, (span, _) in enumerate(areas):
        questions[f"area_{i}"] = {"type": "choice", "instructions": f'What does "{span}" mean in the request?',
                                  "criteria": {"min": "the smallest floor area the buyer accepts",
                                               "max": "the largest floor area the buyer wants",
                                               "other": "not a floor area limit"}}

    resp = httpx.post(API_URL, timeout=TIMEOUT_S,
                      headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
                      json={"model": MODEL, "state": state, "questions": questions})
    resp.raise_for_status()
    ans = resp.json()["answers"]

    out: dict = {"flat_type": ans["flat_type"]["choice"], "towns": [], "priorities": [],
                 "workplace": "NONE" if ans["workplace"]["choice"] == "none" else ans["workplace"]["choice"]}
    out["towns"] = [t for i, t in enumerate(towns) if ans[f"town_{i}"]["noul"] >= YES_TOWN]
    out["priorities"] = [p for p in PRIORITY_STATEMENTS if ans[f"pri_{p}"]["noul"] >= YES_PRIORITY]
    for i, (_, v) in enumerate(amounts):
        role = ans[f"amount_{i}"]["choice"]
        if role == "max":
            out["budget_max"] = max(out.get("budget_max", 0), v)
        elif role == "min":
            out["budget_min"] = v
    for i, (_, v) in enumerate(years):
        if ans[f"lease_{i}"]["noul"] >= 0.5:
            out["min_lease_years"] = v
    if ans["floor"]["choice"] != "any":
        out["floor_bands"] = FLOOR_WORDS[ans["floor"]["choice"]]
    out["for_sale"] = ans["for_sale"]["noul"] >= YES_PRIORITY
    for i, (_, v) in enumerate(areas):
        role = ans[f"area_{i}"]["choice"]
        if role in ("min", "max"):
            out[f"area_{role}"] = v
    return out


# ---------------------------------------------------------------- reader 2: rules

PRIORITY_PATTERNS = {
    "mrt": r"\bmrt\b|\btrain\b|\bstation\b",
    "schools": r"(?<!pre)(?<!pre-)school",
    "food": r"hawker|\bfood\b|\beat",
    "green": r"\bparks?\b|green|nature",
    "lease": r"\bnew(?:er)?\b|\byoung(?:er)?\b|more lease|long(?:er)? lease",
    "value": r"cheap|value|bargain|good deal|undervalued|affordable|below market",
    "clinic": r"clinic|\bdoctor|\bgp\b|polyclinic|medical",
    "preschool": r"pre-?school|child\s?care|kindergarten|infant care|\bkids? care",
    "supermarket": r"supermarket|grocer|fairprice|ntuc|cold storage|sheng siong",
}


def read_with_rules(query: str, towns: list[str], flat_types: list[str], hubs: list[str],
                    places: dict[str, str] | None = None, schools: dict[str, str] | None = None) -> dict:
    q = " " + query.lower() + " "
    out: dict = {"flat_type": "ALL", "towns": [], "workplace": "NONE", "priorities": []}

    # flat type: "4-room", "4 rm", "4rm", "executive", "multi-gen"
    m = re.search(r"\b([1-5])\s*-?\s*(?:room|rm)s?\b", q)
    if m and f"{m.group(1)} ROOM" in flat_types:
        out["flat_type"] = f"{m.group(1)} ROOM"
    elif re.search(r"\bexec(?:utive)?\b", q) and "EXECUTIVE" in flat_types:
        out["flat_type"] = "EXECUTIVE"
    elif re.search(r"multi[- ]?gen", q) and "MULTI GENERATION" in flat_types:
        out["flat_type"] = "MULTI GENERATION"

    # budget: "between 400k and 600k", "400k-600k", "under 600k", "from 500k", "budget 550k"
    m = re.search(r"(?:between\s+)?" + MONEY + r"\s*(?:-|to|and)\s*" + MONEY, q)
    lo_hi = [_amount(m.group(1), m.group(2)), _amount(m.group(3), m.group(4))] if m else [None, None]
    if m and all(lo_hi):
        out["budget_min"], out["budget_max"] = sorted(lo_hi)
    else:
        for m in re.finditer(r"(under|below|less than|max(?:imum)?|up to|within|budget(?: of)?|at most|"
                             r"above|over|more than|from|at least|min(?:imum)?)?\s*" + MONEY, q):
            amount = _amount(m.group(2), m.group(3))
            if amount is None:
                continue
            word = m.group(1) or ""
            if word in ("above", "over", "more than", "from", "at least", "min", "minimum"):
                out["budget_min"] = amount
            else:
                out["budget_max"] = amount

    # More filters. Floor: "high floor", "above the 20th floor", "low floor"
    m = re.search(r"(?:above|higher than|over|at least|from)\s+(?:the\s+)?(\d{1,2})(?:st|nd|rd|th)?\s*(?:floor|storey|level)", q)
    if m and 1 <= int(m.group(1)) <= 50:
        out["floor_bands"] = list(range(band_of(int(m.group(1)) + (0 if "least" in m.group(0) or "from" in m.group(0) else 1)), 8))
    else:
        for word in ("very high", "high", "mid", "low"):
            if re.search(rf"\b{word}(?:er)?[- ](?:floor|storey|level)", q) or (word == "very high" and re.search(r"top floor", q)):
                out["floor_bands"] = FLOOR_WORDS[word]
                break
    # floor area: "at least 90 sqm", "under 110 sqm", "100sqm"
    for m in re.finditer(r"(at least|above|over|min(?:imum)?|from|under|below|max(?:imum)?|up to|less than)?\s*" + AREA, q):
        word = m.group(1) or "at least"
        out["area_max" if word in ("under", "below", "max", "maximum", "up to", "less than") else "area_min"] = float(m.group(2))
    if re.search(FOR_SALE, q):
        out["for_sale"] = True
    sid = find_school(q, schools or {})
    if sid:
        out["school"], out["school_km"] = sid, _school_km(q)
        # "Nanyang Primary" is a school, not a request to be near schools in general
        q = re.sub(rf"\b(?:{re.escape(schools[sid].lower())}|{re.escape(_school_core(schools[sid]))}\s+"
                   rf"(?:primary school|primary|pri|ps))\b", " ", q)

    # lease: "at least 60 years", "70+ years lease", "60 years left"
    m = re.search(r"(\d{2})\s*\+?\s*(?:years?|yrs?)", q)
    if m and 1 <= int(m.group(1)) <= 99:
        out["min_lease_years"] = int(m.group(1))

    # workplace first, so "work in Jurong East" is not also read as a town
    taken = q
    for hub, aliases in HUB_ALIASES.items():
        if hub not in hubs:
            continue
        for alias in aliases:
            is_town = alias.upper() in towns or alias in TOWN_ALIASES    # needs "work at ..." first
            pat = (WORK if is_town else r"") + r"\b" + re.escape(alias) + r"\b"
            m = re.search(pat, taken)
            if m:
                out["workplace"] = hub
                taken = taken[:m.start()] + " " * (m.end() - m.start()) + taken[m.end():]
                break
        if out["workplace"] != "NONE":
            break

    for t in towns:
        if re.search(r"\b" + re.escape(t.lower()) + r"\b", taken):
            out["towns"].append(t)
    for alias, t in TOWN_ALIASES.items():
        if t in towns and t not in out["towns"] and re.search(r"\b" + re.escape(alias) + r"\b", taken):
            out["towns"].append(t)
    # neighbourhoods and stations: "Khatib" -> YISHUN, "Tanah Merah" -> BEDOK
    for _, t in _places_in(taken, places or {}):
        if t in towns and t not in out["towns"]:
            out["towns"].append(t)

    out["priorities"] = [p for p, pat in PRIORITY_PATTERNS.items() if re.search(pat, taken)]
    return out


# ---------------------------------------------------------------- combine the two

def merge(jev: dict, rules: dict) -> dict:
    """Jev's reading, completed by exact matches the rules are certain of.

    A town, place, flat type, amount or keyword written out in full ("Yishun",
    "Khatib", "4-room", "600k", "MRT") is not left to a probability: the rules find
    it, so a bare "yishun" always means Yishun. Jev adds what needs understanding
    ("close to the train", "a place my kids can walk to school from")."""
    out = dict(jev)
    out["towns"] = list(dict.fromkeys(jev.get("towns", []) + rules.get("towns", [])))
    out["priorities"] = list(dict.fromkeys(jev.get("priorities", []) + rules.get("priorities", [])))
    if jev.get("flat_type") in (None, "ALL"):
        out["flat_type"] = rules.get("flat_type", "ALL")
    if jev.get("workplace") in (None, "NONE"):
        out["workplace"] = rules.get("workplace", "NONE")
    for k in ("budget_min", "budget_max", "min_lease_years", "floor_bands", "area_min", "area_max",
              "school", "school_km"):
        if k not in jev and k in rules:
            out[k] = rules[k]
    out["for_sale"] = bool(jev.get("for_sale") or rules.get("for_sale"))
    return out


# ---------------------------------------------------------------- validate and explain

def to_params(raw: dict, towns: list[str], flat_types: list[str], hubs: dict[str, int],
              schools: dict[str, str] | None = None) -> dict:
    """Reader output -> /api/search/rank parameters. Anything not allowed is dropped."""
    def num(key, lo, hi):
        v = raw.get(key)
        return int(v) if isinstance(v, (int, float)) and lo <= v <= hi else None

    ft = raw.get("flat_type")
    budget_min = num("budget_min", 1, NO_MAX) or 0
    budget_max = num("budget_max", 1, NO_MAX) or NO_MAX
    if budget_min > budget_max:
        budget_min, budget_max = budget_max, budget_min
    priorities = [p for p in raw.get("priorities") or [] if p in PRIORITIES]
    hub = raw.get("workplace")
    params = {
        "flat_type": ft if ft in flat_types else None,
        "budget_min": budget_min, "budget_max": budget_max,
        "min_lease": num("min_lease_years", 0, 99) or 0,
        "towns": [t for t in dict.fromkeys(raw.get("towns") or []) if t in towns] or None,
        "hub_id": hubs.get(hub),
    }
    for p, w in PRIORITIES.items():
        params[w] = 3.0 if p in priorities else 1.0
    params["w_commute"] = 3.0 if params["hub_id"] else 0.0
    bands = sorted({b for b in raw.get("floor_bands") or [] if isinstance(b, int) and 1 <= b <= 7})
    area = {k: float(raw[k]) for k in ("area_min", "area_max")
            if isinstance(raw.get(k), (int, float)) and 20 <= raw[k] <= 300}
    if len(area) == 2 and area["area_min"] > area["area_max"]:
        area = {"area_min": area["area_max"], "area_max": area["area_min"]}
    sid = raw.get("school") if raw.get("school") in (schools or {}) else None
    params.update(floor_bands=bands or None, area_min=area.get("area_min"), area_max=area.get("area_max"),
                  school=sid, school_m=1000 * (2 if raw.get("school_km") == 2 else 1) if sid else 1000,
                  for_sale=bool(raw.get("for_sale")))
    return params


def describe(params: dict, hub_names: dict[int, str], school_names: dict[str, str] | None = None) -> str:
    """'4-room flats up to $600k in Tampines or Bedok, near MRT, about 20 min ... ' from the VALIDATED filters."""
    def money(v):
        return f"${v / 1e6:.1f}M".replace(".0M", "M") if v >= 1_000_000 else f"${round(v / 1000)}k"

    ft = params["flat_type"]
    what = (ft.lower().replace(" room", "-room") if ft and ft[0].isdigit() else (ft.title() if ft else "All")) + " flats"
    if params["budget_min"] and params["budget_max"] < NO_MAX:
        what += f" from {money(params['budget_min'])} to {money(params['budget_max'])}"
    elif params["budget_max"] < NO_MAX:
        what += f" up to {money(params['budget_max'])}"
    elif params["budget_min"]:
        what += f" from {money(params['budget_min'])}"
    if params["towns"]:
        names = [t.title() for t in params["towns"]]
        what += " in " + (", ".join(names[:-1]) + " or " + names[-1] if len(names) > 1 else names[0])
    if params["min_lease"]:
        what += f" with at least {params['min_lease']} years of lease left"
    bands = params.get("floor_bands")
    if bands:
        what += (f", from the {FLOOR_BAND_LABELS[bands[0]].split('-')[0]} floor up" if bands[-1] == 7 and len(bands) > 1
                 else ", on floors " + ", ".join(FLOOR_BAND_LABELS[b] for b in bands))
    if params.get("area_min") and params.get("area_max"):
        what += f", {params['area_min']:g}-{params['area_max']:g} sqm"
    elif params.get("area_min"):
        what += f", at least {params['area_min']:g} sqm"
    elif params.get("area_max"):
        what += f", up to {params['area_max']:g} sqm"
    if params.get("school"):
        what += (f", within {params['school_m'] // 1000} km of "
                 f"{(school_names or {}).get(params['school'], 'the school').title()}")
    if params.get("for_sale"):
        what += ", for sale now"
    extras = [PRIORITY_WORDS[p] for p, w in PRIORITIES.items() if params[w] >= 3]
    if params["hub_id"]:
        extras.append(f"short commute to {hub_names[params['hub_id']]}")
    if extras:
        what += "; priorities: " + ", ".join(extras)
    return what + "."
